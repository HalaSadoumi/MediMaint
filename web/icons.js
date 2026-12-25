// Pictogrammes au trait (viewBox 0 0 48 48, couleur héritée). Contenu statique et fiable.
// Tracés SVG des pictogrammes : un par type d'équipement (mêmes identifiants que le serveur), puis les icônes d'interface.
// Ce texte est écrit dans le code (aucune donnée reçue), d'où l'usage sans risque de innerHTML plus bas.
// SVG (« Scalable Vector Graphics ») : dessin décrit par des formes (rect, circle, path) au lieu de pixels ;
// il reste net à toute taille. « currentColor » : le trait prend la couleur du texte autour (réglée en CSS).
// Ces tracés sont des gabarits de chaîne écrits ici même (entre accents graves), jamais construits à partir de données reçues.
const P = {
  oxygen_concentrator: `<rect x="12" y="6" width="24" height="34" rx="4"/><circle cx="24" cy="17" r="5"/>
    <path d="M24 14v3l2 2"/><path d="M17 28h14M17 32h14"/><circle cx="16" cy="43" r="2"/><circle cx="32" cy="43" r="2"/>
    <path d="M36 12c6 0 6 8 0 8"/>`,
  oxygen_cylinder: `<path d="M18 14c0-3 3-5 6-5s6 2 6 5v26a3 3 0 0 1-3 3h-6a3 3 0 0 1-3-3z"/><path d="M21 9V5h6v4"/>
    <circle cx="35" cy="9" r="4"/><path d="M27 7h4M18 20h12"/><path d="M35 7v2l1 1"/>`,
  flow_splitter: `<rect x="6" y="10" width="36" height="8" rx="2"/>
    <path d="M10 18v14M17 18v14M24 18v14M31 18v14M38 18v14"/><circle cx="10" cy="26" r="1.6"/>
    <circle cx="17" cy="23" r="1.6"/><circle cx="24" cy="28" r="1.6"/><circle cx="31" cy="24" r="1.6"/>
    <circle cx="38" cy="27" r="1.6"/><path d="M2 14h4"/>`,
  bcpap: `<path d="M16 16h16v22a4 4 0 0 1-4 4h-8a4 4 0 0 1-4-4z"/><path d="M14 16h20M24 6v24"/>
    <path d="M16 30c3 2 13 2 16 0"/><circle cx="21" cy="35" r="1.4"/><circle cx="27" cy="37" r="1.8"/>
    <circle cx="24" cy="24" r="1"/><path d="M24 6h12v6"/>`,
  suction_pump: `<rect x="6" y="26" width="24" height="14" rx="3"/><path d="M30 16h10v24H30"/>
    <path d="M33 22h4M35 16v-4h-6v14"/><circle cx="18" cy="33" r="4"/><path d="M18 33l2-2"/><path d="M33 34c1.5 1 2.5 1 4 0"/>`,
  pulse_oximeter: `<path d="M10 16h22a6 6 0 0 1 6 6v4a6 6 0 0 1-6 6H10z"/><path d="M10 20h-4v8h4"/>
    <path d="M15 25h4l2-4 3 8 2-4h5"/><path d="M38 24h6"/>`,
  temperature_monitor: `<rect x="6" y="8" width="22" height="16" rx="3"/><path d="M11 16h3l2-3 2 6 2-3h3"/>
    <path d="M28 16h6a4 4 0 0 1 4 4v14"/><circle cx="38" cy="38" r="4"/><path d="M12 30h10M12 35h6"/>`,
  bilirubinometer: `<rect x="14" y="6" width="20" height="36" rx="5"/><rect x="18" y="11" width="12" height="8" rx="1"/>
    <path d="M21 15h6"/><path d="M24 42v4M20 46h8"/><circle cx="24" cy="28" r="3"/><path d="M8 30l6-2"/>`,
  glucometer: `<rect x="12" y="10" width="20" height="30" rx="5"/><rect x="16" y="14" width="12" height="9" rx="1"/>
    <path d="M22 40v5h0"/><path d="M38 14c0 0-4 5-4 8a4 4 0 0 0 8 0c0-3-4-8-4-8z"/><circle cx="18" cy="31" r="1.5"/>
    <circle cx="26" cy="31" r="1.5"/>`,
  haemoglobinometer: `<rect x="8" y="12" width="24" height="26" rx="4"/><rect x="12" y="16" width="16" height="8" rx="1"/>
    <path d="M32 26h10v8H32"/><path d="M36 26v-6l2 2"/><path d="M14 31h6M14 34h10"/>`,
  phototherapy: `<path d="M8 10h32l-4 8H12z"/><path d="M12 24l-3 5M18 24l-1 5M24 24v5M30 24l1 5M36 24l3 5"/>
    <path d="M10 36h28M14 36v6M34 36v6"/><path d="M18 33c2-2 10-2 12 0"/>`,
  radiant_warmer: `<path d="M8 8h24v6H8z"/><path d="M32 11h6v31"/><path d="M12 18c2 2 2 4 0 6M20 18c2 2 2 4 0 6M28 18c2 2 2 4 0 6"/>
    <path d="M6 32h28v6H6z"/><path d="M10 38v4M30 38v4"/>`,
  // Navigation et interface
  chat: `<path d="M8 10h32v22H20l-8 7v-7H8z"/><path d="M15 19h18M15 25h12"/>`,
  fleet: `<rect x="6" y="8" width="15" height="14" rx="2"/><rect x="27" y="8" width="15" height="14" rx="2"/>
    <rect x="6" y="26" width="15" height="14" rx="2"/><rect x="27" y="26" width="15" height="14" rx="2"/>`,
  library: `<path d="M8 8h7v32H8zM17 8h7v32h-7z"/><path d="M27 10l7-2 7 30-7 2z"/>`,
  journal: `<path d="M12 6h22a4 4 0 0 1 4 4v32H16a4 4 0 0 1-4-4z"/><path d="M12 38a4 4 0 0 1 4-4h22"/><path d="M19 14h12M19 20h8"/>`,
  pulse: `<path d="M4 26h9l4-10 6 18 5-12 3 4h13"/>`,
  mic: `<rect x="18" y="6" width="12" height="22" rx="6"/><path d="M11 22a13 13 0 0 0 26 0M24 35v7M17 42h14"/>`,
  voice: `<circle cx="24" cy="18" r="9"/><path d="M10 42c2-8 7-12 14-12s12 4 14 12"/><path d="M38 12c3 3 3 9 0 12M42 8c5 5 5 15 0 20"/>`,
  stop: `<rect x="13" y="13" width="22" height="22" rx="4"/>`,
  camera: `<path d="M8 16h8l3-5h10l3 5h8v22H8z"/><circle cx="24" cy="26" r="7"/>`,
  telegram: `<circle cx="24" cy="24" r="19"/><path d="M13 23.5l21-8.5-3.5 18-7-5.5-3.5 4v-6l10.5-8.5"/>`,
  send: `<path d="M8 24L40 8 32 40l-8-12z"/><path d="M24 28l16-20"/>`,
  close: `<path d="M12 12l24 24M36 12L12 36"/>`,
  logout: `<path d="M20 8H10v32h10"/><path d="M22 24h18M33 17l7 7-7 7"/>`,
  doc: `<path d="M12 6h17l9 9v27H12z"/><path d="M29 6v9h9M18 24h14M18 30h14M18 36h8"/>`,
  shield: `<path d="M24 5l15 6v11c0 10-7 18-15 21-8-3-15-11-15-21V11z"/><path d="M17 24l5 5 9-10"/>`,
  external: `<path d="M20 10H10v28h28V28"/><path d="M26 8h14v14M40 8L22 26"/>`,
  ticket: `<path d="M6 14h36v6a4 4 0 0 0 0 8v6H6v-6a4 4 0 0 0 0-8z"/><path d="M18 14v20" stroke-dasharray="3 3"/>`,
  warning: `<path d="M24 6l20 36H4z"/><path d="M24 18v12M24 35v1"/>`,
};

// Crée un pictogramme. aria-hidden : il est décoratif, les lecteurs d'écran l'ignorent.
// Un nom inconnu affiche l'icône « document » par défaut.
export function icon(name, cls = "") {
  const span = document.createElement("span");
  span.className = `icon ${cls}`;
  span.setAttribute("aria-hidden", "true");
  span.innerHTML = `<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2.4"
    stroke-linecap="round" stroke-linejoin="round">${P[name] || P.doc}</svg>`;
  return span;
}

// Noms français des types d'équipement, pour l'affichage.
export const TYPE_NAMES = {
  oxygen_concentrator: "Concentrateur d'oxygène", oxygen_cylinder: "Bouteille d'oxygène",
  flow_splitter: "Répartiteur de débit", bcpap: "CPAP à bulles", suction_pump: "Aspirateur de mucosités",
  pulse_oximeter: "Oxymètre de pouls", temperature_monitor: "Moniteur de température",
  bilirubinometer: "Bilirubinomètre", glucometer: "Glucomètre", haemoglobinometer: "Hémoglobinomètre",
  phototherapy: "Photothérapie", radiant_warmer: "Table chauffante",
};
