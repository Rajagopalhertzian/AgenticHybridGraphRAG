"""Request correlation, structured logs, Prometheus metrics and Redis rate limiting."""
import json, logging, time, uuid
from fastapi import Request
from fastapi.responses import JSONResponse, Response
from jose import JWTError, jwt
from prometheus_client import Counter, Histogram, CONTENT_TYPE_LATEST, generate_latest
from app.core.config import settings
from app.services.jobs import redis_connection

logger=logging.getLogger("hybridgraphrag.http")
REQUESTS=Counter("hybridgraphrag_http_requests_total","HTTP requests",["method","route","status"])
LATENCY=Histogram("hybridgraphrag_http_request_duration_seconds","HTTP request latency",["method","route"])
QUERY_REQUESTS=Counter("hybridgraphrag_queries_total","Canonical knowledge queries",["mode","outcome"])
QUERY_LATENCY=Histogram("hybridgraphrag_query_duration_seconds","Canonical query execution latency",["mode"])
QUERY_SOURCES=Histogram("hybridgraphrag_query_evidence_sources","Authorized evidence sources returned per query",["mode"])
QUERY_CONTEXT_TOKENS=Histogram("hybridgraphrag_query_estimated_context_tokens","Estimated context tokens per query",["mode"])
QUERY_ANSWER_TOKENS=Histogram("hybridgraphrag_query_estimated_answer_tokens","Estimated answer tokens per query",["mode"])
QUERY_QUALITY=Counter("hybridgraphrag_query_evidence_quality_total","Query outcomes by evidence quality",["mode","quality"])

_ALLOWED_MODES={"vector","graph","hybrid"}
_ALLOWED_QUALITIES={"supported","partially_supported","insufficient_evidence"}

def record_query_metrics(*,mode:str,outcome:str,latency_seconds:float,sources:int=0,context_tokens:int=0,answer_tokens:int=0,quality:str="unknown")->None:
    safe_mode=mode if mode in _ALLOWED_MODES else "other"
    safe_outcome=outcome if outcome in {"success","error"} else "error"
    QUERY_REQUESTS.labels(safe_mode,safe_outcome).inc()
    QUERY_LATENCY.labels(safe_mode).observe(max(0.0,float(latency_seconds)))
    if safe_outcome=="success":
        QUERY_SOURCES.labels(safe_mode).observe(max(0,int(sources)))
        QUERY_CONTEXT_TOKENS.labels(safe_mode).observe(max(0,int(context_tokens)))
        QUERY_ANSWER_TOKENS.labels(safe_mode).observe(max(0,int(answer_tokens)))
        safe_quality=quality if quality in _ALLOWED_QUALITIES else "unknown"
        QUERY_QUALITY.labels(safe_mode,safe_quality).inc()

async def observability_middleware(request:Request,call_next):
    supplied=request.headers.get("x-request-id","")
    request_id=supplied if supplied and len(supplied)<=64 and all(c.isalnum() or c in "-_" for c in supplied) else uuid.uuid4().hex
    request.state.request_id=request_id
    started=time.perf_counter()
    status=500
    try:
        response=await call_next(request)
        status=response.status_code
        response.headers["X-Request-ID"]=request_id
        return response
    except Exception as exc:
        # Exception messages can contain provider payloads, credentials or user data.
        logger.error(json.dumps({
            "event": "request_exception",
            "request_id": request_id,
            "method": request.method,
            "error_type": type(exc).__name__,
        }))
        raise
    finally:
        route=getattr(request.scope.get("route"),"path",request.url.path)
        REQUESTS.labels(request.method,route,str(status)).inc()
        LATENCY.labels(request.method,route).observe(time.perf_counter()-started)
        logger.info(json.dumps({"event":"http_request","request_id":request_id,"method":request.method,
            "route":route,"status":status,"latency_ms":round((time.perf_counter()-started)*1000,2)}))

async def rate_limit_middleware(request:Request,call_next):
    if request.url.path in {"/health/live","/health/ready","/metrics"}:
        return await call_next(request)
    client=request.client.host if request.client else "unknown"
    minute=int(time.time()//60)
    key=f"api-rate:{client}:{minute}"
    user_id = None
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        try:
            payload = jwt.decode(authorization[7:].strip(), settings.secret_key, algorithms=["HS256"])
            user_id = payload.get("sub")
        except (JWTError, ValueError):
            user_id = None
    try:
        pipe=redis_connection().pipeline()
        pipe.incr(key);pipe.expire(key,120)
        if user_id:
            user_key=f"api-user-rate:{user_id}:{minute}"
            pipe.incr(user_key);pipe.expire(user_key,120)
        counts=pipe.execute()
        count=counts[0]
        user_count=counts[2] if user_id else 0
    except Exception:
        return JSONResponse(status_code=503,content={"detail":"Rate-limit service unavailable"})
    if count>settings.api_rate_limit_per_minute or user_count>settings.api_user_rate_limit_per_minute:
        return JSONResponse(status_code=429,content={"detail":"Rate limit exceeded; retry in the next minute"})
    return await call_next(request)

def metrics_response():
    return Response(generate_latest(),media_type=CONTENT_TYPE_LATEST)


async def security_headers_middleware(request: Request, call_next):
    """Apply baseline browser security headers to every FastAPI response."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    return response
