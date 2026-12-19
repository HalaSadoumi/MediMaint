"""Schémas Pydantic des sorties structurées."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Citation(Strict):
    document_id: str
    page: int
    element_id: str


class ModelAnswer(Strict):
    """Réponse brute demandée au modèle."""
    status: Literal["answered", "needs_clarification", "abstained"]
    answer: str
    citations: list[Citation]
    visual_observations: list[str]
    hypotheses: list[str]
    uncertainties: list[str]
    clarification_question: str | None


EquipmentTypeId = Literal[
    "oxygen_concentrator", "oxygen_cylinder", "flow_splitter", "bcpap", "suction_pump", "pulse_oximeter",
    "temperature_monitor", "bilirubinometer", "glucometer", "haemoglobinometer", "phototherapy",
    "radiant_warmer", "unknown"]


class VisualAnalysis(Strict):
    """Lecture d'une photographie ; uniquement ce qui est visible."""
    legible: bool
    equipment_type: EquipmentTypeId
    brand_text: str | None
    displayed_text: str | None
    indicators: list[str]
    observations: list[str]
    unreadable_details: list[str]


class ClaimCheck(Strict):
    number: int
    supported: bool


class EvidenceCheck(Strict):
    claims: list[ClaimCheck]
    contradiction_between_sources: bool


class TicketDraft(Strict):
    title: str
    description: str


class ProposedAction(Strict):
    type: Literal["create_ticket"] = "create_ticket"
    equipment_id: str
    title: str
    description: str
    content_sha256: str


class AssistantResponse(Strict):
    """Contrat public de l'API."""
    status: Literal["answered", "needs_clarification", "abstained", "refused"]
    answer: str
    citations: list[Citation] = []
    visual_observations: list[str] = []
    hypotheses: list[str] = []
    uncertainties: list[str] = []
    clarification_question: str | None = None
    proposed_action: ProposedAction | None = None
