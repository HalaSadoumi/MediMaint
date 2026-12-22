"""Serveur MCP de maintenance (démonstration). Les droits sont vérifiés à CHAQUE appel.

Usage : uv run python -m medimaint.mcp_server
"""
from __future__ import annotations

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from medimaint.config import get_settings
from medimaint.db import Equipment, Incident, Ticket, audit, session
from medimaint.security import (
    AccessDenied,
    Principal,
    read_access_token,
    ticket_digest,
    verify_approval_token,
)

_s = get_settings()
# stateless_http : aucune session conservée entre deux appels, chaque requête porte son propre jeton.
# json_response : réponses JSON simples plutôt qu'un flux SSE.
# transport_security : n'accepte que les hôtes locaux (et « mcp », le nom du service dans Docker),
# ce qui protège contre les attaques par rebinding DNS depuis une page web.
mcp = FastMCP("MediMaint maintenance", host=_s.mcp_host, port=_s.mcp_port, stateless_http=True, json_response=True,
              transport_security=TransportSecuritySettings(
                  allowed_hosts=["127.0.0.1:*", "localhost:*", "mcp:*"],
                  allowed_origins=["http://127.0.0.1:*", "http://localhost:*"]))


def _principal(ctx: Context) -> Principal:
    # Lit l'identité dans l'en-tête « Authorization: Bearer <jeton> » et vérifie sa signature.
    request = ctx.request_context.request
    header = request.headers.get("authorization", "") if request else ""
    if not header.startswith("Bearer "):
        raise AccessDenied("Authentification requise.")
    return read_access_token(header[7:])


def authorize(p: Principal, equipment_id: str, action: str) -> Equipment:
    # Vérifie que l'équipement existe et appartient au groupe de l'utilisateur ; chaque tentative est auditée.
    with session() as db:
        equipment = db.get(Equipment, equipment_id)
    allowed = equipment is not None and p.can_access([equipment.group])
    audit(p.username, f"mcp:{action}", equipment_id, allowed)
    if not allowed:             # même message si inconnu : ne pas révéler l'inventaire
        raise AccessDenied("Équipement inconnu ou non autorisé.")
    return equipment


def history(p: Principal, equipment_id: str) -> list[dict]:
    # Historique = rapports publics FDA sur le même type d'appareil (pas de vraie GMAO dans la démonstration).
    equipment = authorize(p, equipment_id, "get_equipment_history")
    with session() as db:
        rows = db.scalars(select(Incident).where(Incident.equipment_type == equipment.equipment_type)).all()
    # Tri : d'abord les rapports sur la même marque, puis les plus récents.
    rows.sort(key=lambda r: (r.matched_brand == equipment.brand and equipment.brand is not None, r.date), reverse=True)
    # 6 rapports au plus, récits tronqués à 400 caractères : limite les tokens envoyés au modèle.
    return [{"source": "FDA MAUDE (rapport public)", "report_number": r.report_number, "date": r.date,
             "scope": "même marque" if equipment.brand and r.matched_brand == equipment.brand
             else "même classe d'appareil", "device": f"{r.device_brand} / {r.manufacturer}",
             "problems": r.problems, "narrative": r.narrative[:400]} for r in rows[:6]]


def open_tickets(p: Principal, equipment_id: str) -> list[dict]:
    # Tickets encore ouverts pour cet équipement, du plus récent au plus ancien.
    authorize(p, equipment_id, "get_open_tickets")
    with session() as db:
        rows = db.scalars(select(Ticket).where(Ticket.equipment_id == equipment_id, Ticket.status == "open")
                          .order_by(Ticket.created_at.desc())).all()
    return [{"id": t.id, "title": t.title, "description": t.description, "status": t.status,
             "created_by": t.created_by, "created_at": t.created_at.isoformat()} for t in rows]


def create(p: Principal, equipment_id: str, title: str, description: str, approval_token: str) -> dict:
    # Seul outil qui modifie des données : droits, validation, approbation humaine puis idempotence.
    authorize(p, equipment_id, "create_ticket")
    title, description = title.strip(), description.strip()
    if not title or not description or len(title) > 200 or len(description) > 4000:
        raise ValueError("Titre ou description invalide.")
    # L'empreinte est recalculée ici, côté serveur : on ne fait pas confiance à celle envoyée par le client.
    key = verify_approval_token(approval_token, p, ticket_digest(equipment_id, title, description))
    with session() as db:
        # Même approbation déjà utilisée : on renvoie le ticket existant au lieu d'en créer un second.
        existing = db.scalar(select(Ticket).where(Ticket.idempotency_key == key))
        if existing:
            return {"id": existing.id, "status": "already_created"}
        ticket = Ticket(id=f"TCK-{key[:8].upper()}", equipment_id=equipment_id, title=title, description=description,
                        created_by=p.username, idempotency_key=key)
        db.add(ticket)
        try:
            db.commit()
        except IntegrityError:          # double envoi simultané
            return {"id": ticket.id, "status": "already_created"}
        return {"id": ticket.id, "status": "created"}


def _guard(function, ctx: Context, *args):
    # Transforme un refus (droits, approbation, saisie invalide) en erreur MCP lisible par le client.
    try:
        return function(_principal(ctx), *args)
    except (AccessDenied, ValueError) as exc:
        raise ToolError(str(exc)) from exc


# Les trois outils exposés par le protocole MCP. Leur docstring sert de description de l'outil.
@mcp.tool()
def get_equipment_history(equipment_id: str, ctx: Context) -> list[dict]:
    """Incidents publics FDA concernant des appareils comparables à l'équipement demandé."""
    return _guard(history, ctx, equipment_id)


@mcp.tool()
def get_open_tickets(equipment_id: str, ctx: Context) -> list[dict]:
    """Tickets de maintenance ouverts pour l'équipement demandé."""
    return _guard(open_tickets, ctx, equipment_id)


@mcp.tool()
def create_ticket(equipment_id: str, title: str, description: str, approval_token: str, ctx: Context) -> dict:
    """Crée un ticket ; exige un jeton d'approbation humaine lié à l'utilisateur et au contenu exact."""
    return _guard(create, ctx, equipment_id, title, description, approval_token)


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
