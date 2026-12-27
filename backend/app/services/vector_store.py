from functools import lru_cache
from fastembed import TextEmbedding
from qdrant_client import QdrantClient, models
from app.core.config import settings

@lru_cache
def embedder():
    return TextEmbedding(model_name=settings.embedding_model)

@lru_cache
def client():
    return QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key or None)

def ensure_collection():
    q = client()
    if not q.collection_exists(settings.qdrant_collection):
        q.create_collection(
            collection_name=settings.qdrant_collection,
            vectors_config=models.VectorParams(size=settings.embedding_dimension, distance=models.Distance.COSINE)
        )

def embed(texts: list[str]) -> list[list[float]]:
    return [list(v) for v in embedder().embed(texts)]

def upsert_chunks(workspace_id: str, document_id: str, chunks: list[dict]):
    vectors = embed([c["text"] for c in chunks])
    points = [models.PointStruct(
        id=c["id"], vector=v,
        payload={"workspace_id": workspace_id, "document_id": document_id,
                 "chunk_id": c["id"], "generation_id": c.get("generation_id"), "page_number": c["page_number"], "text": c["text"]}
    ) for c, v in zip(chunks, vectors)]
    client().upsert(collection_name=settings.qdrant_collection, points=points)

def search(workspace_id: str, query: str, limit: int = 8, document_ids: list[str] | None = None):
    if document_ids is not None and not document_ids: return []
    vector = embed([query])[0]
    conditions = [models.FieldCondition(key="workspace_id", match=models.MatchValue(value=workspace_id))]
    if document_ids:
        conditions.append(models.FieldCondition(key="document_id", match=models.MatchAny(any=document_ids)))
    result = client().query_points(
        collection_name=settings.qdrant_collection, query=vector, limit=limit,
        query_filter=models.Filter(must=conditions), with_payload=True
    )
    return result.points

def delete_document(document_id: str):
    client().delete(collection_name=settings.qdrant_collection, points_selector=models.FilterSelector(
        filter=models.Filter(must=[
            models.FieldCondition(key="document_id", match=models.MatchValue(value=document_id))
        ])
    ))


def delete_chunks(chunk_ids: list[str]):
    """Delete only the supplied staged/retired chunk points."""
    if not chunk_ids:
        return
    client().delete(
        collection_name=settings.qdrant_collection,
        points_selector=models.PointIdsList(points=chunk_ids),
    )
