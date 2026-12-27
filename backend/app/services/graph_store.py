import json
from neo4j import GraphDatabase
from groq import Groq
from app.core.config import settings
from app.services.graph_ontology import (
    canonical_alias_key,
    canonical_entity_key,
    normalize_claim,
)
from app.services.graph_traversal_policy import (
    bounded_depth,
    bounded_limit,
    normalize_document_filter,
    normalize_entity_terms,
)

ENTITY_CONSTRAINTS = (
    "CREATE CONSTRAINT entity_workspace_canonical_key IF NOT EXISTS "
    "FOR (e:Entity) REQUIRE (e.workspace_id, e.canonical_key) IS UNIQUE",
    "CREATE CONSTRAINT entity_alias_workspace_key IF NOT EXISTS "
    "FOR (a:EntityAlias) REQUIRE (a.workspace_id, a.alias_key) IS UNIQUE",
    "CREATE CONSTRAINT entity_mention_workspace_key IF NOT EXISTS "
    "FOR (m:EntityMention) REQUIRE "
    "(m.workspace_id, m.document_id, m.chunk_id, m.entity_key, m.mention_key) IS UNIQUE",
)


def extract_claims(text: str) -> list[dict]:
    if not settings.groq_api_key:
        return []
    client = Groq(api_key=settings.groq_api_key)
    prompt = (
        'Extract explicit factual relationships. Return JSON only: '
        '{"claims":[{"subject":"...","subject_type":"PERSON|ORGANIZATION|PRODUCT|TECHNOLOGY|LOCATION|EVENT|CONCEPT|DOCUMENT|OTHER",'
        '"subject_aliases":["explicit alternate names only"],"predicate":"...","object":"...",'
        '"object_type":"PERSON|ORGANIZATION|PRODUCT|TECHNOLOGY|LOCATION|EVENT|CONCEPT|DOCUMENT|OTHER",'
        '"object_aliases":["explicit alternate names only"]}]}. '
        'Use only listed entity types and uppercase snake-case predicates. Use RELATED_TO if uncertain. '
        'Only include aliases explicitly stated in the text; do not invent abbreviations or fuzzy matches. '
        'Use short names and do not infer. Text:\\n' + text[:10000]
    )
    response = client.chat.completions.create(
        model=settings.groq_model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        response_format={"type": "json_object"}
    )
    data = json.loads(response.choices[0].message.content or "{}")
    claims = data.get("claims", [])
    return claims[:40] if isinstance(claims, list) else []


def _resolve_or_create_entity(session, workspace_id: str, name: str, entity_type: str):
    """Resolve a unique legacy/current identity or create one; fail closed on collisions."""
    key = canonical_entity_key(name)
    result = session.run(
        'OPTIONAL MATCH (e:Entity {workspace_id:$ws}) '
        'WHERE e.canonical_key=$key OR '
        '(e.canonical_key IS NULL AND toLower(e.canonical_name)=toLower($name)) '
        'WITH collect(e) AS candidates '
        'CALL { '
        '  WITH candidates '
        '  WITH candidates WHERE size(candidates)=1 '
        '  UNWIND candidates AS entity '
        '  SET entity.canonical_key=$key '
        '  RETURN entity '
        '  UNION '
        '  WITH candidates '
        '  WITH candidates WHERE size(candidates)=0 '
        '  CREATE (entity:Entity {workspace_id:$ws, canonical_key:$key, '
        '    canonical_name:$name, entity_type:$entity_type}) '
        '  RETURN entity '
        '} '
        'RETURN entity',
        ws=workspace_id, key=key, name=name, entity_type=entity_type,
    )
    entities = list(result)
    if len(entities) != 1:
        return None
    entity = entities[0]["entity"]
    session.run(
        'MATCH (e:Entity) WHERE elementId(e)=$entity_id '
        'SET e.entity_type=CASE WHEN e.entity_type IS NULL OR e.entity_type="OTHER" '
        'THEN $entity_type ELSE e.entity_type END',
        entity_id=entity.element_id, entity_type=entity_type,
    )
    return entity


def _record_entity_mention(session, workspace_id: str, entity, mention: str,
                           document_id: str, chunk_id: str):
    mention_key = canonical_alias_key(mention)
    if not mention_key:
        return
    session.run(
        'MERGE (m:EntityMention {workspace_id:$ws, document_id:$doc, chunk_id:$chunk, '
        'entity_key:$entity_key, mention_key:$mention_key}) '
        'ON CREATE SET m.mention_text=$mention '
        'WITH m '
        'MATCH (e:Entity {workspace_id:$ws, canonical_key:$entity_key}) '
        'MERGE (m)-[:MENTIONS_ENTITY]->(e)',
        ws=workspace_id, doc=document_id, chunk=chunk_id,
        entity_key=entity["canonical_key"], mention_key=mention_key, mention=mention,
    )


def _record_alias(session, workspace_id: str, entity, alias: str,
                  document_id: str, chunk_id: str):
    alias_key = canonical_alias_key(alias)
    if not alias_key:
        return
    session.run(
        'MERGE (a:EntityAlias {workspace_id:$ws, alias_key:$alias_key}) '
        'ON CREATE SET a.alias_name=$alias '
        'MERGE (a)-[:ALIAS_OF]->(e:Entity {workspace_id:$ws, canonical_key:$entity_key}) '
        'MERGE (m:EntityMention {workspace_id:$ws, document_id:$doc, chunk_id:$chunk, '
        'entity_key:$entity_key, mention_key:$alias_key}) '
        'ON CREATE SET m.mention_text=$alias '
        'MERGE (m)-[:OBSERVES_ALIAS]->(a) '
        'MERGE (m)-[:MENTIONS_ENTITY]->(e) '
        'SET a.last_seen_document_id=$doc, a.last_seen_chunk_id=$chunk',
        ws=workspace_id, alias_key=alias_key, alias=alias,
        entity_key=entity["canonical_key"], doc=document_id, chunk=chunk_id,
    )


def resolve_entity_alias(workspace_id: str, alias: str):
    """Return one unambiguous alias target; return None for missing/colliding aliases."""
    alias_key = canonical_alias_key(alias)
    if not workspace_id or not alias_key:
        return None
    driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_username, settings.neo4j_password))
    try:
        with driver.session() as session:
            result = session.run(
                'MATCH (a:EntityAlias {workspace_id:$ws, alias_key:$alias_key})-[:ALIAS_OF]->(e:Entity) '
                'WITH collect(DISTINCT e) AS entities '
                'RETURN CASE WHEN size(entities)=1 THEN entities[0].canonical_name ELSE null END AS canonical_name, '
                'size(entities) AS match_count',
                ws=workspace_id, alias_key=alias_key,
            ).single()
            if not result or result["match_count"] != 1:
                return None
            return result["canonical_name"]
    finally:
        driver.close()


def store_claims(workspace_id: str, document_id: str, chunk_id: str, claims: list[dict]):
    normalized_claims = [item for item in (normalize_claim(claim) for claim in claims) if item]
    if not normalized_claims:
        return 0, 0
    entity_names = set()
    relation_count = 0
    driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_username, settings.neo4j_password))
    try:
        with driver.session() as session:
            for statement in ENTITY_CONSTRAINTS:
                session.run(statement)
            for claim in normalized_claims:
                subject = claim["subject"]
                obj = claim["object"]
                subject_entity = _resolve_or_create_entity(
                    session, workspace_id, subject, claim["subject_type"])
                object_entity = _resolve_or_create_entity(
                    session, workspace_id, obj, claim["object_type"])
                # A legacy identity collision is not silently merged or linked.
                if subject_entity is None or object_entity is None:
                    continue
                entity_names.update((subject, obj))
                _record_entity_mention(session, workspace_id, subject_entity, subject, document_id, chunk_id)
                _record_entity_mention(session, workspace_id, object_entity, obj, document_id, chunk_id)
                for alias in claim["subject_aliases"]:
                    _record_alias(session, workspace_id, subject_entity, alias, document_id, chunk_id)
                for alias in claim["object_aliases"]:
                    _record_alias(session, workspace_id, object_entity, alias, document_id, chunk_id)
                session.run(
                    'MATCH (s:Entity {workspace_id:$ws, canonical_key:$subject_key}) '
                    'MATCH (o:Entity {workspace_id:$ws, canonical_key:$object_key}) '
                    'MERGE (c:Claim {workspace_id:$ws, document_id:$doc, chunk_id:$chunk, '
                    'subject:$subject, predicate:$predicate, object:$object}) '
                    'SET c.subject_type=$subject_type, c.object_type=$object_type '
                    'MERGE (s)-[:SUBJECT_OF]->(c) MERGE (c)-[:OBJECT_OF]->(o)',
                    ws=workspace_id, doc=document_id, chunk=chunk_id,
                    subject=subject, predicate=claim["predicate"], object=obj,
                    subject_key=canonical_entity_key(subject), object_key=canonical_entity_key(obj),
                    subject_type=claim["subject_type"], object_type=claim["object_type"],
                )
                relation_count += 1
    finally:
        driver.close()
    return len(entity_names), relation_count


def graph_search(workspace_id: str, entity_names: list[str], limit: int = 20,
                 document_ids: list[str] | None = None, depth: int = 2):
    """Retrieve bounded, workspace-scoped graph claims from authorized documents.

    Traversal schema is fixed in Cypher; every claim and entity on expanded
    paths is constrained to the caller workspace and authorized document set.
    """
    if not isinstance(workspace_id, str) or not workspace_id.strip():
        return []
    depth = bounded_depth(depth)
    limit = bounded_limit(limit)
    names = normalize_entity_terms(entity_names)
    doc_ids = normalize_document_filter(document_ids)
    if doc_ids == []:
        return []

    driver = GraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_username, settings.neo4j_password),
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

def delete_document_claims(document_id: str, chunk_ids: list[str] | None = None):
    driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_username, settings.neo4j_password))
    try:
        with driver.session() as session:
            if chunk_ids is None:
                session.run('MATCH (c:Claim {document_id:$id}) DETACH DELETE c', id=document_id)
                session.run('MATCH (m:EntityMention {document_id:$id}) DETACH DELETE m', id=document_id)
            elif chunk_ids:
                session.run('MATCH (c:Claim {document_id:$id}) WHERE c.chunk_id IN $chunk_ids DETACH DELETE c',
                            id=document_id, chunk_ids=chunk_ids)
                session.run('MATCH (m:EntityMention {document_id:$id}) WHERE m.chunk_id IN $chunk_ids DETACH DELETE m',
                            id=document_id, chunk_ids=chunk_ids)
            session.run('MATCH (a:EntityAlias) WHERE NOT (a)<-[:OBSERVES_ALIAS]-() DETACH DELETE a')
            session.run('MATCH (e:Entity) WHERE NOT (e)-[:SUBJECT_OF|OBJECT_OF|MENTIONS_ENTITY]-() DETACH DELETE e')
    finally:
        driver.close()
