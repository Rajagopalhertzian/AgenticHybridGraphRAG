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
        'Use short names and do not infer. Text:\n' + text[:10000]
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

