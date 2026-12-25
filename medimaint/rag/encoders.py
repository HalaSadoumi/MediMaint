"""Encodeurs locaux, chargés à la demande et compactés pour un PC de 8 Go."""
# ============================================================================================
# RÔLE DU FICHIER
# Transforme du texte et des images en VECTEURS (embeddings), et calcule les scores du reranker.
#
# QU'EST-CE QU'UN EMBEDDING ?
# Un réseau de neurones lit un texte et produit une liste de nombres (ici 384 pour e5-small, 512 pour CLIP).
# Ces nombres ne se lisent pas un par un : c'est leur ensemble qui « résume le sens ». Deux textes qui
# parlent de la même chose (même dans deux langues) donnent des vecteurs proches. Chercher des passages
# pertinents revient alors à chercher les vecteurs les plus proches de celui de la question.
#
# LES QUATRE MODÈLES (tous locaux, exécutés sur le processeur, téléchargés une fois depuis HuggingFace)
#   - e5-small multilingue    : texte -> vecteur (questions et passages, français et anglais).
#   - CLIP image              : image -> vecteur (figures des manuels, photos des techniciens).
#   - CLIP texte multilingue  : texte -> vecteur dans le MÊME espace que les images (« trouve-moi le schéma de... »).
#   - reranker (cross-encoder): (question, passage) -> score de pertinence ; existe en version d'origine
#                               et en version adaptée (fine-tunée) par training/train_reranker.py.
#
# CONTRAINTE DU PC (8 Go, pas de carte graphique)
# Les modèles sont chargés à la demande, gardés en mémoire, et « compactés » (_compact) pour tenir en RAM.
# ============================================================================================
from __future__ import annotations

import json
import threading
from functools import lru_cache
from pathlib import Path

# numpy : calcul numérique ; les vecteurs sont renvoyés sous forme de tableaux numpy.
import numpy as np

from medimaint.config import get_settings

# Un seul calcul à la fois : PyTorch utilise déjà tous les cœurs, et deux calculs simultanés doubleraient la mémoire.
# RLock (verrou « réentrant ») : le même fil peut le reprendre sans se bloquer lui-même.
_lock = threading.RLock()


# Un modèle de langage commence par une grande table qui associe à chaque mot (token) un vecteur.
# Cette table occupe la majorité de la mémoire de ces petits modèles : la stocker en demi-précision
# (16 bits au lieu de 32) économise beaucoup de RAM, pour une perte de précision négligeable.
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


# Verrou tenu pendant tout le préchargement des modèles (au démarrage de l'API).
_warming = threading.Lock()


def warm_up() -> None:
    """Charge les trois modèles par un premier calcul factice (texte, CLIP, reranker)."""
    with _warming:
        embed_query("préchauffage")
        embed_visual_query("préchauffage")
        rerank_scores("préchauffage", ["texte"])


def wait_for_warm_up() -> None:
    """Attend la fin d'un préchargement en cours ; rend la main tout de suite s'il n'y en a pas.

    Appelé avant de démarrer le chronomètre d'une question : une question posée juste après le lancement
    ne doit pas épuiser son budget de 60 s à attendre le chargement des modèles (mode dégradé injustifié).
    """
    with _warming:
        pass


# Utilisé par scripts/ingest.py : après l'encodage du texte, on libère e5 avant de charger CLIP (RAM limitée).
def release() -> None:
    """Libère les modèles chargés (entre deux étapes d'ingestion)."""
    # gc : « garbage collector » (ramasse-miettes) ; gc.collect() libère tout de suite la mémoire inutilisée.
    import gc
    for cached in (_text_encoder, _clip_text, _clip_image, _cross_encoder):
        cached.cache_clear()
    gc.collect()


# Chaque modèle est chargé au premier usage puis gardé en mémoire (lru_cache).
@lru_cache
def _text_encoder():
    # multilingual-e5-small : vecteurs texte, français et anglais dans le même espace.
    from sentence_transformers import SentenceTransformer
    # SentenceTransformer : bibliothèque qui charge un modèle d'embedding et fournit .encode(textes).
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


# Fonction commune : encode une liste (textes ou images) par lots de `batch` éléments.
def _encode(model, items, batch: int = 16) -> np.ndarray:
    import torch
    with _lock, torch.inference_mode():         # inference_mode : pas de calcul de gradients, moins de mémoire
        # convert_to_tensor=True : résultat sous forme de tenseur PyTorch (tableau de nombres).
        vectors = model.encode(items, batch_size=batch, convert_to_tensor=True, show_progress_bar=False)
    # Vecteurs normalisés (longueur 1) : le produit scalaire devient la similarité cosinus.
    # « Similarité cosinus » : mesure l'angle entre deux vecteurs (1 = même direction = même sens, 0 = sans rapport).
    vectors = torch.nn.functional.normalize(vectors.float(), dim=1)
    return vectors.cpu().numpy()


# e5 attend les préfixes « passage: » pour les documents et « query: » pour les questions.
def embed_passages(texts: list[str]) -> np.ndarray:
    # Les préfixes font partie de l'entraînement du modèle e5 : les oublier dégrade la qualité de recherche.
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


# LE RERANKER
# La recherche par vecteurs est rapide mais approximative : question et passage sont encodés SÉPARÉMENT.
# Le cross-encoder, lui, lit question ET passage ENSEMBLE et juge finement leur correspondance.
# Pipeline : Qdrant ramène 20 candidats -> le reranker les note -> on garde les 5 meilleurs.
# ----------------------------------------------------------------------- reranker
def tuned_reranker_dir() -> Path | None:
    """Version active du reranker adapté, désignée par models/reranker_active.json."""
    root = get_settings().models_dir
    # reranker_active.json contient par exemple {"active": "reranker-20261221-1520"}.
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


# lru_cache(maxsize=1) : si la source change (base <-> adapté), l'ancien modèle est remplacé, pas ajouté.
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
    # str(chemin) du dossier du modèle adapté, ou nom HuggingFace du modèle d'origine.
    source = str(tuned_reranker_dir()) if version.startswith("tuned") else get_settings().reranker_base
    with _lock, torch.inference_mode():
        # activation_fn=Identity : scores bruts (logits), suffisants pour classer.
        # predict reçoit une liste de paires (question, passage) et renvoie un score par paire.
        scores = _cross_encoder(source).predict([(query, p) for p in passages], batch_size=16,
                                                activation_fn=torch.nn.Identity(), convert_to_tensor=True,
                                                show_progress_bar=False)
    # Conversion en liste de nombres Python ordinaires (float), plus simple à manipuler ensuite.
    return [float(s) for s in scores.float().reshape(-1)]
