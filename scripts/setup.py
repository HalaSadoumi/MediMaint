"""Installation en une commande : secrets, corpus réel, base, index.

Usage : uv run python -m scripts.setup
"""
# ============================================================================================
# RÔLE DU FICHIER
# Installation complète en une commande (appelée par start.ps1 au premier lancement, et par Docker) :
#   1. crée le fichier .env et génère les secrets manquants (clés de signature, clé de chiffrement, mot de passe) ;
#   2. télécharge le corpus réel (corpus/download.py) ;
#   3. remplit la base : comptes de démonstration, inventaire, rapports FDA ;
#   4. construit l'index de recherche (scripts/ingest.py).
# Relancer le script ne casse rien : les secrets existants sont gardés, les lignes en base sont mises à jour (merge).
# ============================================================================================
from __future__ import annotations

import json
import re

# secrets : générateur aléatoire de qualité cryptographique (à préférer à random pour des clés).
import secrets
import sys

from cryptography.fernet import Fernet

from medimaint.config import ROOT, get_settings


# Crée ou complète le fichier .env : chaque secret manquant est généré au hasard, les valeurs existantes sont gardées.
def ensure_env() -> None:
    path = ROOT / ".env"
    # Point de départ : le .env existant, ou le modèle .env.example lors de la toute première installation.
    text = path.read_text(encoding="utf-8") if path.exists() else (ROOT / ".env.example").read_text(encoding="utf-8")
    # Chaque secret est associé à sa fonction de génération (aléatoire cryptographique, module secrets).
    # token_urlsafe(48) : 48 octets aléatoires encodés en texte (environ 64 caractères), utilisables dans un fichier.
    for name, make in (("JWT_SECRET", lambda: secrets.token_urlsafe(48)),
                       ("APPROVAL_SECRET", lambda: secrets.token_urlsafe(48)),
                       ("DATA_KEY", lambda: Fernet.generate_key().decode()),
                       ("DEMO_PASSWORD", lambda: secrets.token_urlsafe(9)),
                       ("MINIO_SECRET_KEY", lambda: secrets.token_urlsafe(24))):
        # Variable absente ou vide : on la remplit (ligne « NOM= » existante) ou on l'ajoute à la fin.
        # rf"^{name}=.+$" : « ligne qui commence par NOM= suivi d'au moins un caractère » (re.MULTILINE : ^ et $ par ligne).
        if not re.search(rf"^{name}=.+$", text, re.MULTILINE):
            line = f"{name}={make()}"
            text = re.sub(rf"^{name}=$", line, text, flags=re.MULTILINE) if re.search(rf"^{name}=$", text, re.MULTILINE) \
                else f"{text.rstrip()}\n{line}\n"
    path.write_text(text, encoding="utf-8")
    # Force la relecture de la configuration avec les nouveaux secrets.
    get_settings.cache_clear()


# Remplit la base : comptes de démonstration fictifs, inventaire fictif et rapports FDA réels.
def seed_database() -> None:
    from corpus.download import FDA_FILE
    from corpus.equipment import ASSETS, NEONATALOGIE, RESPIRATOIRE, RESPONSABLES, TYPES
    from medimaint.db import Equipment, Incident, User, session
    from medimaint.security import MANAGER, hash_password

    # Un même mot de passe pour les trois comptes de démonstration, lu dans .env.
    password = get_settings().demo_password.get_secret_value()
    # Trois profils pour montrer le contrôle d'accès : une technicienne respiratoire, un technicien
    # néonatalogie et une responsable qui voit tout.
    users = [("amina", "Technicienne respiratoire (fictive)", "technicien", [RESPIRATOIRE]),
             ("karim", "Technicien néonatalogie (fictif)", "technicien", [NEONATALOGIE]),
             ("leila", "Responsable maintenance (fictive)", MANAGER, [RESPIRATOIRE, NEONATALOGIE, RESPONSABLES])]
    with session() as db:
        for username, name, role, groups in users:
            # merge : insère la ligne ou la met à jour si elle existe déjà (relancer le script ne crée pas de doublon).
            db.merge(User(username=username, full_name=name, role=role, groups=groups,
                          password_hash=hash_password(password)))
        # Inventaire fictif : un équipement par marque documentée (voir corpus/equipment.py).
        for a in ASSETS:
            t = TYPES[a["type"]]
            db.merge(Equipment(id=a["id"], equipment_type=t.id, brand=a["brand"], family=t.family, group=t.group,
                               name=f"{t.name}{' ' + a['brand'] if a['brand'] else ''}"))
        # Rapports FDA : textes publics conservés tels quels ; champs manquants remplacés par « non indiqué(e) ».
        for e in json.loads(FDA_FILE.read_text(encoding="utf-8")):
            db.merge(Incident(report_number=e["report_number"], equipment_type=e["equipment_type"], date=e["date"],
                              device_brand=(e["device_brand"] or "non indiquée")[:200],
                              manufacturer=(e["manufacturer"] or "non indiqué")[:200],
                              matched_brand=e["brand_query"], problems=e["problems"], narrative=e["narrative"]))
        db.commit()


# Installation complète : secrets, téléchargement du corpus, base de données, puis index.
def main() -> None:
    if "--skip-env" not in sys.argv:        # en conteneur, les secrets viennent de l'environnement
        ensure_env()
    # Imports tardifs : ils ne sont chargés qu'une fois le fichier .env prêt.
    from corpus import download
    from scripts import ingest
    # Ordre : 1) télécharger le corpus réel, 2) remplir la base, 3) construire l'index de recherche.
    download.main()
    seed_database()
    ingest.run()
    print("\nComptes de démonstration : amina (respiratoire), karim (néonatalogie), leila (responsable).")
    print("Le mot de passe commun est la valeur DEMO_PASSWORD du fichier .env.")


if __name__ == "__main__":
    main()
