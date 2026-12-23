# Image unique de MediMaint AI : sert à la fois pour l'API, le serveur MCP, le bot Telegram et l'initialisation.
# Base Python 3.12 allégée (Debian « slim »).
FROM python:3.12-slim
# Copie l'exécutable uv (gestionnaire de dépendances) depuis son image officielle, en version figée.
COPY --from=ghcr.io/astral-sh/uv:0.9.0 /uv /usr/local/bin/uv
# Bibliothèques système nécessaires à OpenCV/onnxruntime (utilisés par l'OCR) ; cache apt supprimé pour alléger l'image.
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
# Environnement virtuel hors du dossier du code ; textes en UTF-8 ; modèles HuggingFace mis en cache dans /models.
ENV UV_PROJECT_ENVIRONMENT=/opt/venv PATH=/opt/venv/bin:$PATH PYTHONUTF8=1 HF_HOME=/models
# Dépendances d'abord (couche Docker réutilisée tant que pyproject.toml et uv.lock ne changent pas).
COPY pyproject.toml uv.lock ./
# --frozen : versions exactes du fichier uv.lock ; --no-default-groups : sans outils de développement.
RUN uv sync --frozen --no-default-groups --no-cache
# Puis le code de l'application.
COPY . .
# Utilisateur non privilégié : l'application ne tourne pas en root ; il ne peut écrire que dans ces dossiers.
RUN useradd -m app && mkdir -p /app/data /app/models /models && chown -R app /app/data /app/models /app/corpus /models
USER app
