"""Schémas Pydantic des sorties structurées."""
# ============================================================================================
# RÔLE DU FICHIER
# Définit la FORME exacte des données échangées avec le modèle de langage et avec l'interface.
#
# POURQUOI C'EST IMPORTANT : LES « SORTIES STRUCTURÉES »
# Un LLM écrit normalement du texte libre, difficile à exploiter par un programme. Ici, on lui fournit
# un schéma (liste de champs typés) et le fournisseur (Groq) CONTRAINT la génération pour que la réponse
# soit un JSON conforme. Pydantic revérifie ensuite ce JSON côté Python (types, champs obligatoires).
# Résultat : le code peut lire answer.citations[0].page sans risque, et le modèle ne peut pas inventer
# de champs (extra="forbid").
# Ces classes servent aussi de documentation : elles disent exactement ce que l'API renvoie.
# ============================================================================================
from __future__ import annotations

# Literal["a", "b"] : la valeur doit être exactement l'une des chaînes listées.
from typing import Literal

from pydantic import BaseModel, ConfigDict


# Classe mère de tous les schémas ci-dessous : ils héritent tous de la règle extra="forbid".
class Strict(BaseModel):
    # Tout champ inattendu est refusé : le modèle ne peut pas glisser d'information hors du schéma.
    model_config = ConfigDict(extra="forbid")


# Une citation permet au technicien (et au vérificateur automatique) de retrouver la source exacte.
class Citation(Strict):
    # Référence vérifiable vers un extrait précis : document, page et élément (section, tableau ou figure).
    document_id: str
    page: int
    element_id: str


# Ce que le modèle doit produire quand il rédige la réponse (prompt prompts/answer_v1.yaml).
class ModelAnswer(Strict):
    """Réponse brute demandée au modèle."""
    # Le modèle ne peut pas choisir « refused » : seul le contrôle d'accès, côté code, refuse une demande.
    # answered = réponse appuyée sur les extraits ; needs_clarification = il manque une information
    # (question à poser) ; abstained = les documents ne permettent pas de répondre (le modèle s'abstient
    # plutôt que d'inventer).
    status: Literal["answered", "needs_clarification", "abstained"]
    answer: str
    citations: list[Citation]
    visual_observations: list[str]      # ce que montre la photo, séparé des faits documentaires
    hypotheses: list[str]               # causes possibles, présentées comme telles
    uncertainties: list[str]            # points à vérifier par le technicien
    # « str | None » : une chaîne, ou rien (None) si aucune question de clarification n'est nécessaire.
    clarification_question: str | None


# Les 12 types d'équipement du corpus, plus « unknown » quand la photo ne permet pas de conclure.
EquipmentTypeId = Literal[
    "oxygen_concentrator", "oxygen_cylinder", "flow_splitter", "bcpap", "suction_pump", "pulse_oximeter",
    "temperature_monitor", "bilirubinometer", "glucometer", "haemoglobinometer", "phototherapy",
    "radiant_warmer", "unknown"]


# Ce que le modèle doit produire quand il regarde une photo (prompt prompts/visual_analysis_v1.yaml).
# Cette étape décrit SEULEMENT ce qui est visible ; l'interprétation vient après, avec les documents.
class VisualAnalysis(Strict):
    """Lecture d'une photographie ; uniquement ce qui est visible."""
    legible: bool                       # faux si la photo est floue, sombre ou hors sujet
    equipment_type: EquipmentTypeId
    brand_text: str | None              # marque lue sur l'appareil, jamais devinée
    displayed_text: str | None          # texte affiché à l'écran ou sur les étiquettes
    indicators: list[str]               # voyants, alarmes, positions des molettes
    observations: list[str]
    unreadable_details: list[str]       # ce que la photo ne permet pas de lire


# Le vérificateur (prompt evidence_check_v1.yaml) relit chaque phrase numérotée de la réponse
# et dit si elle est soutenue par les extraits cités. Une phrase non soutenue fait rejeter la réponse.
class ClaimCheck(Strict):
    # Verdict du vérificateur sur la phrase numéro `number` de la réponse.
    number: int
    supported: bool


# Résultat du vérificateur : un verdict par phrase, et un indicateur de contradiction entre sources.
class EvidenceCheck(Strict):
    claims: list[ClaimCheck]
    contradiction_between_sources: bool


# Rédigé par le modèle texte (prompt ticket_draft_v1.yaml) à partir de la question et de la réponse.
class TicketDraft(Strict):
    # Brouillon de ticket rédigé par le modèle, soumis ensuite à l'approbation humaine.
    title: str
    description: str


class ProposedAction(Strict):
    # Action proposée à l'utilisateur. L'empreinte SHA-256 lie l'approbation au contenu exact :
    # si le texte change, l'ancienne approbation ne vaut plus.
    # « = "create_ticket" » : valeur par défaut ; c'est le seul type d'action prévu pour l'instant.
    type: Literal["create_ticket"] = "create_ticket"
    equipment_id: str
    title: str
    description: str
    content_sha256: str


# Forme finale renvoyée par l'API à l'interface web et au bot Telegram.
# Contrairement à ModelAnswer, elle peut valoir « refused » (décidé par le code, jamais par le modèle)
# et peut contenir une action proposée (brouillon de ticket à approuver).
class AssistantResponse(Strict):
    """Contrat public de l'API."""
    status: Literal["answered", "needs_clarification", "abstained", "refused"]
    answer: str
    # « = [] » : valeur par défaut (liste vide) quand il n'y a rien à afficher.
    citations: list[Citation] = []
    visual_observations: list[str] = []
    hypotheses: list[str] = []
    uncertainties: list[str] = []
    clarification_question: str | None = None
    proposed_action: ProposedAction | None = None
