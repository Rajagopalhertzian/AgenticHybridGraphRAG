# Trusted reverse-proxy configuration

## Default trust boundary

The API container starts Uvicorn with proxy-header processing explicitly enabled and an explicit trusted-proxy list. TRUSTED_PROXY_IPS defaults to empty: no remote peer is trusted to supply X-Forwarded-For, X-Forwarded-Proto or X-Forwarded-Host. This avoids treating arbitrary client-supplied forwarding headers as authoritative.

The setting accepts a comma-separated list of exact IPv4 or IPv6 addresses only. CIDRs, hostnames, ports and * are rejected. Empty is valid and is the safest default when the deployment does not use a reverse proxy.

## When deploying behind a proxy

1. Identify the source IP address that the backend actually sees for the immediate proxy peer. Do not use the public client IP and do not guess the container subnet.
2. Configure only that exact address in TRUSTED_PROXY_IPS. If multiple known proxy peers connect directly to the backend, list each exact address separated by commas.
3. Configure the proxy to overwrite or safely construct the forwarding headers; it must not pass through untrusted client-supplied X-Forwarded-For, X-Forwarded-Proto or X-Forwarded-Host values.
4. Restrict network access so only the intended proxy can reach the backend listener. The allowlist is not a substitute for firewall/network policy.
5. Confirm the proxy's source address remains stable across restarts and scaling. If it changes, update the exact allowlist; do not widen trust to * or an unverified subnet.

Example only (replace with the actual immediate proxy address):

```env
ENVIRONMENT=production
TRUSTED_PROXY_IPS=10.20.0.15
```

If the backend is directly internet-facing, leave TRUSTED_PROXY_IPS empty and configure TLS at the application or edge. Never trust forwarded headers merely because a request contains them.

## Why this matters

Uvicorn's proxy middleware uses the trusted peer list to decide whether forwarded client address and scheme information can affect the ASGI scope. The application rate limiter keys its IP budget from request.client.host; therefore, trusting an unverified forwarding peer could let callers spoof the IP-based rate-limit identity. Scheme and host forwarding also affect request metadata and URL generation.

The API does not infer trusted proxies from Host, Origin, Docker service names or private network ranges. Configure the actual immediate peer addresses for the deployed topology.
