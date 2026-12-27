import json
from neo4j import GraphDatabase
from groq import Groq
from app.core.config import settings
from app.services.graph_ontology import normalize_claim


def extract_claims(text: str) -> list[dict]:
    if not settings.groq_api_key:
        return []
    client = Groq(api_key=settings.groq_api_key)
    prompt = (
        'Extract explicit factual relationships. Return JSON only: '
        '{"claims":[{"subject":"...","subject_type":"PERSON|ORGANIZATION|PRODUCT|TECHNOLOGY|LOCATION|EVENT|CONCEPT|DOCUMENT|OTHER",'
        '"predicate":"...","object":"...","object_type":"PERSON|ORGANIZATION|PRODUCT|TECHNOLOGY|LOCATION|EVENT|CONCEPT|DOCUMENT|OTHER"}]}. '
        'Use only listed entity types and uppercase snake-case predicates. Use RELATED_TO if uncertain. '
        'Use short names and do not infer. Text:\\n' + text[:10000]
    )
    response = client.chat.completions.create(
        model=settings.groq_model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        response_format={"type": "json_object"}
    )
    data = json.loads(response.choices[0].message.content or "{}")
    return data.get("claims", [])[:40]


def store_claims(workspace_id: str, document_id: str, chunk_id: str, claims: list[dict]):
    normalized_claims = [item for item in (normalize_claim(claim) for claim in claims) if item]
    if not normalized_claims:
        return 0, 0
    entity_names = set()
    relation_count = 0
    driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_username, settings.neo4j_password))
    try:
        with driver.session() as session:
            for claim in normalized_claims:
                subject = claim["subject"]
                predicate = claim["predicate"]
                obj = claim["object"]
                subject_type = claim["subject_type"]
                object_type = claim["object_type"]
                entity_names.update((subject, obj))
                session.run(
                    'MERGE (s:Entity {workspace_id:$ws, canonical_name:$subject}) '
                    'ON CREATE SET s.entity_type=$subject_type '
                    'ON MATCH SET s.entity_type=CASE WHEN s.entity_type IS NULL OR s.entity_type="OTHER" '
                    'THEN $subject_type ELSE s.entity_type END '
                    'MERGE (o:Entity {workspace_id:$ws, canonical_name:$object}) '
                    'ON CREATE SET o.entity_type=$object_type '
                    'ON MATCH SET o.entity_type=CASE WHEN o.entity_type IS NULL OR o.entity_type="OTHER" '
                    'THEN $object_type ELSE o.entity_type END '
                    'MERGE (c:Claim {workspace_id:$ws, document_id:$doc, chunk_id:$chunk, '
                    'subject:$subject, predicate:$predicate, object:$object}) '
                    'SET c.subject_type=$subject_type, c.object_type=$object_type '
                    'MERGE (s)-[:SUBJECT_OF]->(c) MERGE (c)-[:OBJECT_OF]->(o)',
                    ws=workspace_id, doc=document_id, chunk=chunk_id,
                    subject=subject, predicate=predicate, object=obj,
                    subject_type=subject_type, object_type=object_type,
                )
                relation_count += 1
    finally:
        driver.close()
    return len(entity_names), relation_count


def graph_search(workspace_id: str, entity_names: list[str], limit: int = 20,
                 document_ids: list[str] | None = None, depth: int = 2):
    depth = max(1, min(3, depth))
    driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_username, settings.neo4j_password))
    try:
        with driver.session() as session:
            names = [n.lower() for n in entity_names] if entity_names else None
            direct = session.run(
                'MATCH (e:Entity {workspace_id:$ws})-[:SUBJECT_OF|OBJECT_OF]-(c:Claim) '
                'WHERE ($names IS NULL OR any(term IN $names WHERE toLower(e.canonical_name) CONTAINS term)) '
                'AND ($doc_ids IS NULL OR c.document_id IN $doc_ids) '
                'RETURN DISTINCT c.subject AS subject,c.predicate AS predicate,c.object AS object, '
                'c.document_id AS document_id,c.chunk_id AS chunk_id,1 AS hop_count,'
                '[c.subject,c.object] AS path_entities LIMIT $limit',
                ws=workspace_id, names=names, doc_ids=document_ids, limit=limit)
            claims = [dict(row) for row in direct]
            if depth >= 2:
                max_relationships = 4 if depth == 2 else 6
                path_query = (
                    'MATCH path=(start:Entity {workspace_id:$ws})-[:SUBJECT_OF|OBJECT_OF*2..'
                    + str(max_relationships) + ']-(finish:Entity {workspace_id:$ws}) '
                    'WHERE ($names IS NULL OR any(term IN $names WHERE toLower(start.canonical_name) CONTAINS term)) '
                    'WITH path UNWIND [node IN nodes(path) WHERE node:Claim] AS c '
                    'WHERE c.workspace_id=$ws AND ($doc_ids IS NULL OR c.document_id IN $doc_ids) '
                    'RETURN DISTINCT c.subject AS subject,c.predicate AS predicate,c.object AS object,'
                    'c.document_id AS document_id,c.chunk_id AS chunk_id,length(path)/2 AS hop_count,'
                    '[node IN nodes(path) WHERE node:Entity | node.canonical_name] AS path_entities LIMIT $limit'
                )
                expanded = session.run(path_query, ws=workspace_id, names=names, doc_ids=document_ids, limit=limit)
                claims.extend(dict(row) for row in expanded)
            unique = {}
            for claim in claims:
                key = (claim.get("document_id"), claim.get("chunk_id"), claim.get("subject"),
                       claim.get("predicate"), claim.get("object"))
                if key not in unique or claim.get("hop_count", 1) < unique[key].get("hop_count", 99):
                    unique[key] = claim
            return list(unique.values())[:limit]
    finally:
        driver.close()


def delete_document_claims(document_id: str, chunk_ids: list[str] | None = None):
    driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_username, settings.neo4j_password))
    try:
        with driver.session() as session:
            if chunk_ids is None:
                session.run('MATCH (c:Claim {document_id:$id}) DETACH DELETE c', id=document_id)
            elif chunk_ids:
                session.run('MATCH (c:Claim {document_id:$id}) WHERE c.chunk_id IN $chunk_ids DETACH DELETE c',
                            id=document_id, chunk_ids=chunk_ids)
            session.run('MATCH (e:Entity) WHERE NOT (e)-[:SUBJECT_OF|OBJECT_OF]-() DETACH DELETE e')
    finally:
        driver.close()
