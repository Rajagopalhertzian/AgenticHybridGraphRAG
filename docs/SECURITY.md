# Security checklist

This is not a security-certified production service. Before production:
- Replace development SECRET_KEY and database credentials.
- Add refresh-token rotation, revocation, CSRF protection and secure cookies.
- Add rate limiting and login throttling.
- Add organization membership and administrative workflows.
- Validate uploads and scan files for malware.
- Use private object storage and signed URLs.
- Enforce workspace scope in every database query, graph traversal and cache key.
- Restrict Neo4j credentials and Cypher access.
- Add audit logging, retention and deletion policies.
- Ensure logs and LLM traces do not leak sensitive document content.
- Run dependency/container scans and adversarial cross-tenant tests.
