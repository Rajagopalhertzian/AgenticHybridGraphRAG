"""Asynchronous, persisted Vector/Graph/Hybrid benchmark with deterministic and RAGAS scores."""
import math, time, json
from datetime import datetime, timezone
from sqlalchemy import select
from app.models.entities import EvaluationResult, EvaluationRun, Chunk, Document
from app.core.config import settings
from app.services.retrieval import retrieve, query_entities
from app.services.generation import generate_answer
from app.services.graph_store import graph_search

def _rank_metrics(retrieved, expected, k):
    relevant=set(expected or [])
    ids=[str(x.get("chunk_id")) for x in retrieved[:k]]
    hits=[1 if x in relevant else 0 for x in ids]
    precision=sum(hits)/k
    recall=sum(hits)/len(relevant) if relevant else None
    rr=next((1/i for i,hit in enumerate(hits,1) if hit),0.0)
    dcg=sum(hit/math.log2(i+1) for i,hit in enumerate(hits,1))
    ideal=sum(1/math.log2(i+1) for i in range(1,min(len(relevant),k)+1))
    return {"precision_at_k":precision,"recall_at_k":recall,"mrr_at_k":rr,"ndcg_at_k":dcg/ideal if ideal else None}

def run_evaluation(db,run):
    cases=json.loads(run.dataset_snapshot_json or "[]")
    run.status="running";run.started_at=datetime.now(timezone.utc);run.total_cases=len(cases);run.current_case=0;run.progress=0;db.commit()
    selected=json.loads(run.document_ids_json or "[]")
    aggregate={mode:{"n":0,"det":{},"ragas":{},"latencies":[]} for mode in ("vector","graph","hybrid")}
    try:
        for case_index,case in enumerate(cases,1):
            db.refresh(run)
            if run.status=="cancelled": return
            case_id=case["id"];question=case["question"];reference=case.get("reference_answer","")
            expected=case.get("reference_chunk_ids",[])
            for mode in ("vector","graph","hybrid"):
                started=time.perf_counter()
                claims=[]
                vector_evidence=[]
                if mode!="graph":
                    vector_evidence=retrieve(db,run.workspace_id,question,run.top_k,
                        mode="vector" if mode=="vector" else "hybrid",document_ids=selected)
                if mode in {"graph","hybrid"}:
                    claims=graph_search(run.workspace_id,query_entities(question),limit=run.top_k,document_ids=selected,depth=2)
                    live_claims=[]
                    for claim in claims:
                        chunk=db.get(Chunk,claim.get("chunk_id"));doc=db.get(Document,claim.get("document_id"))
                        if chunk and doc and chunk.document_id==doc.id and doc.workspace_id==run.workspace_id and doc.status=="indexed":
                            live_claims.append(claim)
                    claims=live_claims
                graph_rows=[]
                for claim in claims:
                    source_chunk=db.get(Chunk,claim.get("chunk_id"));source_doc=db.get(Document,claim.get("document_id"))
                    graph_rows.append({"chunk_id":claim.get("chunk_id"),"document_id":claim.get("document_id"),
                        "text":f'{claim.get("subject")} {claim.get("predicate")} {claim.get("object")}',
                        "page_number":source_chunk.page_number,"filename":source_doc.filename})
                retrieved=vector_evidence if mode=="vector" else graph_rows if mode=="graph" else vector_evidence+graph_rows
                # Deduplicate chunk IDs for evidence-ranking metrics while preserving graph triples separately.
                seen=set();ranked=[]
                for item in retrieved:
                    key=str(item.get("chunk_id"))
                    if key not in seen: seen.add(key);ranked.append(item)
                retrieved=ranked
                answer=generate_answer(question,vector_evidence,claims)
                latency=(time.perf_counter()-started)*1000
                deterministic=_rank_metrics(retrieved,expected,run.top_k)
                contexts=[x.get("text","") for x in vector_evidence]+[x.get("text","") for x in graph_rows]
                ragas_scores={}
                if settings.ragas_enabled and settings.groq_api_key:
                    try:
                        from app.services.ragas_runner import score_ragas
                        ragas_scores=score_ragas(question,answer,contexts,reference or "")
                    except Exception as exc:
                        ragas_scores={"runner":{"score":None,"status":"error","reason":str(exc)[:500]}}
                else:
                    ragas_scores={"runner":{"score":None,"status":"skipped","reason":"RAGAS disabled in configuration" if not settings.ragas_enabled else "GROQ_API_KEY is not configured"}}
                graph_metrics=_graph_metrics(claims,case) if mode in {"graph","hybrid"} else {}
                metrics={**deterministic,"graph_specific":graph_metrics,"ragas":ragas_scores,"answerable":case.get("answerable",True)}
                db.add(EvaluationResult(run_id=run.id,case_id=case_id,question=question,answer=answer,reference_answer=reference,retrieval_mode=mode,
                    retrieved_chunk_ids_json=json.dumps([str(x.get("chunk_id")) for x in retrieved]),
                    evidence_json=json.dumps({"chunks":retrieved,"graph_claims":claims},default=str),metrics_json=json.dumps(metrics),
                    latency_ms=latency))
                bucket=aggregate[mode];bucket["n"]+=1;bucket["latencies"].append(latency)
                for name,value in deterministic.items():
                    if value is not None:bucket["det"].setdefault(name,[]).append(value)
                for name,value in graph_metrics.items():
                    if value is not None:bucket["det"].setdefault(name,[]).append(value)
                for name,result in ragas_scores.items():
                    if result.get("score") is not None:bucket["ragas"].setdefault(name,[]).append(result["score"])
            run.current_case=case_index;run.progress=int(case_index/max(len(cases),1)*100);db.commit()
        summary={}
        for mode,b in aggregate.items():
            summary[mode]={"sample_count":b["n"],"deterministic_metrics":{k:_stats(v) for k,v in b["det"].items()},
                "ragas_metrics":{k:{"mean":_mean(v),"scored_count":len(v)} for k,v in b["ragas"].items()},
                "mean_latency_ms":_mean(b["latencies"])}
        run.summary_json=json.dumps(summary);run.status="completed";run.progress=100
    except Exception as exc:
        run.status="failed";run.error=str(exc)[:2000]
    finally:
        run.finished_at=datetime.now(timezone.utc);db.commit()

def _mean(values):
    return sum(values)/len(values) if values else None

def _graph_metrics(claims,case):
    expected_entities={str(x).strip().lower() for x in case.get("required_entities",[]) if str(x).strip()}
    expected_relations={str(x).strip().lower() for x in case.get("required_relations",[]) if str(x).strip()}
    predicted_entities={str(value).strip().lower() for claim in claims for value in (claim.get("subject"),claim.get("object")) if value}
    predicted_relations={str(claim.get("predicate","")).strip().lower() for claim in claims if claim.get("predicate")}
    if not expected_entities:
        entity_precision=entity_recall=entity_f1=None
    else:
        true=len(expected_entities & predicted_entities)
        entity_precision=true/max(len(predicted_entities),1)
        entity_recall=true/len(expected_entities)
        entity_f1=2*entity_precision*entity_recall/max(entity_precision+entity_recall,1e-12)
    if expected_relations:
        relation_true=len(expected_relations & predicted_relations)
        relation_precision=relation_true/max(len(predicted_relations),1)
        relation_recall=relation_true/len(expected_relations)
        relation_f1=2*relation_precision*relation_recall/max(relation_precision+relation_recall,1e-12)
    else: relation_precision=relation_recall=relation_f1=None
    return {"entity_precision":entity_precision,"entity_recall":entity_recall,"entity_f1":entity_f1,
            "relation_precision":relation_precision,"relation_recall":relation_recall,"relation_f1":relation_f1,
            "gold_relation_coverage":relation_recall,"graph_claim_count":len(claims)}

def _stats(values):
    n=len(values);mean=_mean(values)
    if n<2:return {"mean":mean,"sample_count":n,"approx_ci95":None}
    variance=sum((x-mean)**2 for x in values)/(n-1)
    margin=1.96*math.sqrt(variance/n)
    return {"mean":mean,"sample_count":n,"approx_ci95":[max(0.0,mean-margin),min(1.0,mean+margin)]}
