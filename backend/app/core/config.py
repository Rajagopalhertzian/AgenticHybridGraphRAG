from pydantic import model_validator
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
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @model_validator(mode="after")
    def validate_production_secrets(self):
        if self.environment.lower() == "production" and (not self.secret_key or self.secret_key in {"change-me", "replace-with-a-long-random-secret"} or len(self.secret_key) < 32):
            raise ValueError("Production SECRET_KEY must be a unique random value of at least 32 characters")
        return self

settings = Settings()
