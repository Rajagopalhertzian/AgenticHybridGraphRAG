import ipaddress
import re
from urllib.parse import urlsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "AgenticHybridGraphRAG"
    environment: str = "development"
    secret_key: str = "change-me"
    access_token_expire_minutes: int = 60
    database_url: str = "sqlite:///./agentic_hybridgraphrag.db"
    upload_dir: str = "./uploads"
    max_upload_mb: int = 30
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str = ""
    qdrant_collection: str = "agentic_hybridgraphrag_chunks"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dimension: int = 384
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_username: str = "neo4j"
    neo4j_password: str = "graphintel-dev-password"
    redis_url: str = "redis://localhost:6379/0"
    job_timeout_seconds: int = 1800
    evaluation_timeout_seconds: int = 7200
    code_version: str = "local"
    ragas_enabled: bool = True
    api_rate_limit_per_minute: int = 120
    api_user_rate_limit_per_minute: int = 60
    max_concurrent_queries_per_user: int = 3
    query_concurrency_lease_seconds: int = 300
    mcp_allowed_hosts: str = "localhost,localhost:*,127.0.0.1,127.0.0.1:*,testserver,testserver:*"
    cors_origins: str = "http://localhost:5173"
    trusted_proxy_ips: str = ""

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, value: str) -> str:
        origins = [item.strip() for item in value.split(",") if item.strip()]
        normalized = []
        for origin in origins:
            try:
                parsed = urlsplit(origin)
                _ = parsed.port
            except ValueError as exc:
                raise ValueError("CORS_ORIGINS contains an invalid origin") from exc
            if (
                parsed.scheme.lower() not in {"http", "https"}
                or not parsed.hostname
                or not parsed.netloc
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path
                or parsed.query
                or parsed.fragment
                or origin == "null"
                or "*" in origin
            ):
                raise ValueError(
                    "CORS_ORIGINS must contain explicit HTTP(S) origins without paths, credentials, or wildcards"
                )
            normalized_origin = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
            if normalized_origin not in normalized:
                normalized.append(normalized_origin)
        if not normalized:
            raise ValueError("CORS_ORIGINS must contain at least one explicit origin")
        return ",".join(normalized)

    @field_validator("mcp_allowed_hosts")
    @classmethod
    def validate_mcp_allowed_hosts(cls, value: str) -> str:
        entries = [item.strip() for item in value.split(",") if item.strip()]
        normalized = []
        for entry in entries:
            wildcard_port = entry.endswith(":*")
            candidate = entry[:-2] if wildcard_port else entry
            try:
                parsed = urlsplit(f"//{candidate}")
                port = parsed.port
            except ValueError as exc:
                raise ValueError("MCP_ALLOWED_HOSTS contains an invalid host or port") from exc
            hostname = parsed.hostname
            if (
                not hostname
                or not parsed.netloc
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path
                or parsed.query
                or parsed.fragment
                or "*" in candidate
            ):
                raise ValueError("MCP_ALLOWED_HOSTS must contain explicit hostnames or IP addresses")
            try:
                ipaddress.ip_address(hostname)
            except ValueError:
                if not re.fullmatch(
                    r"(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*",
                    hostname.lower(),
                ):
                    raise ValueError("MCP_ALLOWED_HOSTS contains an invalid hostname")
            host = f"[{hostname.lower()}]" if ":" in hostname else hostname.lower()
            normalized_entry = host
            if port is not None:
                normalized_entry += f":{port}"
            elif wildcard_port:
                normalized_entry += ":*"
            if normalized_entry not in normalized:
                normalized.append(normalized_entry)
        if not normalized:
            raise ValueError("MCP_ALLOWED_HOSTS must contain at least one explicit host")
        return ",".join(normalized)

    @field_validator("trusted_proxy_ips")
    @classmethod
    def validate_trusted_proxy_ips(cls, value: str) -> str:
        entries = [item.strip() for item in value.split(",") if item.strip()]
        normalized = []
        for entry in entries:
            try:
                address = str(ipaddress.ip_address(entry))
            except ValueError as exc:
                raise ValueError("TRUSTED_PROXY_IPS must contain exact IPv4 or IPv6 addresses; CIDRs and wildcards are not supported") from exc
            if address not in normalized:
                normalized.append(address)
        return ",".join(normalized)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @model_validator(mode="after")
    def validate_production_secrets(self):
        if self.environment.lower() == "production" and (
            not self.secret_key
            or self.secret_key in {"change-me", "replace-with-a-long-random-secret"}
            or len(self.secret_key) < 32
        ):
            raise ValueError("Production SECRET_KEY must be a unique random value of at least 32 characters")
        if self.environment.lower() == "production":
            origins = [urlsplit(value) for value in self.cors_origins.split(",")]
            if any(
                origin.scheme != "https"
                or origin.hostname in {"localhost", "127.0.0.1", "::1"}
                for origin in origins
            ):
                raise ValueError("Production CORS_ORIGINS must use explicit HTTPS origins and cannot target localhost")
            hosts = []
            for value in self.mcp_allowed_hosts.split(","):
                parsed = urlsplit(f"//{value}")
                hosts.append(parsed.hostname)
                if value.endswith(":*"):
                    raise ValueError("Production MCP_ALLOWED_HOSTS cannot use wildcard ports")
            for hostname in hosts:
                try:
                    is_loopback = ipaddress.ip_address(hostname).is_loopback
                except ValueError:
                    is_loopback = hostname in {"localhost", "testserver"}
                if is_loopback:
                    raise ValueError("Production MCP_ALLOWED_HOSTS cannot include loopback or test hosts")
        return self


settings = Settings()
