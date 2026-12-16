"""Deployment smoke checks for a running AgenticHybridGraphRAG API.

Run after deployment: python scripts/smoke_check.py --base-url https://api.example.com
Readiness validates the configured database, Redis, Qdrant and Neo4j dependencies.
This script deliberately does not print response bodies or environment values.
"""
from __future__ import annotations

import argparse
import json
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8001")
    args = parser.parse_args()
    checks = [("/health/live", "Liveness"), ("/health/ready", "Readiness"), ("/metrics", "Metrics")]
    failed = False
    for path, label in checks:
        ok, detail = check(args.base_url, path)
        print(f"{'PASS' if ok else 'FAIL'} {label}: {detail}")
        failed |= not ok
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
