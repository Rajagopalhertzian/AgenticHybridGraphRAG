"""Deployment smoke checks for a running AgenticHybridGraphRAG API.

Run after deployment: python scripts/smoke_check.py --base-url https://api.example.com
Readiness validates the configured database, Redis, Qdrant and Neo4j dependencies.
This script deliberately does not print response bodies or environment values.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def check(base_url: str, path: str) -> tuple[bool, str]:
    request = Request(f"{base_url.rstrip('/')}{path}", headers={"Accept": "application/json"})
    try:
        with urlopen(request, timeout=10) as response:
            body = response.read()
            if path == "/metrics":
                return (response.status == 200 and b"hybridgraphrag_http_requests_total" in body,
                        "metrics endpoint reachable")
            payload = json.loads(body.decode("utf-8"))
            if path == "/health/live":
                return payload.get("status") == "alive", "liveness endpoint"
            dependencies = payload.get("dependencies", {})
            failed = sorted(name for name, status in dependencies.items() if status != "ok")
            return payload.get("status") == "ready" and not failed, (
                "all readiness dependencies healthy" if not failed
                else f"unhealthy dependencies: {', '.join(failed)}"
            )
    except HTTPError as exc:
        if path == "/health/ready":
            try:
                payload = json.loads(exc.read().decode("utf-8"))
                dependencies = payload.get("detail", {}).get("dependencies", {})
                failed = sorted(name for name, status in dependencies.items() if status != "ok")
                if failed:
                    return False, f"unhealthy dependencies: {', '.join(failed)}"
            except (ValueError, AttributeError):
                pass
        return False, f"HTTP {exc.code}"
    except TimeoutError:
        return False, "request timed out"
    except URLError:
        return False, "connection failed (URLError)"
    except ValueError:
        return False, "invalid JSON response"
    except OSError:
        return False, "network or I/O failure (OSError)"



def check_authenticated(base_url: str, token: str) -> tuple[bool, str]:
    """Validate a real application JWT without printing it or response content."""
    request = Request(
        f"{base_url.rstrip('/')}/api/v1/auth/me",
        headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            if response.status != 200:
                return False, f"authentication endpoint returned HTTP {response.status}"
            payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict) or not payload.get("id"):
                return False, "authentication response missing user identity"
            return True, "application token accepted"
    except HTTPError as exc:
        return False, f"authentication rejected (HTTP {exc.code})"
    except TimeoutError:
        return False, "authentication request timed out"
    except URLError:
        return False, "authentication connection failed"
    except (ValueError, OSError):
        return False, "authentication response invalid or unavailable"

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8001")
    parser.add_argument("--token", default=os.getenv("AGENTIC_HYBRID_GRAPHRAG_TOKEN", ""))
    args = parser.parse_args()
    checks = [("/health/live", "Liveness"), ("/health/ready", "Readiness"), ("/metrics", "Metrics")]
    failed = False
    for path, label in checks:
        ok, detail = check(args.base_url, path)
        print(f"{'PASS' if ok else 'FAIL'} {label}: {detail}")
        failed |= not ok
    if args.token.strip():
        ok, detail = check_authenticated(args.base_url, args.token.strip())
        label = "PASS" if ok else "FAIL"
        print(f"{label} Authenticated API: {detail}")
        failed |= not ok
    else:
        print("SKIP Authenticated API: set AGENTIC_HYBRID_GRAPHRAG_TOKEN or pass --token")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
