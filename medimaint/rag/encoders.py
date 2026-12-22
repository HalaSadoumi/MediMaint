"""Encodeurs locaux, chargés à la demande et compactés pour un PC de 8 Go."""
from __future__ import annotations

import json
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

from medimaint.config import get_settings

# Un seul calcul à la fois : PyTorch utilise déjà tous les cœurs, et deux calculs simultanés doubleraient la mémoire.
_lock = threading.RLock()


def _compact(model):
    """Table de vocabulaire en demi-précision (~60 % du modèle) ; calculs laissés en float32.

    Sur un CPU sans AVX-512/AMX, tout passer en bfloat16 est environ six fois plus lent.
    """
    import torch

    class CompactEmbedding(torch.nn.Module):
        # Stocke la table en bfloat16 (moitié de mémoire) et convertit en float32 uniquement
        # les lignes réellement utilisées par la phrase en cours.
        def __init__(self, source):
            super().__init__()
            self.weight = torch.nn.Parameter(source.weight.detach().to(torch.bfloat16), requires_grad=False)

        # Récupère les lignes des mots demandés, puis les convertit en float32 pour le calcul.
        def forward(self, ids):
            return torch.nn.functional.embedding(ids, self.weight).float()

    # Remplace chaque table de vocabulaire du modèle par sa version compacte.
    for module in list(model.modules()):
        if isinstance(getattr(module, "word_embeddings", None), torch.nn.Embedding):
            module.word_embeddings = CompactEmbedding(module.word_embeddings)
    return model


def release() -> None:
    """Libère les modèles chargés (entre deux étapes d'ingestion)."""
    import gc
    for cached in (_text_encoder, _clip_text, _clip_image, _cross_encoder):
        cached.cache_clear()
    gc.collect()


# Chaque modèle est chargé au premier usage puis gardé en mémoire (lru_cache).
@lru_cache
def _text_encoder():
    # multilingual-e5-small : vecteurs texte, français et anglais dans le même espace.
    from sentence_transformers import SentenceTransformer
    return _compact(SentenceTransformer(get_settings().embedding_model, device="cpu"))


@lru_cache
def _clip_text():
    # Encodeur de texte multilingue aligné sur CLIP : une question en français peut retrouver une image.
    from sentence_transformers import SentenceTransformer
    return _compact(SentenceTransformer(get_settings().clip_text_model, device="cpu"))


@lru_cache
def _clip_image():
    # Encodeur d'images CLIP (figures des PDF et photos envoyées par l'utilisateur).
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(get_settings().clip_image_model, device="cpu")


def _encode(model, items, batch: int = 16) -> np.ndarray:
    import torch
    with _lock, torch.inference_mode():         # inference_mode : pas de calcul de gradients, moins de mémoire
        vectors = model.encode(items, batch_size=batch, convert_to_tensor=True, show_progress_bar=False)
    # Vecteurs normalisés (longueur 1) : le produit scalaire devient la similarité cosinus.
    vectors = torch.nn.functional.normalize(vectors.float(), dim=1)
    return vectors.cpu().numpy()


# e5 attend les préfixes « passage: » pour les documents et « query: » pour les questions.
def embed_passages(texts: list[str]) -> np.ndarray:
    return _encode(_text_encoder(), [f"passage: {t}" for t in texts])


# Vecteur d'une question (un seul texte).
def embed_query(text: str) -> np.ndarray:
    return _encode(_text_encoder(), [f"query: {text}"])[0]


# Vecteurs CLIP d'images, par lots de 8 (les images prennent plus de mémoire que le texte).
def embed_images(images) -> np.ndarray:
    return _encode(_clip_image(), images, batch=8)


def embed_visual_query(text: str) -> np.ndarray:
    # Texte projeté dans l'espace des images CLIP, pour chercher des figures à partir d'une question.
    return _encode(_clip_text(), [text])[0]


# ----------------------------------------------------------------------- reranker
def tuned_reranker_dir() -> Path | None:
    """Version active du reranker adapté, désignée par models/reranker_active.json."""
    root = get_settings().models_dir
    pointer = root / "reranker_active.json"
    if not pointer.exists():
        return None
    path = root / json.loads(pointer.read_text(encoding="utf-8"))["active"]
    return path if path.exists() else None


def reranker_version() -> str:
    # Mode « auto » : reranker adapté s'il existe, sinon celui d'origine. Enregistré avec chaque exécution.
    mode, tuned = get_settings().reranker_mode, tuned_reranker_dir()
    if mode == "none":
        return "none"
    if mode == "base" or tuned is None:
        return "base:" + get_settings().reranker_base.split("/")[-1]
    return "tuned:" + tuned.name


@lru_cache(maxsize=1)
def _cross_encoder(source: str):
    # Un seul reranker en mémoire à la fois (maxsize=1). max_length=320 tokens : question + passage tronqué.
    # Le modèle adapté est sauvegardé en float16 ; il est rechargé en float32, plus rapide sur ce CPU.
    import torch
    from sentence_transformers import CrossEncoder
    return _compact(CrossEncoder(source, device="cpu", max_length=320, model_kwargs={"dtype": torch.float32}))


def rerank_scores(query: str, passages: list[str]) -> list[float]:
    # Le cross-encoder lit chaque paire (question, passage) ensemble : plus précis que la similarité de vecteurs,
    # mais plus lent, d'où son usage sur une courte liste de candidats seulement.
    import torch
    version = reranker_version()
    source = str(tuned_reranker_dir()) if version.startswith("tuned") else get_settings().reranker_base
    with _lock, torch.inference_mode():
        # activation_fn=Identity : scores bruts (logits), suffisants pour classer.
        scores = _cross_encoder(source).predict([(query, p) for p in passages], batch_size=16,
                                                activation_fn=torch.nn.Identity(), convert_to_tensor=True,
                                                show_progress_bar=False)
    return [float(s) for s in scores.float().reshape(-1)]
