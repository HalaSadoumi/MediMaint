"""Adaptation du petit reranker multilingue sur CPU, comparée aux deux références.

Usage : uv run python -m training.train_reranker [--epochs 3]   (API arrêtée)
Le modèle adapté n'est activé que s'il dépasse le reranker d'origine sur la VALIDATION.
Le test (types d'équipement jamais vus) ne sert qu'au rapport.
"""
# ============================================================================================
# LE FINE-TUNING EN BREF
# « Fine-tuner » = reprendre un modèle déjà entraîné (ici le reranker multilingue mmarco-mMiniLMv2, entraîné sur
# des millions de paires question/passage du web) et continuer son entraînement sur NOS données (maintenance
# biomédicale), pour qu'il s'adapte à notre vocabulaire et à nos pièges.
#
# POURQUOI LE RERANKER ET PAS LE LLM ?
#   - Le LLM (27 à 120 milliards de paramètres) est hébergé chez Groq, qui ne permet pas de l'entraîner,
#     et serait impossible à entraîner sur un PC sans carte graphique.
#   - Le reranker est petit (~120 millions de paramètres) : entraînable sur le processeur en quelques dizaines de minutes.
#   - Dans un RAG, la qualité des passages trouvés conditionne tout : améliorer le classement améliore les réponses.
#
# DÉROULEMENT
#   1. Mesures de référence (validation et test) : sans reranker, puis avec le reranker d'origine.
#   2. Entraînement sur les triplets « train » pendant quelques époques ; mesure sur la validation après chacune.
#   3. On garde la meilleure époque, SEULEMENT si elle bat le reranker d'origine sur la validation.
#   4. Mesure finale sur le test, sauvegarde datée (models/reranker-AAAAMMJJ-HHMM), bascule du pointeur
#      models/reranker_active.json, rapport evaluation/reranker_report.json et suivi dans MLflow.
# ============================================================================================
from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path

# torch (PyTorch) : bibliothèque de réseaux de neurones (calculs, gradients, optimiseurs).
import torch
from sqlalchemy import select

# transformers (HuggingFace) : chargement du modèle pré-entraîné et de son « tokenizer » (découpe du texte en tokens).
from transformers import AutoModelForSequenceClassification, AutoTokenizer

# summarize : calcule Recall@5, nDCG@5 et MRR@10 (voir evaluation/metrics.py).
from evaluation.metrics import summarize
from medimaint.config import ROOT, get_settings
from medimaint.db import Element, session
from medimaint.rag import encoders, index
from medimaint.rag.retriever import passage_text

HERE = Path(__file__).resolve().parent
# Longueur maximale (en tokens) d'une paire question + passage : borne la mémoire et le temps de calcul.
MAX_LEN = 256


# Scores du reranker pour une question et une liste de passages, par lots de 16.
def score(model, tok, query: str, passages: list[str]) -> list[float]:
    out: list[float] = []
    with torch.inference_mode():
        for i in range(0, len(passages), 16):
            # Le tokenizer forme des paires (question, passage) ; seul le passage est tronqué si la paire dépasse 256 tokens.
            batch = tok([query] * len(passages[i:i + 16]), passages[i:i + 16], truncation="only_second", padding=True,
                        max_length=MAX_LEN, return_tensors="pt")
            # Le modèle renvoie un score (logit) par paire : plus il est élevé, plus le passage répond à la question.
            out += model(**batch).logits.reshape(-1).tolist()
    return out


def build_pools(triplets: list[dict], elements: dict[str, Element]) -> list[dict]:
    """Candidats fixes (20 premiers de l'index texte), identiques pour les trois systèmes."""
    # Regroupe les triplets d'une même question : toutes leurs bonnes réponses forment l'ensemble « gold ».
    # Un « pool » = une question + ses bonnes réponses (« gold ») + ses 20 candidats.
    pools: dict[tuple, dict] = {}
    for t in triplets:
        # Question qui nomme l'équipement : recherche sans filtre de type ; sinon, filtrée par type (comme en production).
        scope = None if t["named"] else t["equipment_type"]
        pool = pools.setdefault((t["query"], scope, t["brand"]), {"query": t["query"], "named": t["named"],
                                                                  "gold": set()})
        pool["gold"].update(t["gold_uids"])
    for (query, scope, brand), pool in pools.items():
        # Les 20 premiers candidats de l'index : les trois systèmes comparés reclassent exactement la même liste.
        hits = index.search("text", encoders.embed_query(query), ("respiratoire", "neonatalogie", "responsables"),
                            scope, None if pool["named"] else brand, 20, figure=False)
        pool["candidates"] = [u for u, _ in hits if u in elements]
    return list(pools.values())


# Classe chaque liste de candidats (ordre de l'index si model est None, sinon ordre du reranker) puis calcule
# Recall@5, nDCG@5 et MRR@10 par rapport aux bonnes réponses.
def evaluate(pools: list[dict], elements: dict, model=None, tok=None) -> dict:
    rows = []
    for p in pools:
        ranked = p["candidates"]
        if model is not None:
            texts = [passage_text(elements[u], p["named"], False) for u in ranked]
            scores = score(model, tok, p["query"], texts)
            # Tri des candidats par score décroissant.
            ranked = [u for _, u in sorted(zip(scores, ranked, strict=True), key=lambda x: -x[0])]
        rows.append((ranked, p["gold"]))
    return summarize(rows)


def main() -> None:
    # Options en ligne de commande : nombre d'époques (passages complets sur les données) et taux d'apprentissage.
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=int, default=3)
    # lr (« learning rate », taux d'apprentissage) : taille des pas de correction ; 3e-5 = 0,00003 (petit, car on affine).
    parser.add_argument("--lr", type=float, default=3e-5)
    args = parser.parse_args()
    s = get_settings()
    # Graines fixes : entraînement reproductible.
    torch.manual_seed(7)
    rng = random.Random(7)
    # Triplets produits par training/build_triplets.py (un objet JSON par ligne).
    triplets = [json.loads(line) for line in (HERE / "triplets.jsonl").read_text(encoding="utf-8").splitlines()]
    with session() as db:
        elements = {e.uid: e for e in db.scalars(select(Element))}
    split = {name: [t for t in triplets if t["split"] == name] for name in ("train", "validation", "test")}
    # Les candidats sont calculés une fois pour toutes, puis l'index est libéré pour économiser la mémoire.
    pools = {name: build_pools(split[name], elements) for name in ("validation", "test")}
    encoders.release()
    index.client().close()          # libère l'index : l'application reste utilisable

    s.models_dir.mkdir(parents=True, exist_ok=True)
    # Modèle de départ : le reranker multilingue d'origine, chargé en float32 (calcul précis et rapide sur ce CPU).
    tok = AutoTokenizer.from_pretrained(s.reranker_base)
    # AutoModelForSequenceClassification : le modèle lit une paire de textes et produit un score.
    model = AutoModelForSequenceClassification.from_pretrained(s.reranker_base, dtype=torch.float32)
    model.eval()
    # Mesures de référence avant entraînement : sans reranker, puis avec le reranker d'origine.
    report = {"triplets": {k: len(v) for k, v in split.items()}, "epochs": args.epochs, "lr": args.lr,
              "base_model": s.reranker_base, "index": index.active_version(), "history": []}
    for name, pool in pools.items():
        report[name] = {"sans_reranker": evaluate(pool, elements),
                        "reranker_origine": evaluate(pool, elements, model, tok)}
        print(name, report[name], flush=True)

    # Vocabulaire et 6 premières couches gelés : moins de mémoire, moins de surapprentissage.
    # « Geler » une couche = ne pas modifier ses paramètres. Les premières couches captent la langue en général
    # (utile tel quel) ; on n'adapte que les dernières, plus spécialisées.
    layers = model.base_model.encoder.layer
    for module in (model.base_model.embeddings, *layers[:6]):
        for parameter in module.parameters():
            parameter.requires_grad = False
    # Seuls les paramètres non gelés (les 6 dernières couches et la tête de classement) sont entraînés.
    params = [p for p in model.parameters() if p.requires_grad]
    # AdamW avec décroissance des poids ; le taux d'apprentissage baisse linéairement jusqu'à 10 % en fin d'entraînement.
    # AdamW : algorithme d'optimisation standard ; weight_decay : petite pénalité qui limite le surapprentissage.
    optimizer = torch.optim.AdamW(params, lr=args.lr, weight_decay=0.01)
    # Lots de 8 triplets ; steps = nombre total de mises à jour, pour faire décroître le taux d'apprentissage.
    size, steps = 8, args.epochs * (len(split["train"]) // 8)
    scheduler = torch.optim.lr_scheduler.LinearLR(optimizer, 1.0, 0.1, total_iters=steps)
    # Score à battre : le reranker d'origine sur la validation.
    best, best_state, started = report["validation"]["reranker_origine"]["ndcg@5"], None, time.time()
    # Une époque = un passage complet sur les triplets d'entraînement, dans un ordre mélangé.
    for epoch in range(1, args.epochs + 1):
        # Mode entraînement (active le dropout) ; model.eval() le désactive pour les mesures.
        model.train()
        rng.shuffle(split["train"])
        total = 0.0
        for i in range(0, len(split["train"]) - size + 1, size):
            batch = split["train"][i:i + size]
            queries = [t["query"] for t in batch]
            # Un seul passage dans le modèle pour 8 paires (question, positif) et 8 paires (question, négatif).
            enc = tok(queries * 2, [t["positive"] for t in batch] + [t["negative"] for t in batch],
                      truncation="only_second", padding=True, max_length=MAX_LEN, return_tensors="pt")
            # Ligne 0 : scores des 8 passages positifs ; ligne 1 : scores des 8 passages négatifs.
            logits = model(**enc).logits.reshape(2, size)
            # softplus(négatif - positif) : la perte baisse quand le passage positif obtient un meilleur score que le négatif.
            loss = torch.nn.functional.softplus(logits[1] - logits[0]).mean()       # perte par paires
            # Rétropropagation : calcule comment modifier chaque paramètre pour réduire la perte.
            loss.backward()
            # Limite la norme des gradients : évite les mises à jour trop brutales.
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            # Applique la mise à jour, fait évoluer le taux d'apprentissage, puis remet les gradients à zéro.
            optimizer.step()
            scheduler.step()
            optimizer.zero_grad(set_to_none=True)
            total += loss.item()
        model.eval()
        # Mesure sur la validation à la fin de chaque époque ; seule la meilleure époque est conservée.
        val = evaluate(pools["validation"], elements, model, tok)
        report["history"].append({"epoch": epoch, "loss": round(total / (len(split["train"]) // size), 4), **val})
        print(report["history"][-1], f"{time.time() - started:.0f} s", flush=True)
        # Meilleure que tout ce qui précède (y compris le reranker d'origine) : on garde cette version.
        if val["ndcg@5"] > best:
            best = val["ndcg@5"]
            # Copie des poids (sans la table de vocabulaire, gelée et donc inchangée).
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items() if "embeddings" not in k}
            # Sauvegarde intermédiaire : une interruption ne fait pas perdre la meilleure époque.
            torch.save(best_state, s.models_dir / "reranker_checkpoint.pt")
    report["train_seconds"] = round(time.time() - started)
    if best_state:
        model.load_state_dict(best_state, strict=False)
    for name, pool in pools.items():
        # Mesure finale du modèle retenu sur la validation et sur le test (types jamais vus).
        report[name]["reranker_adapte"] = evaluate(pool, elements, model, tok)
        print(name, "adapté", report[name]["reranker_adapte"], flush=True)
    # Activé seulement si l'adaptation a battu le reranker d'origine sur la validation.
    report["active"] = best_state is not None
    if best_state:
        # Version datée, ex. reranker-20261221-1520.
        version = "reranker-" + time.strftime("%Y%m%d-%H%M")
        target = s.models_dir / version
        # Sauvegarde en float16 (deux fois plus léger), puis bascule du pointeur ; l'ancienne version reste en « previous ».
        model.half().save_pretrained(target)
        tok.save_pretrained(target)
        pointer = s.models_dir / "reranker_active.json"
        previous = json.loads(pointer.read_text())["active"] if pointer.exists() else None
        pointer.write_text(json.dumps({"active": version, "previous": previous}))
        report["version"] = version
    (ROOT / "evaluation" / "reranker_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                                              encoding="utf-8")
    log_mlflow(report)


# Enregistre paramètres, métriques et rapport complet dans MLflow (base locale mlflow.db).
# MLflow : outil de suivi d'expériences. Chaque entraînement y est enregistré (paramètres, mesures, rapport) :
# on peut comparer les essais dans l'interface « mlflow ui ».
def log_mlflow(report: dict) -> None:
    import mlflow
    mlflow.set_tracking_uri(f"sqlite:///{(ROOT / 'mlflow.db').as_posix()}")
    mlflow.set_experiment("medimaint-reranker")
    with mlflow.start_run(run_name=report.get("version", "non activé")):
        mlflow.log_params({k: report[k] for k in ("base_model", "epochs", "lr", "index")} | report["triplets"])
        for name in ("validation", "test"):
            for system, values in report[name].items():
                # MLflow n'accepte pas « @ » dans les noms de mesures : « ndcg@5 » devient « ndcg_at_5 ».
                mlflow.log_metrics({f"{name}_{system}_{k.replace('@', '_at_')}": v for k, v in values.items()})
        mlflow.log_dict(report, "report.json")


if __name__ == "__main__":
    main()
