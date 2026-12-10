"""Pure metric helpers with unit-testable behavior."""
import math

def retrieval_metrics(retrieved_ids: list[str], relevant_ids: list[str], k: int = 10) -> dict:
    if k < 1: raise ValueError("k must be >= 1")
    relevant=set(relevant_ids); ranked=retrieved_ids[:k]
    hits=[1 if item in relevant else 0 for item in ranked]
    precision=sum(hits)/k
    recall=sum(hits)/len(relevant) if relevant else None
    mrr=next((1/i for i,hit in enumerate(hits,1) if hit),0.0)
    dcg=sum(hit/math.log2(i+1) for i,hit in enumerate(hits,1))
    ideal=sum(1/math.log2(i+1) for i in range(1,min(len(relevant),k)+1))
    return {"precision_at_k":precision,"recall_at_k":recall,"mrr_at_k":mrr,"ndcg_at_k":dcg/ideal if ideal else None}
