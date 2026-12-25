"""Référentiel des équipements RÉELS couverts par le corpus documentaire.

Les documents, photos et rapports d'incident sont réels (voir sources.json). Seuls les
identifiants d'inventaire (ASSETS) sont fictifs, comme l'autorise le cahier des charges.
"""
# ============================================================================================
# RÔLE DU FICHIER
# Le « catalogue » des 12 types d'équipements médicaux couverts par les documents, utilisé partout :
#   - pour reconnaître un appareil dans une question (aliases, voir medimaint/rag/query.py) ;
#   - pour savoir à quel service (groupe d'accès) il appartient ;
#   - pour interroger la FDA (codes produit) ;
#   - pour fabriquer l'inventaire fictif (ASSETS : CONC-AIRSEP, OXYM-GEN...).
# ============================================================================================
from __future__ import annotations

from dataclasses import dataclass

# Groupes d'accès : chaque document et chaque équipement appartient à un ou plusieurs de ces groupes.
# « responsables » voit tout, y compris les corrigés réservés aux formateurs.
RESPIRATOIRE, NEONATALOGIE, RESPONSABLES = "respiratoire", "neonatalogie", "responsables"
FAMILIES = {RESPIRATOIRE: "Oxygénothérapie et assistance respiratoire",
            NEONATALOGIE: "Néonatalogie et surveillance"}


# Description d'un type d'équipement : nom affiché, groupe d'accès, codes FDA, synonymes et marques documentées.
# frozen=True : un type d'équipement ne peut pas être modifié une fois créé.
@dataclass(frozen=True)
class EquipmentType:
    id: str
    name: str
    group: str
    fda_codes: tuple[str, ...]      # codes produit FDA de la même classe de dispositif
    # ex. r"concentrateurs?" reconnaît « concentrateur » et « concentrateurs » ; « d.oxygene » : le « . » remplace
    # n'importe quel caractère (apostrophe droite ou typographique).
    aliases: tuple[str, ...]        # expressions régulières (texte sans accent, minuscules)
    brands: tuple[str, ...] = ()

    # Nom de la famille d'équipements (service) correspondant au groupe.
    @property
    def family(self) -> str:
        return FAMILIES[self.group]


# Les 12 types d'équipement couverts par les modules NEST360 et la spécification OMS.
# Dictionnaire « identifiant -> EquipmentType », construit par une compréhension de dictionnaire.
TYPES: dict[str, EquipmentType] = {t.id: t for t in [
    EquipmentType("oxygen_concentrator", "Concentrateur d'oxygène", RESPIRATOIRE, ("CAW",),
                  (r"concentrateurs?", r"oxygen concentrators?", r"extracteurs? d.oxygene"),
                  ("AirSep", "Canta", "Longfian")),
    EquipmentType("oxygen_cylinder", "Bouteille d'oxygène", RESPIRATOIRE, ("CAX", "BYX"),
                  (r"bouteilles?( d.oxygene| de gaz)?", r"cylindres?", r"oxygen cylinders?")),
    EquipmentType("flow_splitter", "Répartiteur de débit d'oxygène", RESPIRATOIRE, ("CAX",),
                  (r"repartiteurs?", r"(flow|oxygen) splitters?", r"diviseurs? de debit")),
    EquipmentType("bcpap", "CPAP à bulles", RESPIRATOIRE, ("BZD",),
                  (r"b?cpap", r"ppc a bulles", r"bubble cpap"), ("Diamedica", "Pumani")),
    EquipmentType("suction_pump", "Aspirateur de mucosités", RESPIRATOIRE, ("BTA",),
                  (r"aspirateurs?", r"pompes? d.aspiration", r"pompes? a vide", r"suction (pump|machine)s?"),
                  ("Acare", "Aspeed", "Aspiret", "Fazzini")),
    EquipmentType("pulse_oximeter", "Oxymètre de pouls", NEONATALOGIE, ("DQA",),
                  (r"oxymetres?", r"saturometres?", r"pulse oximeters?")),
    EquipmentType("temperature_monitor", "Moniteur de température continu", NEONATALOGIE, ("FLL",),
                  (r"moniteurs? (continus? )?de temperature", r"thermometres?", r"\bctm\b",
                   r"temperature monitors?"), ("Celsi",)),
    EquipmentType("bilirubinometer", "Bilirubinomètre", NEONATALOGIE, ("MQM",),
                  (r"bilirubinometres?", r"bilirubinometers?")),
    EquipmentType("glucometer", "Glucomètre", NEONATALOGIE, ("NBW",),
                  (r"glucometres?", r"lecteurs? de glycemie", r"gluco(se )?meters?"),
                  ("Accu-Chek Active", "Accu-Chek Instant")),
    EquipmentType("haemoglobinometer", "Hémoglobinomètre", NEONATALOGIE, ("GKR",),
                  (r"hemoglobinometres?", r"ha?emoglobinometers?"), ("DiaSpect", "HemoCue")),
    EquipmentType("phototherapy", "Lampe de photothérapie", NEONATALOGIE, ("LBI",),
                  (r"phototherap(ie|y)", r"lampes? bleues?"), ("Colibri", "Fanem", "NBDavid", "Phoenix")),
    EquipmentType("radiant_warmer", "Table chauffante radiante", NEONATALOGIE, ("FMT",),
                  (r"tables? (chauffantes?|radiantes?)", r"rechauffeurs?", r"(radiant|infant) warmers?",
                   r"chauffage radiant"), ("Fanem", "NBDavid", "Phoenix", "Wallaby")),
]}

# Inventaire de démonstration : un identifiant par couple type/marque documenté.
_PREFIX = {"oxygen_concentrator": "CONC", "oxygen_cylinder": "BOUT", "flow_splitter": "REPA", "bcpap": "CPAP",
           "suction_pump": "ASPI", "pulse_oximeter": "OXYM", "temperature_monitor": "TEMP",
           "bilirubinometer": "BILI", "glucometer": "GLUC", "haemoglobinometer": "HEMO",
           "phototherapy": "PHOT", "radiant_warmer": "TABL"}
# Un équipement fictif par marque documentée (ou « GEN » s'il n'y a pas de marque), ex. CONC-AIRSEP, GLUC-AC-ACTIVE.
# Compréhension de liste à deux boucles : pour chaque type, pour chaque marque (ou None s'il n'y en a pas).
ASSETS: list[dict] = [
    {"id": f"{_PREFIX[t.id]}-{(brand or 'GEN').upper().replace('ACCU-CHEK ', 'AC-').replace(' ', '')}",
     "type": t.id, "brand": brand}
    for t in TYPES.values() for brand in (t.brands or (None,))
]
