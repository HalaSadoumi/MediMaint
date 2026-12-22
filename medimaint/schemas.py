"""Schémas Pydantic des sorties structurées."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class Strict(BaseModel):
    # Tout champ inattendu est refusé : le modèle ne peut pas glisser d'information hors du schéma.
    model_config = ConfigDict(extra="forbid")


class Citation(Strict):
    # Référence vérifiable vers un extrait précis : document, page et élément (section, tableau ou figure).
    document_id: str
    page: int
    element_id: str


class ModelAnswer(Strict):
    """Réponse brute demandée au modèle."""
    # Le modèle ne peut pas choisir « refused » : seul le contrôle d'accès, côté code, refuse une demande.
    status: Literal["answered", "needs_clarification", "abstained"]
    answer: str
    citations: list[Citation]
    visual_observations: list[str]      # ce que montre la photo, séparé des faits documentaires
    hypotheses: list[str]               # causes possibles, présentées comme telles
    uncertainties: list[str]            # points à vérifier par le technicien
    clarification_question: str | None


# Les 12 types d'équipement du corpus, plus « unknown » quand la photo ne permet pas de conclure.
EquipmentTypeId = Literal[
    "oxygen_concentrator", "oxygen_cylinder", "flow_splitter", "bcpap", "suction_pump", "pulse_oximeter",
    "temperature_monitor", "bilirubinometer", "glucometer", "haemoglobinometer", "phototherapy",
    "radiant_warmer", "unknown"]


class VisualAnalysis(Strict):
    """Lecture d'une photographie ; uniquement ce qui est visible."""
    legible: bool                       # faux si la photo est floue, sombre ou hors sujet
    equipment_type: EquipmentTypeId
    brand_text: str | None              # marque lue sur l'appareil, jamais devinée
    displayed_text: str | None          # texte affiché à l'écran ou sur les étiquettes
    indicators: list[str]               # voyants, alarmes, positions des molettes
    observations: list[str]
    unreadable_details: list[str]       # ce que la photo ne permet pas de lire


class ClaimCheck(Strict):
    # Verdict du vérificateur sur la phrase numéro `number` de la réponse.
    number: int
    supported: bool


# Résultat du vérificateur : un verdict par phrase, et un indicateur de contradiction entre sources.
class EvidenceCheck(Strict):
    claims: list[ClaimCheck]
    contradiction_between_sources: bool


class TicketDraft(Strict):
    # Brouillon de ticket rédigé par le modèle, soumis ensuite à l'approbation humaine.
    title: str
    description: str


class ProposedAction(Strict):
    # Action proposée à l'utilisateur. L'empreinte SHA-256 lie l'approbation au contenu exact :
    # si le texte change, l'ancienne approbation ne vaut plus.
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
