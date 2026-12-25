"""Configuration : variables d'environnement, budgets et chemins."""
# ============================================================================================
# RÔLE DU FICHIER
# Tous les réglages de MediMaint sont rassemblés ici, en un seul endroit : clés d'API, modèles utilisés,
# chemins des dossiers, ports, budgets (temps, nombre d'appels), quotas.
# Les autres fichiers ne lisent jamais le fichier .env eux-mêmes : ils appellent get_settings() (en bas).
#
# COMMENT ÇA MARCHE
# On utilise pydantic-settings : on déclare une classe avec des champs typés et une valeur par défaut.
# Au démarrage, pydantic remplit chaque champ à partir, dans l'ordre de priorité :
#   1. d'une variable d'environnement du même nom (ex. GROQ_API_KEY pour groq_api_key) ;
#   2. sinon du fichier .env à la racine du projet ;
#   3. sinon de la valeur par défaut écrite ici.
# pydantic vérifie aussi les types : « MAX_SECONDS=abc » dans .env provoquerait une erreur claire au démarrage.
# ============================================================================================
from __future__ import annotations

# lru_cache : mémorise le résultat d'une fonction ; ici, les réglages ne sont lus qu'une seule fois.
from functools import lru_cache
from pathlib import Path

# SecretStr : chaîne « secrète » ; print() affiche « ********** » au lieu de la valeur.
# On lit la vraie valeur explicitement avec .get_secret_value(), uniquement là où on en a besoin.
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Racine du projet (dossier MediMaint_AI), quel que soit le dossier d'où l'on lance Python.
# __file__ = ce fichier (medimaint/config.py) ; .parents[1] remonte de deux niveaux -> dossier MediMaint_AI.
ROOT = Path(__file__).resolve().parents[1]


# BaseSettings : classe de pydantic-settings qui sait lire les variables d'environnement et le .env.
class Settings(BaseSettings):
    # Chaque champ peut être surchargé par une variable d'environnement du même nom (en majuscules)
    # ou par le fichier .env. Une variable vide est ignorée, pour garder la valeur par défaut.
    # extra="ignore" : une variable inconnue dans .env (ex. une ancienne WHATSAPP_TOKEN) est ignorée sans erreur.
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore", env_ignore_empty=True)

    # ------------------------------------------------------------------ modèles de langage (LLM)
    # Fournisseurs LLM
    # Groq est le fournisseur principal ; OpenAI ne sert que de solution de repli si Groq n'est pas configuré.
    # SecretStr empêche qu'une clé apparaisse en clair dans un log ou un message d'erreur.
    groq_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    # « Qwen 3.8 27B » sait lire des images (modèle vision-langage, VLM) : il sert pour toute réponse,
    # car une question peut s'accompagner d'une photo ou s'appuyer sur une figure de manuel.
    vision_model: str = "qwen/qwen3.8-27b"          # modèle multimodal : photos, figures et rédaction des réponses
    # gpt-oss-120b (modèle ouvert hébergé par Groq) : texte seul, plus rapide, utilisé pour les tâches de contrôle.
    # Utiliser deux modèles répartit aussi la consommation sur deux quotas journaliers distincts chez Groq.
    text_model: str = "openai/gpt-oss-120b"         # modèle texte : vérification des preuves et brouillon de ticket
    openai_model: str = "gpt-4o-mini"
    stt_model: str = "whisper-large-v3-turbo"       # reconnaissance vocale (Whisper chez Groq)

    # ------------------------------------------------------------------ secrets de l'application
    # Secrets applicatifs
    # Générés automatiquement par scripts/setup.py dans .env ; jamais versionnés.
    # JWT = « JSON Web Token » : petit texte signé remis à la connexion, renvoyé à chaque requête ;
    # la signature (faite avec ce secret) prouve que le jeton a bien été émis par MediMaint et n'a pas été modifié.
    jwt_secret: SecretStr = SecretStr("")           # signe les jetons de connexion
    approval_secret: SecretStr = SecretStr("")      # signe les jetons d'approbation de ticket (clé distincte)
    # Fernet : chiffrement symétrique (AES + contrôle d'intégrité) de la bibliothèque cryptography.
    data_key: SecretStr = SecretStr("")             # clé Fernet : chiffre photos et conversations au repos
    demo_password: SecretStr = SecretStr("")        # mot de passe commun des comptes de démonstration
    jwt_minutes: int = 480                          # durée de validité d'une session (8 h)

    # ------------------------------------------------------------------ stockage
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

    # ------------------------------------------------------------------ services
    # Services
    # Ports choisis pour ne pas entrer en conflit avec d'autres applications locales (8000, 8501...).
    # Adresse de l'API, utilisée par les clients qui l'appellent (bot Telegram, scripts d'évaluation).
    api_url: str = "http://127.0.0.1:8010"
    # MCP = Model Context Protocol : protocole standard pour exposer des « outils » à un agent d'IA.
    # Notre serveur MCP (medimaint/mcp_server.py) expose l'historique des équipements et la création de tickets.
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8766
    mcp_url: str = "http://127.0.0.1:8766/mcp"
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

    # ------------------------------------------------------------------ recherche documentaire (RAG)
    # Recherche
    warm_up: bool = True                    # précharge les modèles au démarrage de l'API
    # Un « embedding » est une liste de nombres (un vecteur) qui résume le sens d'un texte :
    # deux textes de sens proche ont des vecteurs proches. e5-small produit des vecteurs de 384 nombres.
    embedding_model: str = "intfloat/multilingual-e5-small"                 # vecteurs texte (FR et EN)
    # Le reranker (« re-classeur ») relit chaque paire (question, passage) et donne un score de pertinence
    # plus fin que la simple proximité des vecteurs. Plus lent : on ne l'applique qu'aux 20 meilleurs candidats.
    reranker_base: str = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"      # reranker multilingue d'origine
    # CLIP place images et textes dans le même espace de vecteurs : une phrase peut retrouver une figure.
    clip_image_model: str = "sentence-transformers/clip-ViT-B-32"           # vecteurs des images
    clip_text_model: str = "sentence-transformers/clip-ViT-B-32-multilingual-v1"   # texte -> espace CLIP
    # auto = reranker adapté (fine-tuné) s'il existe dans models/, sinon le reranker d'origine.
    reranker_mode: str = "auto"  # auto | none | base | tuned
    top_k_search: int = 20                  # candidats ramenés par la recherche vectorielle
    top_k_evidence: int = 5                 # extraits finalement transmis au modèle

    # ------------------------------------------------------------------ budgets et limites
    # Ces bornes empêchent qu'une question coûte trop cher ou boucle indéfiniment (garde-fous de l'agent).
    # Budgets du prototype (section 9 du cahier des charges)
    # nombre maximal d'appels au serveur MCP par question
    max_mcp_calls: int = 3
    # nombre maximal d'appels au modèle de langage par question
    max_llm_calls: int = 6
    # temps maximal de traitement d'une question (au-delà : réponse en « mode dégradé »)
    max_seconds: float = 60.0
    # taille maximale d'une photo envoyée (8 Mo)
    max_image_bytes: int = 8 * 1024 * 1024
    max_image_side: int = 1024              # les photos sont réduites à 1024 px avant envoi au modèle
    max_question_chars: int = 2000
    max_audio_bytes: int = 10 * 1024 * 1024     # 10 Mo : plusieurs minutes de parole en Opus, bien plus qu'une question
    daily_voice_per_user: int = 200             # transcriptions par jour et par compte (protège le quota Groq)
    max_context_chars: int = 5000           # taille maximale des extraits envoyés au vérificateur
    max_output_tokens: int = 2000     # en dessous, Qwen abrège ses réponses en plein mot
    daily_requests_per_user: int = 60       # protège le quota du fournisseur contre un usage abusif
    retention_days: int = 30                # photos et conversations purgées au-delà

    # @property : se lit comme un champ (settings.db_url) mais est calculé à chaque lecture.
    @property
    def db_url(self) -> str:
        # PostgreSQL si DATABASE_URL est fourni (Docker), sinon une base SQLite locale.
        return self.database_url or f"sqlite:///{(self.data_dir / 'medimaint.sqlite3').as_posix()}"


# ------------------------------------------------------------------ traçage LangSmith
# LangSmith est un service en ligne de LangChain qui enregistre chaque exécution de l'agent
# (étapes, durées, entrées et sorties du modèle) : utile pour comprendre et déboguer après coup.
def configure_tracing(settings: Settings) -> bool:
    """Active ou coupe le traçage LangSmith selon la configuration ; renvoie vrai s'il est actif."""
    import os
    # LangChain et LangGraph lisent ces variables d'environnement : il suffit de les définir pour que
    # chaque étape soit tracée automatiquement, sans modifier le reste du code.
    active = settings.langsmith_tracing and bool(settings.langsmith_api_key.get_secret_value())
    names = ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGSMITH_PROJECT", "LANGSMITH_ENDPOINT",
             "LANGSMITH_HIDE_INPUTS", "LANGSMITH_HIDE_OUTPUTS", "LANGCHAIN_TRACING_V2")
    # On efface d'abord toute valeur héritée de l'environnement, pour que seul le .env décide.
    for name in names:
        os.environ.pop(name, None)
    # Traçage actif : on renseigne les variables que LangChain, LangGraph et le SDK langsmith lisent.
    if active:
        os.environ["LANGSMITH_TRACING"] = "true"
        os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key.get_secret_value()
        os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
        if settings.langsmith_endpoint:
            os.environ["LANGSMITH_ENDPOINT"] = settings.langsmith_endpoint
        if settings.langsmith_hide_content:
            os.environ["LANGSMITH_HIDE_INPUTS"] = os.environ["LANGSMITH_HIDE_OUTPUTS"] = "true"
    # Sinon on le coupe explicitement (au cas où une variable aurait été définie ailleurs sur la machine).
    else:
        os.environ["LANGSMITH_TRACING"] = "false"
    try:
        # langsmith met en cache la lecture des variables : on vide ce cache pour prendre en compte le changement.
        from langsmith import utils
        utils.get_env_var.cache_clear()
    except (ImportError, AttributeError):
        pass
    return active


# Point d'entrée unique : « from medimaint.config import get_settings » puis « s = get_settings() ».
# Grâce à lru_cache, tous les fichiers partagent le même objet Settings.
@lru_cache
def get_settings() -> Settings:
    # Lu une seule fois par processus (lru_cache) ; le dossier de données est créé au besoin.
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    configure_tracing(settings)
    return settings
