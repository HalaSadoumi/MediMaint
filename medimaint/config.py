"""Configuration : variables d'environnement, budgets et chemins."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Racine du projet (dossier MediMaint_AI), quel que soit le dossier d'où l'on lance Python.
ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    # Chaque champ peut être surchargé par une variable d'environnement du même nom (en majuscules)
    # ou par le fichier .env. Une variable vide est ignorée, pour garder la valeur par défaut.
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore", env_ignore_empty=True)

    # Fournisseurs LLM
    # Groq est le fournisseur principal ; OpenAI ne sert que de solution de repli si Groq n'est pas configuré.
    # SecretStr empêche qu'une clé apparaisse en clair dans un log ou un message d'erreur.
    groq_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    vision_model: str = "qwen/qwen3.8-27b"          # modèle multimodal : photos, figures et rédaction des réponses
    text_model: str = "openai/gpt-oss-120b"         # modèle texte : vérification des preuves et brouillon de ticket
    openai_model: str = "gpt-4o-mini"
    stt_model: str = "whisper-large-v3-turbo"       # reconnaissance vocale (Whisper chez Groq)

    # Secrets applicatifs
    # Générés automatiquement par scripts/setup.py dans .env ; jamais versionnés.
    jwt_secret: SecretStr = SecretStr("")           # signe les jetons de connexion
    approval_secret: SecretStr = SecretStr("")      # signe les jetons d'approbation de ticket (clé distincte)
    data_key: SecretStr = SecretStr("")             # clé Fernet : chiffre photos et conversations au repos
    demo_password: SecretStr = SecretStr("")        # mot de passe commun des comptes de démonstration
    jwt_minutes: int = 480                          # durée de validité d'une session (8 h)

    # Stockage
    # Sans URL renseignée, tout reste local : SQLite, Qdrant embarqué et fichiers sur disque.
    # Docker Compose renseigne ces URL pour utiliser PostgreSQL, Qdrant serveur et MinIO.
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
    # Ports choisis pour ne pas entrer en conflit avec d'autres applications locales (8000, 8501...).
    api_url: str = "http://127.0.0.1:8010"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8766
    mcp_url: str = "http://127.0.0.1:8766/mcp"
    # Client WhatsApp (API Cloud officielle de Meta) ; voir docs/4_whatsapp.md.
    whatsapp_token: SecretStr = SecretStr("")
    whatsapp_app_secret: SecretStr = SecretStr("")      # vérifie la signature des webhooks
    whatsapp_verify_token: SecretStr = SecretStr("")    # vérifie l'abonnement au webhook
    whatsapp_phone_number_id: str = ""
    whatsapp_users: str = ""                            # liste blanche « numéro:compte,numéro:compte »
    whatsapp_api_version: str = "v23.0"     # reprendre la version affichée dans la console Meta
    # Client Telegram (Bot API officielle) ; voir docs/5_telegram.md.
    telegram_token: SecretStr = SecretStr("")           # jeton donné par @BotFather
    telegram_users: str = ""                            # liste blanche « identifiant:compte,identifiant:compte »

    # Traçabilité LangSmith (facultative, désactivée par défaut) ; voir docs/7_langsmith.md.
    # Activée, chaque exécution de l'agent (étapes, appels au modèle, recherche, appels MCP) est envoyée à LangSmith.
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr = SecretStr("")
    langsmith_project: str = "medimaint"
    langsmith_endpoint: str = ""                        # vide : serveur par défaut (https://api.smith.langchain.com)
    langsmith_hide_content: bool = False                # vrai : seules la structure et les durées sont envoyées

    # Recherche
    warm_up: bool = True                    # précharge les modèles au démarrage de l'API
    embedding_model: str = "intfloat/multilingual-e5-small"                 # vecteurs texte (FR et EN)
    reranker_base: str = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"      # reranker multilingue d'origine
    clip_image_model: str = "sentence-transformers/clip-ViT-B-32"           # vecteurs des images
    clip_text_model: str = "sentence-transformers/clip-ViT-B-32-multilingual-v1"   # texte -> espace CLIP
    reranker_mode: str = "auto"  # auto | none | base | tuned
    top_k_search: int = 20                  # candidats ramenés par la recherche vectorielle
    top_k_evidence: int = 5                 # extraits finalement transmis au modèle

    # Budgets du prototype (section 9 du cahier des charges)
    max_mcp_calls: int = 3
    max_llm_calls: int = 6
    max_seconds: float = 60.0
    max_image_bytes: int = 8 * 1024 * 1024
    max_image_side: int = 1024              # les photos sont réduites à 1024 px avant envoi au modèle
    max_question_chars: int = 2000
    max_audio_bytes: int = 10 * 1024 * 1024     # 10 Mo : plusieurs minutes de parole en Opus, bien plus qu'une question
    daily_voice_per_user: int = 200             # transcriptions par jour et par compte (protège le quota Groq)
    max_context_chars: int = 5000           # taille maximale des extraits envoyés au vérificateur
    max_output_tokens: int = 2000     # en dessous, Qwen abrège ses réponses en plein mot
    daily_requests_per_user: int = 60       # protège le quota du fournisseur contre un usage abusif
    retention_days: int = 30                # photos et conversations purgées au-delà

    @property
    def db_url(self) -> str:
        # PostgreSQL si DATABASE_URL est fourni (Docker), sinon une base SQLite locale.
        return self.database_url or f"sqlite:///{(self.data_dir / 'medimaint.sqlite3').as_posix()}"


def configure_tracing(settings: Settings) -> bool:
    """Active ou coupe le traçage LangSmith selon la configuration ; renvoie vrai s'il est actif."""
    import os
    # LangChain et LangGraph lisent ces variables d'environnement : il suffit de les définir pour que
    # chaque étape soit tracée automatiquement, sans modifier le reste du code.
    active = settings.langsmith_tracing and bool(settings.langsmith_api_key.get_secret_value())
    names = ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGSMITH_PROJECT", "LANGSMITH_ENDPOINT",
             "LANGSMITH_HIDE_INPUTS", "LANGSMITH_HIDE_OUTPUTS", "LANGCHAIN_TRACING_V2")
    for name in names:
        os.environ.pop(name, None)
    if active:
        os.environ["LANGSMITH_TRACING"] = "true"
        os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key.get_secret_value()
        os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
        if settings.langsmith_endpoint:
            os.environ["LANGSMITH_ENDPOINT"] = settings.langsmith_endpoint
        if settings.langsmith_hide_content:
            os.environ["LANGSMITH_HIDE_INPUTS"] = os.environ["LANGSMITH_HIDE_OUTPUTS"] = "true"
    else:
        os.environ["LANGSMITH_TRACING"] = "false"
    try:
        # langsmith met en cache la lecture des variables : on vide ce cache pour prendre en compte le changement.
        from langsmith import utils
        utils.get_env_var.cache_clear()
    except (ImportError, AttributeError):
        pass
    return active


@lru_cache
def get_settings() -> Settings:
    # Lu une seule fois par processus (lru_cache) ; le dossier de données est créé au besoin.
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    configure_tracing(settings)
    return settings
