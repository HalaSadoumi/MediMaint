"""Configuration : variables d'environnement, budgets et chemins."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore", env_ignore_empty=True)

    # Fournisseurs LLM
    groq_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    vision_model: str = "qwen/qwen3.8-27b"
    text_model: str = "openai/gpt-oss-120b"
    openai_model: str = "gpt-4o-mini"

    # Secrets applicatifs
    jwt_secret: SecretStr = SecretStr("")
    approval_secret: SecretStr = SecretStr("")
    data_key: SecretStr = SecretStr("")
    demo_password: SecretStr = SecretStr("")
    jwt_minutes: int = 480

    # Stockage
    data_dir: Path = ROOT / "data"
    corpus_dir: Path = ROOT / "corpus"
    models_dir: Path = ROOT / "models"
    database_url: str = ""
    qdrant_url: str = ""
    minio_endpoint: str = ""
    minio_access_key: str = ""
    minio_secret_key: SecretStr = SecretStr("")
    minio_bucket: str = "medimaint"

    # Services
    api_url: str = "http://127.0.0.1:8010"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8766
    mcp_url: str = "http://127.0.0.1:8766/mcp"
    whatsapp_token: SecretStr = SecretStr("")
    whatsapp_app_secret: SecretStr = SecretStr("")
    whatsapp_verify_token: SecretStr = SecretStr("")
    whatsapp_phone_number_id: str = ""
    whatsapp_users: str = ""
    whatsapp_api_version: str = "v23.0"     # reprendre la version affichée dans la console Meta

    # Recherche
    warm_up: bool = True
    embedding_model: str = "intfloat/multilingual-e5-small"
    reranker_base: str = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
    clip_image_model: str = "sentence-transformers/clip-ViT-B-32"
    clip_text_model: str = "sentence-transformers/clip-ViT-B-32-multilingual-v1"
    reranker_mode: str = "auto"  # auto | none | base | tuned
    top_k_search: int = 20
    top_k_evidence: int = 5

    # Budgets du prototype (section 9 du cahier des charges)
    max_mcp_calls: int = 3
    max_llm_calls: int = 6
    max_seconds: float = 60.0
    max_image_bytes: int = 8 * 1024 * 1024
    max_image_side: int = 1024
    max_question_chars: int = 2000
    max_context_chars: int = 5000
    max_output_tokens: int = 2000     # en dessous, Qwen abrège ses réponses en plein mot
    daily_requests_per_user: int = 60
    retention_days: int = 30

    @property
    def db_url(self) -> str:
        return self.database_url or f"sqlite:///{(self.data_dir / 'medimaint.sqlite3').as_posix()}"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return settings
