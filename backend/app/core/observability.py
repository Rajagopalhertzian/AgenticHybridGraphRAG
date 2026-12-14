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
