"""Jetons de test pour explorer le serveur MCP avec MCP Inspector (voir docs/6_mcp_inspector.md).

Usage :
  uv run python -m scripts.mcp_token amina                         jeton d'accès (60 min) au nom d'amina
  uv run python -m scripts.mcp_token amina --approve CONC-AIRSEP "Titre" "Description"
                                                                   + jeton d'approbation pour CE contenu exact

Les jetons sont signés avec les secrets du fichier .env : ils ne valent que pour cette installation.
"""
# Script d'aide pour les démonstrations : il fabrique les jetons qu'on colle dans MCP Inspector,
# l'outil graphique officiel pour tester un serveur MCP à la main.
from __future__ import annotations

# argparse : lecture des arguments de la ligne de commande (nom du compte, options --minutes et --approve).
import argparse
import uuid

from medimaint.agent.graph import principal_of
from medimaint.security import issue_access_token, issue_approval_token, ticket_digest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("user", help="compte de démonstration : amina, karim ou leila")
    parser.add_argument("--minutes", type=int, default=60, help="durée de validité du jeton d'accès")
    # nargs=3 : l'option --approve attend exactement trois valeurs (équipement, titre, description).
    parser.add_argument("--approve", nargs=3, metavar=("EQUIPEMENT", "TITRE", "DESCRIPTION"),
                        help="émet aussi un jeton d'approbation lié à ce contenu exact")
    args = parser.parse_args()
    # Droits relus en base : un compte inconnu est refusé ici comme dans l'application.
    principal = principal_of(args.user)
    print("Serveur  : http://127.0.0.1:8766/mcp   (transport « Streamable HTTP »)")
    print(f"Compte   : {principal.username} ({principal.role}, groupes : {', '.join(principal.groups)})")
    print("En-tête  : Authorization")
    print(f"Valeur   : Bearer {issue_access_token(principal, minutes=args.minutes)}")
    if args.approve:
        equipment, title, description = args.approve
        # Même calcul que l'agent : l'approbation ne vaut que pour cet équipement, ce titre et cette description.
        token = issue_approval_token(principal, ticket_digest(equipment, title, description), uuid.uuid4().hex)
        print("\nArguments de create_ticket (à recopier à l'identique ; valable 10 minutes) :")
        print(f"  equipment_id   = {equipment}\n  title          = {title}\n  description    = {description}")
        print(f"  approval_token = {token}")
        print("Changez un seul caractère du titre : le serveur refusera le ticket.")


if __name__ == "__main__":
    main()
