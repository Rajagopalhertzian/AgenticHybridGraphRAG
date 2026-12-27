import json
from neo4j import GraphDatabase
from groq import Groq
from app.core.config import settings
from app.services.graph_traversal_policy import (
    bounded_depth,
    bounded_limit,
    normalize_document_filter,
    normalize_entity_terms,
)

def extract_claims(text: str) -> list[dict]:
    if not settings.groq_api_key:
        return []
    client = Groq(api_key=settings.groq_api_key)
    prompt = (
        'Extract explicit factual relationships. Return JSON only: '
        '{"claims":[{"subject":"...","predicate":"...","object":"..."}]}. '
        'Use short names and uppercase snake-case predicates. Do not infer. Text:\n' + text[:10000]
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
    if not claims:
        return 0, 0
    entity_names = set()
    relation_count = 0
    driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_username, settings.neo4j_password))
    try:
        with driver.session() as session:
            for claim in claims:
                subject = str(claim.get("subject", "")).strip()
                predicate = str(claim.get("predicate", "RELATED_TO")).upper()
                obj = str(claim.get("object", "")).strip()
                if not subject or not obj:
                    continue
                entity_names.update((subject, obj)); relation_count += 1
                session.run(
                    'MERGE (s:Entity {workspace_id:$ws, canonical_name:$subject}) '
                    'MERGE (o:Entity {workspace_id:$ws, canonical_name:$object}) '
                    'MERGE (c:Claim {workspace_id:$ws, document_id:$doc, chunk_id:$chunk, '
                    'subject:$subject, predicate:$predicate, object:$object}) '
                    'MERGE (s)-[:SUBJECT_OF]->(c) MERGE (c)-[:OBJECT_OF]->(o)',
                    ws=workspace_id, doc=document_id, chunk=chunk_id,
                    subject=subject, predicate=predicate, object=obj
                )
    finally:
        driver.close()
    return len(entity_names), relation_count

def graph_search(workspace_id: str, entity_names: list[str], limit: int = 20,
                  document_ids: list[str] | None = None, depth: int = 2):
    """Return bounded graph claims from a workspace and an explicit ACL document scope."""
    if not isinstance(workspace_id, str) or not workspace_id.strip():
        return []
    depth = bounded_depth(depth)
    limit = bounded_limit(limit)
    names = normalize_entity_terms(entity_names)
    doc_ids = normalize_document_filter(document_ids)
    if doc_ids == []:
        return []

    driver = GraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_username, settings.neo4j_password)
    )
    try:
        with driver.session() as session:
            direct = session.run(
                'MATCH (e:Entity {workspace_id:$ws})-[:SUBJECT_OF|OBJECT_OF]-(c:Claim) '
                'WHERE c.workspace_id=$ws '
                'AND ($names IS NULL OR any(term IN $names WHERE toLower(e.canonical_name) CONTAINS term)) '
                'AND ($doc_ids IS NULL OR c.document_id IN $doc_ids) '
                'RETURN DISTINCT c.subject AS subject,c.predicate AS predicate,c.object AS object, '
                'c.document_id AS document_id,c.chunk_id AS chunk_id,1 AS hop_count,'
                '[c.subject,c.object] AS path_entities LIMIT $limit',
                ws=workspace_id, names=names, doc_ids=doc_ids, limit=limit,
            )
            claims = [dict(row) for row in direct]
            if depth >= 2:
                max_relationships = depth * 2
                path_query = (
                    'MATCH path=(start:Entity {workspace_id:$ws})-[:SUBJECT_OF|OBJECT_OF*2..'
                    + str(max_relationships)
                    + ']-(finish:Entity {workspace_id:$ws}) '
                    'WHERE all(node IN nodes(path) WHERE node.workspace_id=$ws) '
                    'AND all(node IN nodes(path) WHERE node:Entity OR node:Claim) '
                    'AND ($names IS NULL OR any(term IN $names WHERE toLower(start.canonical_name) CONTAINS term)) '
                    'WITH path '
                    'WHERE all(c IN [node IN nodes(path) WHERE node:Claim | node] '
                    'WHERE c.workspace_id=$ws AND ($doc_ids IS NULL OR c.document_id IN $doc_ids)) '
                    'WITH path UNWIND [node IN nodes(path) WHERE node:Claim] AS c '
                    'RETURN DISTINCT c.subject AS subject,c.predicate AS predicate,c.object AS object,'
                    'c.document_id AS document_id,c.chunk_id AS chunk_id,toInteger(length(path)/2) AS hop_count,'
                    '[node IN nodes(path) WHERE node:Entity | node.canonical_name] AS path_entities '
                    'LIMIT $limit'
                )
                expanded = session.run(
                    path_query, ws=workspace_id, names=names, doc_ids=doc_ids, limit=limit
                )
                claims.extend(dict(row) for row in expanded)

            unique = {}
            for claim in claims:
                key = (
                    claim.get("document_id"), claim.get("chunk_id"),
                    claim.get("subject"), claim.get("predicate"), claim.get("object"),
                )
                if key not in unique or claim.get("hop_count", 1) < unique[key].get("hop_count", 99):
                    unique[key] = claim
            return list(unique.values())[:limit]
    finally:
        driver.close()

def delete_document_claims(
    workspace_id: str, document_id: str, chunk_ids: list[str] | None = None
):
    """Delete graph claims and orphan entities only inside one workspace."""
    if not isinstance(workspace_id, str) or not workspace_id.strip():
        raise ValueError("workspace_id must be a non-empty string")
    if not isinstance(document_id, str) or not document_id.strip():
        raise ValueError("document_id must be a non-empty string")

    driver = GraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_username, settings.neo4j_password)
    )
    try:
        with driver.session() as session:
            if chunk_ids is None:
                session.run(
                    "MATCH (c:Claim {workspace_id:$ws, document_id:$id}) DETACH DELETE c",
                    ws=workspace_id, id=document_id,
                )
            elif chunk_ids:
                session.run(
                    "MATCH (c:Claim {workspace_id:$ws, document_id:$id}) "
                    "WHERE c.chunk_id IN $chunk_ids DETACH DELETE c",
                    ws=workspace_id, id=document_id, chunk_ids=chunk_ids,
                )
            session.run(
                "MATCH (e:Entity {workspace_id:$ws}) "
                "WHERE NOT (e)-[:SUBJECT_OF|OBJECT_OF]-() DETACH DELETE e",
                ws=workspace_id,
            )
    finally:
        driver.close()
