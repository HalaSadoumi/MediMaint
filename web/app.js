// MediMaint AI : interface web. Aucun texte reçu n'est inséré comme HTML (textContent uniquement).
// ============================================================================================
// RÔLE DU FICHIER : TOUTE L'INTERFACE WEB (une « application d'une seule page », SPA)
// Le navigateur charge index.html une seule fois ; ce script dessine ensuite chaque écran en JavaScript
// et change de page sans recharger (navigation par l'adresse : #/assistant, #/parc, #/conversation...).
// Pas de framework (React, Vue...) : du JavaScript standard, pour rester léger et facile à auditer.
//
// PLAN DU FICHIER
//   1. outils DOM (h, put, richText, toast)        5. réponses (carte réponse, citations, bon de travail)
//   2. appels à l'API (api, streamAsk)             6. tiroir des sources (extrait, figure, page du PDF)
//   3. connexion et squelette (menu, routage)      7. page Conversation avec Maïa (voix, historique)
//   4. page Assistant (question, photo, dictée)    8. pages Parc, Bibliothèque, Journal, Supervision
//
// NOTIONS DE JAVASCRIPT UTILISÉES
//   - « const » / « let » : variable non réassignable / réassignable.
//   - Fonctions fléchées : (x) => x * 2  équivaut à  function (x) { return x * 2; }
//   - async / await : attendre une opération longue (appel réseau) sans bloquer la page.
//   - Le DOM (Document Object Model) : la page vue comme un arbre d'éléments que le script crée et modifie.
//   - « ?. » (chaînage optionnel) : obj?.f() n'appelle f que si obj existe. « ||= » : affecte si la valeur est vide.
//   - `texte ${variable}` : gabarit de chaîne (le contenu de ${...} est inséré).
//
// SÉCURITÉ CÔTÉ NAVIGATEUR
// Tout texte venant du serveur (réponse du modèle, document) est inséré avec textContent, jamais innerHTML :
// même si un document contenait du code HTML/JavaScript malveillant, il serait affiché comme du texte (anti-XSS).
// ============================================================================================
// import : récupère des fonctions d'autres fichiers du dossier web/ (modules JavaScript standard).
import { icon, TYPE_NAMES } from "./icons.js";
import { Avatar, canRecord, canSpeak, Recorder, speak, spokenText, stopSpeaking } from "./voice.js";

// L'élément <div id="root"> d'index.html : tout l'affichage est construit à l'intérieur.
const root = document.getElementById("root");
// État global de l'application. Le jeton est gardé dans sessionStorage : il disparaît à la fermeture de l'onglet.
const state = { token: sessionStorage.getItem("mm-token"), user: null, equipment: [], documents: {}, chat: [] };
const FAMILIES = ["Oxygénothérapie et assistance respiratoire", "Néonatalogie et surveillance"];
// Étapes du graphe LangGraph affichées pendant le traitement (noms des nœuds côté serveur, libellés affichés).
const STEPS = [
  ["check_access", "Accès"], ["analyze", "Analyse"], ["retrieve", "Recherche"], ["consult_history", "Historique MCP"],
  ["generate", "Rédaction"], ["verify", "Vérification"], ["respond", "Réponse"], ["prepare_ticket", "Bon de travail"],
];
// Tampon affiché sur chaque réponse selon son statut.
const STATUS = {
  answered: { stamp: "Sourcé", tone: "ok", label: "Réponse établie par les sources" },
  needs_clarification: { stamp: "À préciser", tone: "warn", label: "Une précision est nécessaire" },
  abstained: { stamp: "Abstention", tone: "mute", label: "Pas de réponse fiable" },
  refused: { stamp: "Refusé", tone: "bad", label: "Hors de votre périmètre" },
};
// Questions d'exemple proposées sur l'écran d'accueil (avec l'équipement à présélectionner, s'il y en a un).
const EXAMPLES = [
  ["Le concentrateur émet un fort claquement, que vérifier ?", null],
  ["Aucun débit en sortie. Consulte l'historique et prépare un ticket.", "CONC-AIRSEP"],
  ["Où se trouve le bouton de réarmement ? Montre le schéma.", "CONC-AIRSEP"],
  ["L'oxymètre s'allume mais aucune courbe ne s'affiche.", null],
];

// ------------------------------------------------------------------------ outils DOM
// Crée un élément HTML. Le texte passe toujours par textContent ou createTextNode, jamais par innerHTML :
// un contenu reçu (réponse du modèle, document) ne peut donc pas exécuter de script.
// Exemple : h("button", { class: "btn", onclick: f }, "Envoyer") crée <button class="btn">Envoyer</button> qui appelle f au clic.
function h(tag, props = {}, ...children) {
  // Parcourt les propriétés : « class » et « text » sont traitées à part, « onXxx » devient un écouteur d'événement,
  // le reste devient un attribut HTML. Les valeurs nulles ou fausses sont ignorées (attribut absent).
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  // Les enfants peuvent être des éléments ou du texte ; le texte passe par createTextNode (jamais interprété comme HTML).
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

// Remplace tout le contenu d'un élément par de nouveaux enfants.
function put(node, ...children) {
  // replaceChildren natif sans tableaux imbriqués ni valeurs nulles.
  node.replaceChildren(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

function richText(text) {
  // Mise en forme minimale et sûre : paragraphes, listes, **gras**.
  const box = h("div", { class: "rich" });
  let list = null;
  // Découpe une ligne autour des passages **en gras** et les transforme en <strong>.
  const inline = (line) => line.split(/(\*\*[^*]+\*\*)/).map((part) =>
    part.startsWith("**") && part.endsWith("**") ? h("strong", { text: part.slice(2, -2) }) : part);
  for (const raw of String(text || "").split("\n")) {
    const line = raw.trim();
    // Ligne « 1. ... » -> liste numérotée ; « - ... » -> liste à puces ; sinon paragraphe.
    const numbered = line.match(/^(\d+)[.)]\s+(.*)/);
    const bullet = line.match(/^[-•]\s+(.*)/);
    if (numbered || bullet) {
      const kind = numbered ? "ol" : "ul";
      if (!list || list.tagName.toLowerCase() !== kind) { list = h(kind); box.append(list); }
      list.append(h("li", {}, inline(numbered ? numbered[2] : bullet[1])));
    } else if (line) {
      list = null;
      box.append(h("p", {}, inline(line)));
    } else list = null;
  }
  return box;
}

// Petit message temporaire en bas de l'écran (succès ou erreur).
function toast(message, tone = "bad") {
  const node = h("div", { class: `toast ${tone}`, role: "status" }, icon(tone === "ok" ? "shield" : "warning"), message);
  document.body.append(node);
  // Le message disparaît en fondu après 4,2 s, puis il est retiré de la page.
  setTimeout(() => node.classList.add("gone"), 4200);
  setTimeout(() => node.remove(), 4800);
}

// Accélère l'animation ECG de l'en-tête pendant un traitement.
function pulse(busy) { document.body.classList.toggle("busy", busy); }

// ------------------------------------------------------------------------------ API
// Appel à l'API avec le jeton de session ; transforme les erreurs HTTP en messages lisibles.
// fetch : fonction du navigateur qui envoie une requête HTTP et renvoie une « promesse » de réponse.
async function api(path, { method = "GET", body, form, raw } = {}) {
  // Le jeton de session accompagne chaque appel ; JSON pour les corps d'objets, FormData pour les fichiers.
  const headers = state.token ? { Authorization: `Bearer ${state.token}` } : {};
  if (body) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(path, { method, headers, body: form || (body && JSON.stringify(body)) });
  } catch {
    throw new Error("L'API est injoignable. Vérifiez que MediMaint est démarré.");
  }
  // Jeton expiré ou révoqué : retour à l'écran de connexion.
  if (response.status === 401 && state.token) { logout(); throw new Error("Session expirée : reconnectez-vous."); }
  if (!response.ok) {
    let detail = `Erreur ${response.status}`;
    // Message d'erreur du serveur (champ « detail » de FastAPI) affiché tel quel à l'utilisateur.
    try { const data = await response.json(); if (typeof data.detail === "string") detail = data.detail; } catch { }
    throw new Error(detail);
  }
  return raw ? response : response.json();
}

// Les images protégées exigent le jeton : on les télécharge, puis on les affiche via une URL locale (blob:).
async function imageURL(path) {
  const response = await api(path, { raw: true });
  return URL.createObjectURL(await response.blob());
}

// Lit le flux Server-Sent Events de /ask/stream et produit un objet par événement « data: {...} ».
// « async function* » : générateur asynchrone ; « for await (const e of streamAsk(form)) » reçoit les événements un par un.
async function* streamAsk(form) {
  const response = await api("/ask/stream", { method: "POST", form, raw: true });
  // Lecture du flux morceau par morceau ; buffer garde la fin d'un événement coupé entre deux morceaux.
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    // Un événement se termine par une ligne vide ; un morceau reçu peut contenir une partie d'événement seulement.
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const chunk = buffer.slice(0, cut).trim();
      buffer = buffer.slice(cut + 2);
      if (chunk.startsWith("data:")) yield JSON.parse(chunk.slice(5));
    }
  }
}

// --------------------------------------------------------------------- connexion
// Déconnexion : efface le jeton et la conversation affichée.
function logout() {
  sessionStorage.removeItem("mm-token");
  state.cleanup?.();                    // coupe micro et voix si la page Conversation était ouverte
  Object.assign(state, { token: null, user: null, chat: [], voice: null, cleanup: null });
  renderLogin();
}

// Dessin décoratif (plan technique) de l'écran de connexion : SVG fixe écrit dans le code, sans contenu externe.
function blueprintDrawing() {
  const wrap = h("div", { class: "blueprint-art", "aria-hidden": "true" });
  wrap.innerHTML = `<svg viewBox="0 0 420 420" fill="none" stroke="currentColor" stroke-width="2"
      stroke-linecap="round" stroke-linejoin="round">
    <g class="draw d1"><rect x="120" y="60" width="180" height="270" rx="26"/><path d="M150 330v24M270 330v24"/>
      <circle cx="150" cy="364" r="10"/><circle cx="270" cy="364" r="10"/></g>
    <g class="draw d2"><circle cx="210" cy="140" r="42"/><path d="M210 112v28l18 14"/>
      <path d="M180 220h60M180 244h60M180 268h60"/></g>
    <g class="draw d3"><path d="M300 120c60 0 70 70 10 76" /><path d="M310 196c-6 30 40 40 60 20"/>
      <path d="M40 300h70M40 300v-40M40 260h12"/><text x="40" y="250" class="bp-label">B1 · compresseur</text></g>
    <g class="draw d4"><path d="M330 330h60M390 330v-50"/><text x="300" y="352" class="bp-label">sortie O₂ · 0,5–5 L/min</text>
      <path d="M60 80h50M85 80v40"/><text x="40" y="70" class="bp-label">tamis moléculaire</text></g>
    <path class="ecg-line" d="M0 400h120l14-30 18 50 16-36 10 16h242"/>
  </svg>`;
  return wrap;
}

// Écran de connexion, avec les comptes de démonstration en un clic.
function renderLogin() {
  pulse(false);
  // Comptes de démonstration proposés en un clic (le mot de passe reste à saisir).
  const accounts = [["amina", "Technicienne · respiratoire"], ["karim", "Technicien · néonatalogie"],
    ["leila", "Responsable · tout le parc"]];
  const user = h("input", { id: "user", autocomplete: "username", required: true, maxlength: 64 });
  const pass = h("input", { id: "pass", type: "password", autocomplete: "current-password", required: true });
  const error = h("p", { class: "form-error", role: "alert" });
  // Connexion : le jeton reçu est gardé dans sessionStorage, puis l'application se charge.
  const submit = async (event) => {
    event.preventDefault();
    error.textContent = "";
    try {
      const auth = await api("/auth/login", { method: "POST", body: { username: user.value.trim(), password: pass.value } });
      state.token = auth.access_token;
      sessionStorage.setItem("mm-token", auth.access_token);
      await boot();
    } catch (e) { error.textContent = e.message; }
  };
  put(root, h("main", { class: "login" },
    h("section", { class: "login-art" },
      h("div", { class: "brand big" }, icon("pulse"), h("span", {}, "MediMaint", h("b", { text: "AI" }))),
      blueprintDrawing(),
      h("p", { class: "manifesto" }, "La documentation de maintenance qui ",
        h("em", { text: "répond" }), ", ", h("em", { text: "cite" }), " et ", h("em", { text: "demande votre accord" }), "."),
      h("p", { class: "fine" }, "46 documents techniques réels · NEST360, OMS · incidents publics FDA")),
    h("section", { class: "login-panel" },
      h("form", { class: "card paper login-form", onsubmit: submit },
        h("p", { class: "eyebrow", text: "Atelier biomédical" }),
        h("h1", { text: "Ouvrir une session" }),
        h("label", { for: "user", text: "Identifiant" }), user,
        h("label", { for: "pass", text: "Mot de passe" }), pass,
        error,
        h("button", { class: "btn primary wide", type: "submit" }, "Entrer dans l'atelier"),
        h("div", { class: "accounts" }, h("p", { class: "eyebrow", text: "Comptes de démonstration (fictifs)" }),
          accounts.map(([name, role]) => h("button", {
            type: "button", class: "account", onclick: () => { user.value = name; pass.focus(); },
          }, h("span", { class: "avatar", text: name[0].toUpperCase() }), h("span", {}, h("b", { text: name }), h("small", { text: role })))),
          h("p", { class: "fine", text: "Mot de passe : valeur DEMO_PASSWORD du fichier .env" }))))));
  user.focus();
}

// ------------------------------------------------------------------- squelette
// Après la connexion : charge le profil, le parc et la liste des documents autorisés, puis affiche la page demandée.
async function boot() {
  try {
    // Profil, puis parc et documents en parallèle (Promise.all) : seuls les éléments autorisés sont renvoyés.
    state.user = await api("/me");
    const [equipment, documents] = await Promise.all([api("/equipment"), api("/documents")]);
    state.equipment = equipment;
    state.documents = Object.fromEntries(documents.map((d) => [d.document_id, d]));
    state.documentList = documents;
    // Lien vers le bot Telegram, s'il est configuré côté serveur ; une erreur ici ne bloque pas l'application.
    state.telegram = (await api("/integrations").catch(() => ({}))).telegram || null;
  } catch (e) {
    if (state.token) toast(e.message);
    return renderLogin();
  }
  // Page par défaut : l'Assistant.
  // location.hash : la partie de l'adresse après « # » ; la changer ne recharge pas la page.
  if (!location.hash) location.hash = "#/assistant";
  route();
}

// Pages de l'application : clé de l'adresse (#/clé), titre, icône et fonction d'affichage.
const PAGES = {
  assistant: ["Assistant", "chat", pageAssistant], conversation: ["Conversation", "voice", pageConversation],
  parc: ["Parc", "fleet", pagePark],
  bibliotheque: ["Bibliothèque", "library", pageLibrary], journal: ["Journal", "journal", pageJournal],
  supervision: ["Supervision", "shield", pageSupervision],
};

// Squelette commun : barre latérale de navigation, en-tête avec tracé ECG, puis le contenu de la page.
function shell(active, content) {
  // Le lien Supervision n'apparaît que pour les responsables (le serveur le refuse de toute façon aux autres).
  const pages = Object.entries(PAGES).filter(([key]) => key !== "supervision" || state.user.role === "responsable");
  return h("div", { class: "shell" },
    h("nav", { class: "rail", "aria-label": "Navigation" },
      h("a", { class: "brand", href: "#/assistant" }, icon("pulse"), h("span", {}, "MediMaint", h("b", { text: "AI" }))),
      h("div", { class: "rail-links" }, pages.map(([key, [label, ico]]) =>
        h("a", { href: `#/${key}`, class: key === active ? "active" : "", "aria-current": key === active ? "page" : null },
          icon(ico), h("span", { text: label })))),
      // Raccourci vers le bot Telegram (nouvel onglet ou application Telegram), affiché seulement s'il est configuré.
      state.telegram ? h("a", { class: "rail-telegram", href: state.telegram, target: "_blank", rel: "noopener noreferrer",
        title: "Continuer la conversation sur Telegram" }, icon("telegram"), h("span", { text: "Telegram" })) : null,
      h("div", { class: "rail-user" },
        h("span", { class: "avatar", text: state.user.username[0].toUpperCase() }),
        h("div", {}, h("b", { text: state.user.full_name }), h("small", { text: state.user.groups.join(" · ") })),
        h("button", { class: "icon-btn", title: "Se déconnecter", "aria-label": "Se déconnecter", onclick: logout }, icon("logout")))),
    h("main", { class: "stage" },
      h("header", { class: "topbar" }, h("h1", { text: PAGES[active][0] }), ecg()),
      content));
}

// Tracé ECG animé de l'en-tête (décoratif).
function ecg() {
  const box = h("div", { class: "ecg", title: "Pouls de MediMaint : il s'accélère pendant le traitement" });
  box.innerHTML = `<svg viewBox="0 0 240 40" preserveAspectRatio="none"><path d="M0 22h40l6-12 8 24 6-16 4 6h36l6-12 8 24
    6-16 4 6h36l6-12 8 24 6-16 4 6h42"/></svg>`;
  return box;
}

// Navigation par l'adresse (#/assistant, #/parc...) ; la Supervision est réservée aux responsables.
function route() {
  if (!state.user) return;
  // Lit la page demandée dans l'adresse (#/parc -> « parc ») ; une page inconnue ou interdite renvoie à l'Assistant.
  const key = (location.hash.match(/^#\/(\w+)/) || [])[1];
  const page = PAGES[key] && (key !== "supervision" || state.user.role === "responsable") ? key : "assistant";
  const content = h("div", { class: `page page-${page}` });
  // Quitte proprement la page précédente (ex. coupe le micro et la voix de la page Conversation).
  state.cleanup?.();
  state.cleanup = null;
  put(root, shell(page, content));
  PAGES[page][2](content);
}
// Chaque changement d'adresse (clic sur un lien du menu, bouton Précédent) redessine la page voulue.
window.addEventListener("hashchange", route);

// --------------------------------------------------------------- choix d'équipement
// Équipement du parc correspondant à un identifiant.
function typeOf(id) { return state.equipment.find((e) => e.id === id); }

// Fenêtre de choix de l'équipement, regroupé par famille.
function equipmentPicker(current, onPick) {
  // <dialog> natif : showModal() l'affiche au premier plan, Échap le ferme.
  const dialog = h("dialog", { class: "picker" });
  const close = () => { dialog.close(); dialog.remove(); };
  const card = (e) => h("button", { class: `asset ${e.id === current ? "chosen" : ""}`, onclick: () => { onPick(e.id); close(); } },
    icon(e.type, "big"), h("b", { text: e.brand || TYPE_NAMES[e.type] }), h("small", { text: e.brand ? TYPE_NAMES[e.type] : "modèle générique" }),
    h("code", { text: e.id }));
  put(dialog, h("div", { class: "picker-head" }, h("h2", { text: "Quel équipement ?" }),
    h("button", { class: "icon-btn", "aria-label": "Fermer", onclick: close }, icon("close"))),
  h("button", { class: "asset none", onclick: () => { onPick(null); close(); } }, icon("camera", "big"),
    h("b", { text: "Non précisé" }), h("small", { text: "ou visible sur la photo" })),
  FAMILIES.map((family) => {
    const items = state.equipment.filter((e) => e.family === family);
    return items.length ? h("section", {}, h("p", { class: "eyebrow", text: family }), h("div", { class: "asset-grid" }, items.map(card))) : null;
  }));
  document.body.append(dialog);
  dialog.addEventListener("close", () => dialog.remove());
  dialog.showModal();
}

// ------------------------------------------------------------------------ assistant
// Page Assistant : fil de questions-réponses et zone de saisie (texte, photo, équipement).
// « page » est l'élément vide préparé par route() ; la fonction le remplit.
function pageAssistant(page) {
  // Équipement choisi et photo jointe pour la prochaine question.
  let equipmentId = null, photo = null;
  const thread = h("div", { class: "thread" });
  const chip = h("button", { class: "chip equip", type: "button" });
  const paintChip = () => {
    const e = typeOf(equipmentId);
    put(chip, icon(e ? e.type : "fleet"), h("span", { text: e ? `${e.name}` : "Équipement non précisé" }),
      e ? h("code", { text: e.id }) : null);
  };
  chip.addEventListener("click", () => equipmentPicker(equipmentId, (id) => { equipmentId = id; paintChip(); }));
  paintChip();

  const text = h("textarea", { rows: 1, maxlength: 2000, placeholder: "Décrivez le symptôme, posez une question, ou déposez une photo…", "aria-label": "Question" });
  const file = h("input", { type: "file", accept: "image/jpeg,image/png,image/webp", capture: "environment", hidden: true });
  const preview = h("div", { class: "preview", hidden: true });
  // Photo jointe par le bouton appareil photo, un coller (Ctrl+V) ou un glisser-déposer.
  const setPhoto = (blob) => {
    if (!blob) return;
    // Même limite que le serveur : on prévient tout de suite au lieu d'envoyer un fichier qui sera refusé.
    if (blob.size > 8 * 1024 * 1024) return toast("Photo trop volumineuse (8 Mo maximum).");
    photo = blob;
    // URL locale (blob:) pour afficher l'aperçu sans envoyer la photo.
    const url = URL.createObjectURL(blob);
    put(preview, h("img", { src: url, alt: "Photo jointe" }),
      h("button", { class: "icon-btn", "aria-label": "Retirer la photo", onclick: () => { photo = null; preview.hidden = true; } }, icon("close")));
    preview.hidden = false;
  };
  file.addEventListener("change", () => setPhoto(file.files[0]));
  // La zone de texte grandit avec son contenu, jusqu'à 180 px.
  text.addEventListener("input", () => { text.style.height = "auto"; text.style.height = `${Math.min(text.scrollHeight, 180)}px`; });
  // Coller une capture d'écran (Ctrl+V) la joint comme photo.
  text.addEventListener("paste", (e) => { const item = [...e.clipboardData.items].find((i) => i.type.startsWith("image/")); if (item) setPhoto(item.getAsFile()); });
  const send = h("button", { class: "btn primary send", type: "submit", "aria-label": "Envoyer" }, icon("send"), h("span", { text: "Envoyer" }));
  // Entrée envoie ; Maj+Entrée va à la ligne.
  text.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); composer.requestSubmit(); } });

  // Dictée : un clic sur le micro enregistre la question, la fait transcrire, puis la place dans la zone de texte.
  // L'utilisateur peut relire et corriger avant d'envoyer (contrairement au mode Conversation, entièrement vocal).
  const mic = canRecord ? h("button", { class: "icon-btn mic", type: "button", title: "Dicter la question", "aria-label": "Dicter la question" }, icon("mic")) : null;
  if (mic) {
    let recorder = null;
    mic.addEventListener("click", async () => {
      if (recorder?.active) { recorder.stop(); return; }          // second clic : terminer tout de suite
      recorder = new Recorder({ onLevel: (v) => mic.style.setProperty("--level", v.toFixed(2)) });
      mic.classList.add("recording");
      try {
        const blob = await recorder.record();
        if (!blob) { toast("Je n'ai rien entendu. Réessayez en parlant près du micro."); return; }
        mic.classList.add("working");
        const spoken = await transcribe(blob);
        if (spoken) { text.value = (text.value ? text.value + " " : "") + spoken; text.dispatchEvent(new Event("input")); text.focus(); }
      } catch (e) {
        toast(e.name === "NotAllowedError" ? "Accès au micro refusé : autorisez-le dans le navigateur." : e.message);
      } finally { mic.classList.remove("recording", "working"); }
    });
  }

  const composer = h("form", { class: "composer card paper" },
    h("div", { class: "composer-top" }, chip, h("span", { class: "hint", text: "Entrée pour envoyer · Maj+Entrée pour une nouvelle ligne" })),
    preview,
    h("div", { class: "composer-row" },
      h("button", { class: "icon-btn camera", type: "button", title: "Joindre une photo", "aria-label": "Joindre une photo", onclick: () => file.click() }, icon("camera")),
      mic, text, file, send));
  // Envoi : la question part en flux SSE ; chaque étape terminée allume le suivi, puis la réponse remplace le suivi.
  composer.addEventListener("submit", async (event) => {
    event.preventDefault();
    // Photo seule sans texte : question par défaut.
    const question = text.value.trim() || (photo ? "Identifie cet équipement et indique les vérifications documentées utiles." : "");
    if (!question) return text.focus();
    send.disabled = true;
    // L'échange est gardé dans state.chat : revenir sur la page Assistant réaffiche la conversation.
    const item = { question, equipmentId, photoURL: photo ? URL.createObjectURL(photo) : null, result: null };
    state.chat.push(item);
    // FormData : formulaire « multipart » (texte + fichiers), le format attendu par /ask/stream pour joindre une photo.
    const form = new FormData();
    form.append("question", question);
    if (equipmentId) form.append("equipment_id", equipmentId);
    if (photo) form.append("photo", photo, "photo.jpg");
    // La zone de saisie est vidée tout de suite ; la question reste visible dans le fil.
    text.value = ""; text.style.height = "auto"; photo = null; preview.hidden = true;
    const progress = progressTrack(Boolean(item.photoURL));
    thread.querySelector(".welcome")?.remove();
    thread.append(questionCard(item), progress.node);
    progress.node.scrollIntoView({ behavior: "smooth", block: "end" });
    pulse(true);
    try {
      for await (const event of streamAsk(form)) {
        if (event.type === "step") progress.step(event.node);
        if (event.type === "error") throw new Error(event.detail);
        if (event.type === "result") item.result = event.result;
      }
      if (!item.result) throw new Error("Réponse incomplète. Réessayez.");
      // Le suivi de progression est remplacé par la carte réponse.
      progress.node.replaceWith(answerCard(item.result));
    } catch (e) {
      progress.fail(e.message);
    } finally {
      pulse(false); send.disabled = false; text.focus();
    }
  });

  // Glisser-déposer d'une photo sur la page.
  ["dragenter", "dragover"].forEach((t) => page.addEventListener(t, (e) => { e.preventDefault(); page.classList.add("dropping"); }));
  ["dragleave", "drop"].forEach((t) => page.addEventListener(t, (e) => { e.preventDefault(); page.classList.remove("dropping"); }));
  page.addEventListener("drop", (e) => setPhoto([...e.dataTransfer.files].find((f) => f.type.startsWith("image/"))));

  // Premier affichage : message d'accueil et exemples ; sinon, on réaffiche la conversation en cours.
  if (!state.chat.length) {
    thread.append(h("section", { class: "welcome" },
      h("p", { class: "eyebrow", text: `Bonjour ${state.user.full_name.split(" ")[0]}` }),
      h("h2", {}, "Que se passe-t-il ", h("em", { text: "sur l'appareil" }), " ?"),
      h("p", { class: "lede", text: "Chaque réponse cite la page et la figure du manuel. Rien n'est créé sans votre accord." }),
      state.telegram ? h("a", { class: "telegram-card", href: state.telegram, target: "_blank", rel: "noopener noreferrer" },
        icon("telegram", "big"), h("span", {}, h("b", { text: "Sur le terrain ? Continuez sur Telegram" }),
          h("small", { text: "Même assistant, mêmes droits : photo, question et validation de ticket depuis le téléphone." }))) : null,
      h("div", { class: "examples" }, EXAMPLES.filter(([, id]) => !id || typeOf(id)).map(([q, id]) =>
        h("button", { class: "example", onclick: () => { text.value = q; equipmentId = id; paintChip(); text.focus(); } },
          icon(id ? typeOf(id).type : "chat"), h("span", { text: q }))))));
  } else {
    for (const item of state.chat) thread.append(questionCard(item), item.result ? answerCard(item.result) : h("div"));
  }
  page.append(h("div", { class: "drop-veil" }, icon("camera", "big"), "Déposez la photo de l'appareil"), thread, composer);
  text.focus();
}

// Bulle de la question posée (heure, équipement, photo éventuelle).
function questionCard(item) {
  const e = typeOf(item.equipmentId);
  return h("article", { class: "q-card" },
    h("div", { class: "q-meta" }, h("span", { class: "mono", text: new Date().toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" }) }),
      e ? h("span", { class: "tag" }, icon(e.type), e.id) : null),
    item.photoURL ? h("img", { class: "q-photo", src: item.photoURL, alt: "Photo du technicien" }) : null,
    h("p", { text: item.question }));
}

// Suivi de progression : les étapes s'allument au fil des événements réellement reçus du serveur.
function progressTrack(hasPhoto) {
  const items = new Map();
  const list = h("ol", { class: "steps" }, STEPS.map(([key, label]) => {
    const li = h("li", { "data-step": key }, h("span", { class: "dot" }), label);
    items.set(key, li);
    return li;
  }));
  const seconds = h("span", { class: "mono", text: "0 s" });
  const start = Date.now();
  // Chronomètre affiché pendant le traitement, arrêté à l'étape « Réponse » ou en cas d'échec.
  const timer = setInterval(() => { seconds.textContent = `${Math.round((Date.now() - start) / 1000)} s`; }, 500);
  const node = h("article", { class: "progress card" },
    h("div", { class: "progress-head" }, h("b", { text: hasPhoto ? "Lecture de la photo et des manuels" : "Recherche dans les manuels" }), seconds),
    list, h("div", { class: "scan" }));
  items.get("check_access").classList.add("live");
  return {
    node,
    step(key) {
      const li = items.get(key);
      if (!li) return;
      li.classList.remove("live"); li.classList.add("done");
      // L'étape suivante s'allume « en cours » (sauf si elle est déjà terminée : certaines étapes sont sautées).
      const next = STEPS.findIndex(([k]) => k === key) + 1;
      if (STEPS[next] && !items.get(STEPS[next][0]).classList.contains("done")) items.get(STEPS[next][0]).classList.add("live");
      if (key === "respond") clearInterval(timer);
    },
    fail(message) {
      clearInterval(timer);
      node.classList.add("failed");
      node.replaceChildren(h("div", { class: "progress-head" }, icon("warning"), h("b", { text: message })));
    },
  };
}

// --------------------------------------------------------------------- réponses
// Titre court d'un document pour l'affichage.
function docLabel(id) {
  const d = state.documents[id];
  return d ? d.title.replace(/^(Module technique|Aide-mémoire|Corrigé de mise en situation) - /, "") : id;
}

// Bloc facultatif d'une réponse (observations, hypothèses, points à vérifier).
function section(title, tone, items) {
  return items && items.length ? h("section", { class: `facet ${tone}` }, h("h3", { text: title }),
    h("ul", {}, items.map((i) => h("li", { text: i })))) : null;
}

// Carte réponse : tampon, texte, facettes, citations cliquables, incidents FDA, bon de travail, métriques.
function answerCard(result) {
  const r = result.response;
  // Tampon et couleur selon le statut (Sourcé, À préciser, Abstention, Refusé).
  const s = STATUS[r.status];
  const card = h("article", { class: `a-card card paper tone-${s.tone}` });
  const body = [
    h("div", { class: `stamp ${s.tone}`, text: s.stamp, "aria-label": s.label }),
    h("p", { class: "eyebrow", text: s.label }),
    richText(r.answer),
    r.clarification_question ? h("div", { class: "ask-back" }, icon("chat"), h("p", { text: r.clarification_question })) : null,
    h("div", { class: "facets" },
      section("Vu sur la photo", "seen", r.visual_observations),
      section("Hypothèses non confirmées", "maybe", r.hypotheses),
      section("À vérifier", "check", r.uncertainties)),
  ];
  if (r.citations.length) {
    body.push(h("div", { class: "citations" }, h("p", { class: "eyebrow", text: "Sources consultables" }),
      // Chaque citation est un bouton qui ouvre le tiroir de la source exacte (figure, extrait, page du PDF).
      r.citations.map((c) => h("button", { class: `cite ${c.element_id.startsWith("figure") ? "fig" : ""}`, onclick: () => openSource(c) },
        icon(c.element_id.startsWith("figure") ? "camera" : "doc"),
        h("span", {}, h("b", { text: docLabel(c.document_id) }), h("small", { text: `page ${c.page} · ${c.element_id.replace(/_/g, " ")}` }))))));
  }
  if (result.history && result.history.length) body.push(incidents(result.history));
  if (r.proposed_action || result.ticket) body.push(workOrder(result, card));
  // Pied de carte : durée, appels au modèle et au serveur MCP, avertissement.
  const m = result.metrics || {};
  body.push(h("footer", { class: "a-foot" },
    h("span", { text: `${m.seconds ?? "–"} s` }), h("span", { text: `${m.llm_calls ?? 0} appel(s) au modèle` }),
    h("span", { text: `${m.mcp_calls ?? 0} appel(s) MCP` }), h("span", { class: "disclaimer", text: result.disclaimer })));
  put(card, ...body.filter(Boolean));
  return card;
}

// Frise des incidents FDA comparables, avec rappel qu'ils ne décrivent pas l'appareil de l'utilisateur.
function incidents(history) {
  const details = h("details", { class: "incidents" },
    h("summary", {}, icon("journal"), `Incidents comparables · ${history.length} rapports publics FDA`),
    h("p", { class: "fine", text: "Rapports déclaratifs sur des appareils de la même classe : ils ne décrivent pas votre appareil." }),
    h("ol", { class: "timeline" }, history.map((i) => h("li", {},
      h("span", { class: "mono", text: i.date }), h("b", { text: i.problems.join(", ") }),
      h("small", { text: `${i.device} · ${i.scope} · rapport ${i.report_number}` }), h("p", { text: i.narrative })))));
  return details;
}

// Bon de travail. Si le texte est modifié, « Approuver » est bloqué jusqu'à l'enregistrement de la nouvelle
// version : on n'approuve jamais un autre texte que celui affiché.
// POURQUOI CETTE PRUDENCE ? L'approbation est liée à l'empreinte SHA-256 du texte exact (voir medimaint/security.py) :
// si le texte affiché change, l'ancienne empreinte ne correspond plus et le serveur refuserait de toute façon.
function workOrder(result, card) {
  // Ticket déjà créé : on affiche le bon scellé avec le tampon « Approuvé ».
  const done = result.ticket && ["created", "already_created"].includes(result.ticket.status);
  const p = result.response.proposed_action;
  if (done) {
    return h("section", { class: "work-order sealed" }, h("div", { class: "stamp ok big", text: "Approuvé" }),
      h("p", { class: "eyebrow", text: "Bon de travail" }), h("h3", { text: `Ticket ${result.ticket.id}` }),
      h("p", { text: p ? p.title : "" }), h("small", { text: "Créé via le serveur MCP après votre approbation." }));
  }
  // Pas de décision attendue : soit rien à afficher, soit le motif d'un ticket non créé.
  if (!result.awaiting_approval || !p) {
    return result.ticket ? h("p", { class: "facet check", text: result.ticket.detail || "Ticket non créé." }) : null;
  }
  const title = h("input", { value: p.title, maxlength: 200, "aria-label": "Titre du ticket" });
  const desc = h("textarea", { rows: 7, maxlength: 4000, "aria-label": "Description du ticket" });
  desc.value = p.description;
  const note = h("p", { class: "fine" });
  const approve = h("button", { class: "btn primary", type: "button" }, icon("shield"), "Approuver et créer");
  const save = h("button", { class: "btn", type: "button", hidden: true }, "Enregistrer cette version");
  const reject = h("button", { class: "btn ghost", type: "button" }, "Rejeter");
  const sync = () => {
    // Texte modifié : « Approuver » est bloqué et « Enregistrer cette version » apparaît (nouvelle empreinte côté serveur).
    const changed = title.value.trim() !== p.title || desc.value.trim() !== p.description;
    approve.disabled = changed; save.hidden = !changed;
    note.textContent = changed ? "Texte modifié : enregistrez-le, puis approuvez la nouvelle version." : "Rien n'est créé avant votre approbation du texte exact ci-dessus.";
  };
  title.addEventListener("input", sync); desc.addEventListener("input", sync); sync();
  // Envoie la décision (approuver avec l'empreinte du contenu, modifier ou rejeter) puis réaffiche la carte.
  const decide = async (body) => {
    // Boutons désactivés pendant l'envoi : empêche un double clic (le serveur est de toute façon idempotent).
    for (const b of [approve, save, reject]) b.disabled = true;
    try {
      const next = await api(`/runs/${result.run_id}/decision`, { method: "POST", body });
      // La carte est redessinée avec l'état renvoyé par le serveur (ticket créé, nouveau contenu à approuver...).
      card.replaceWith(answerCard(next));
      if (body.action === "approve" && next.ticket && next.ticket.id) toast(`Ticket ${next.ticket.id} créé`, "ok");
      if (body.action === "reject") toast("Brouillon rejeté : rien n'a été créé.", "ok");
    } catch (e) { toast(e.message); sync(); reject.disabled = false; }
  };
  // L'approbation envoie l'empreinte du contenu AFFICHÉ : le serveur refuse si elle ne correspond plus.
  approve.addEventListener("click", () => decide({ action: "approve", content_sha256: p.content_sha256 }));
  save.addEventListener("click", () => decide({ action: "edit", title: title.value, description: desc.value }));
  reject.addEventListener("click", () => decide({ action: "reject" }));
  return h("section", { class: "work-order" },
    h("div", { class: "wo-head" }, icon("ticket"), h("div", {}, h("p", { class: "eyebrow", text: "Bon de travail · en attente de votre accord" }),
      h("h3", {}, "Ticket pour ", h("code", { text: p.equipment_id })))),
    h("label", { text: "Titre" }), title, h("label", { text: "Description" }), desc, note,
    h("div", { class: "wo-actions" }, approve, save, reject),
    h("p", { class: "mono tiny", text: `empreinte ${p.content_sha256.slice(0, 16)}…` }));
}

// ------------------------------------------------------------------ tiroir source
// Tiroir des sources : extrait exact, figure éventuelle et rendu de la vraie page du PDF.
// <dialog> : fenêtre native du navigateur ; showModal() l'affiche par-dessus la page.
async function openSource(c) {
  const drawer = h("dialog", { class: "drawer" });
  const close = () => drawer.close();
  drawer.addEventListener("close", () => drawer.remove());
  put(drawer, h("div", { class: "drawer-head" }, h("div", {}, h("p", { class: "eyebrow", text: `page ${c.page} · ${c.element_id}` }),
    h("h2", { text: docLabel(c.document_id) })), h("button", { class: "icon-btn", "aria-label": "Fermer", onclick: close }, icon("close"))),
  h("div", { class: "drawer-body" }, h("div", { class: "loading", text: "Ouverture de la source…" })));
  document.body.append(drawer);
  drawer.showModal();
  try {
    // Trois chargements protégés par les droits : texte exact de l'extrait, rendu de la page, image de la figure.
    const info = await api(`/documents/${c.document_id}/elements/${c.element_id}`);
    const pageImg = await imageURL(`/documents/${c.document_id}/pages/${c.page}`);
    const figure = info.has_image ? await imageURL(`/documents/${c.document_id}/elements/${c.element_id}/image`) : null;
    put(drawer.querySelector(".drawer-body"), 
      figure ? h("figure", { class: "figure-crop" }, h("img", { src: figure, alt: info.title }), h("figcaption", { text: info.title })) : null,
      h("section", { class: "excerpt" }, h("p", { class: "eyebrow", text: "Extrait cité, mot pour mot" }), h("h3", { text: info.title }),
        h("pre", { text: info.text })),
      h("figure", { class: "page-shot" }, h("img", { src: pageImg, alt: `Page ${c.page}` }), h("figcaption", { text: `Page ${c.page} du document original` })),
      h("p", { class: "fine" }, `${info.publisher} · ${info.licence} · `,
        h("a", { href: info.url, target: "_blank", rel: "noopener noreferrer" }, "document officiel ", icon("external"))));
  } catch (e) {
    put(drawer.querySelector(".drawer-body"), h("p", { class: "form-error", text: e.message }));
  }
}

// ------------------------------------------------------------------- conversation vocale
// Envoie un enregistrement au serveur et renvoie le texte prononcé (Whisper chez Groq ; l'audio n'est pas conservé).
async function transcribe(blob) {
  const form = new FormData();
  // L'extension n'est qu'indicative ; le serveur se fie au type déclaré par le navigateur (ex. audio/webm).
  form.append("audio", blob, blob.type.includes("ogg") ? "voix.ogg" : "voix.webm");
  const data = await api("/voice/transcribe", { method: "POST", form });
  return (data.text || "").trim();
}

// Ce que dit Maïa pendant le traitement : à chaque étape terminée du graphe, elle annonce la suivante.
const NARRATION = {
  check_access: "J'analyse votre demande…", analyze: "Je cherche dans les manuels…",
  retrieve: "Je lis les extraits trouvés…", consult_history: "Je consulte l'historique de l'équipement…",
  generate: "Je vérifie chaque phrase dans les sources…", verify: "Je mets la réponse en forme…",
  respond: "C'est prêt.", prepare_ticket: "J'ai préparé un bon de travail.",
};

// Page Conversation : on parle à Maïa, elle répond à voix haute. Les réponses restent affichées en dessous,
// avec leurs sources cliquables et, s'il y a lieu, le bon de travail à approuver à l'écran.
// DÉROULEMENT D'UN TOUR DE CONVERSATION
//   clic micro -> listen() : enregistrement jusqu'au silence (Recorder, voice.js)
//   -> transcribe() : envoi de l'audio à /voice/transcribe (Whisper chez Groq) -> texte
//   -> ask() : même traitement que l'Assistant (/ask/stream, avec channel=conversation)
//   -> answerAloud() : Maïa lit la réponse (speechSynthesis du navigateur), l'avatar s'anime
//   -> en mode « mains libres », l'écoute reprend automatiquement.
// L'utilisateur peut interrompre Maïa à tout moment : bouton « Arrêter Maïa », touche Échap, ou clic sur l'avatar.
function pageConversation(page) {
  // Préférences gardées le temps de la session (changer de page ne les perd pas).
  // state.voice garde les préférences et les échanges de la page pendant toute la session.
  const v = state.voice ||= { items: [], handsFree: false, speakOn: canSpeak, equipmentId: null, greeted: false, tab: "live" };
  const avatar = new Avatar();
  const status = h("p", { class: "voice-status", "aria-live": "polite" });
  const say = (message) => { status.textContent = message; };
  // alive passe à false quand on quitte la page : les traitements en cours ne touchent plus l'écran.
  let recorder = null, busy = false, alive = true;

  // ---- Parole de Maïa, avec le bouton « Arrêter » visible tant qu'elle parle.
  const stopBtn = h("button", { class: "btn voice-stop", type: "button", hidden: true, title: "Arrêter Maïa (Échap)" },
    icon("stop"), "Arrêter Maïa");
  const silence = (message = "Maïa s'est arrêtée. Touchez le micro pour continuer.") => {
    stopSpeaking();
    stopBtn.hidden = true;
    avatar.set("idle");
    say(message);
  };
  stopBtn.addEventListener("click", () => silence());
  // Fait parler Maïa : bouche animée à chaque mot, bouton Arrêter affiché, retour au repos à la fin.
  // Renvoie true si la lecture est allée jusqu'au bout, false si elle a été interrompue.
  const talk = async (text) => {
    if (!v.speakOn || !canSpeak) return true;
    let finished = true;
    avatar.set("speaking");
    stopBtn.hidden = false;
    await speak(text, { onWord: () => avatar.word(), onEnd: () => { finished = avatar.node.classList.contains("speaking"); } });
    stopBtn.hidden = true;
    if (alive && finished) avatar.set("idle");
    return finished;
  };
  // Échap arrête Maïa ; l'écouteur est retiré quand on quitte la page.
  const onKey = (e) => { if (e.key === "Escape" && !stopBtn.hidden) silence(); };
  document.addEventListener("keydown", onKey);

  // Quitter la page coupe le micro et la voix (route() appelle state.cleanup avant d'afficher une autre page).
  state.cleanup = () => { alive = false; recorder?.stop(); stopSpeaking(); document.removeEventListener("keydown", onKey); };

  // ---- Choix de l'équipement concerné (même fenêtre que dans l'Assistant).
  const chip = h("button", { class: "chip equip", type: "button" });
  const paintChip = () => {
    const e = typeOf(v.equipmentId);
    put(chip, icon(e ? e.type : "fleet"), h("span", { text: e ? e.name : "Équipement non précisé" }), e ? h("code", { text: e.id }) : null);
  };
  chip.addEventListener("click", () => equipmentPicker(v.equipmentId, (id) => { v.equipmentId = id; paintChip(); }));
  paintChip();

  // Interrupteurs : « Mains libres » relance l'écoute après chaque réponse ; « Voix » active la lecture à voix haute.
  const toggle = (label, key, onChange = () => {}) => {
    const input = h("input", { type: "checkbox" });
    input.checked = v[key];
    input.addEventListener("change", () => { v[key] = input.checked; onChange(input.checked); });
    return h("label", { class: "switch" }, input, h("span", { class: "track" }), label);
  };

  // ---- Colonne de droite : deux onglets, la conversation en cours et l'historique des échanges avec Maïa.
  const live = h("div", { class: "thread voice-thread" });
  const history = h("div", { class: "voice-history" });
  const tabLive = h("button", { class: "tab", type: "button", role: "tab" }, icon("voice"), "En cours");
  const tabHistory = h("button", { class: "tab", type: "button", role: "tab" }, icon("journal"), "Historique");
  const showTab = (name) => {
    v.tab = name;
    tabLive.classList.toggle("active", name === "live");
    tabHistory.classList.toggle("active", name === "history");
    tabLive.setAttribute("aria-selected", String(name === "live"));
    tabHistory.setAttribute("aria-selected", String(name === "history"));
    live.hidden = name !== "live";
    history.hidden = name !== "history";
    if (name === "history") loadHistory();
  };
  tabLive.addEventListener("click", () => showTab("live"));
  tabHistory.addEventListener("click", () => showTab("history"));
  // « Nouvelle conversation » vide l'onglet En cours ; les échanges restent dans l'historique.
  const fresh = h("button", { class: "btn ghost small", type: "button", title: "Vider l'écran : les échanges restent dans l'historique" },
    "Nouvelle conversation");
  fresh.addEventListener("click", () => { silence("Nouvelle conversation. Touchez le micro pour commencer."); v.items = []; paintLive(); showTab("live"); });

  // Onglet En cours : les échanges de cette session.
  const paintLive = () => {
    put(live, v.items.length ? v.items.flatMap((item) => [questionCard(item), item.result ? answerCard(item.result) : h("div")])
      : h("div", { class: "voice-empty" }, h("p", { class: "eyebrow", text: "Conversation" }),
        h("p", { text: "Les réponses s'affichent ici avec leurs sources. Un bon de travail ne s'approuve jamais à la voix : toujours à l'écran." })));
  };

  // Onglet Historique : échanges passés avec Maïa (enregistrés chiffrés, effacés après 30 jours), regroupés par jour.
  const loadHistory = async () => {
    put(history, h("div", { class: "loading", text: "Lecture de l'historique chiffré…" }));
    try {
      const rows = await api("/conversations?channel=conversation");
      tabHistory.lastChild.textContent = `Historique (${rows.length})`;
      if (!rows.length) {
        put(history, h("p", { class: "voice-empty", text: "Aucun échange avec Maïa pour l'instant." }));
        return;
      }
      // Map : dictionnaire qui conserve l'ordre d'insertion (ici, du jour le plus récent au plus ancien).
      const days = new Map();          // « lundi 21 décembre » -> lignes de ce jour
      for (const row of rows) {
        let day = new Date(row.created_at).toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });
        day = day[0].toUpperCase() + day.slice(1);       // « mercredi 23 décembre » -> « Mercredi 23 décembre »
        if (!days.has(day)) days.set(day, []);
        days.get(day).push(row);
      }
      const wipe = h("button", { class: "btn ghost small danger", type: "button" }, "Effacer l'historique");
      wipe.addEventListener("click", async () => {
        if (!window.confirm("Effacer définitivement tous vos échanges avec Maïa ?")) return;
        try { const r = await api("/conversations?channel=conversation", { method: "DELETE" }); toast(`${r.deleted} échange(s) effacé(s)`, "ok"); loadHistory(); }
        catch (e) { toast(e.message); }
      });
      put(history, h("div", { class: "history-head" }, h("p", { class: "fine", text: "Vos échanges avec Maïa, chiffrés et effacés automatiquement après 30 jours." }), wipe),
        [...days].map(([day, items]) => h("section", { class: "history-day" }, h("p", { class: "eyebrow", text: day }),
          items.map((row) => {
            const s = STATUS[row.result.response.status];
            const replay = h("button", { class: "btn ghost small", type: "button" }, icon("voice"), "Réécouter");
            replay.addEventListener("click", (e) => { e.preventDefault(); talk(spokenText(row.result, docLabel)); });
            const entry = h("details", { class: "entry" }, h("summary", {},
              h("span", { class: `dot ${s.tone}` }), h("span", { class: "mono", text: row.created_at.slice(11, 16) }),
              h("b", { text: row.question }), h("span", { class: `tag ${s.tone}`, text: s.stamp })));
            // Réponse construite à la première ouverture seulement (affichage plus rapide).
            entry.addEventListener("toggle", () => {
              if (entry.open && entry.children.length === 1) entry.append(h("div", { class: "entry-tools" }, replay), answerCard(row.result));
            });
            return entry;
          }))));
    } catch (e) { put(history, h("p", { class: "form-error", text: e.message })); }
  };

  // Met à jour le nombre d'échanges affiché dans l'onglet Historique.
  const refreshCount = () => api("/conversations?channel=conversation")
    .then((rows) => { tabHistory.lastChild.textContent = `Historique (${rows.length})`; }).catch(() => {});

  // ---- Lit la réponse, puis relance l'écoute en mains libres.
  const answerAloud = async (result) => {
    say("Maïa répond… (bouton « Arrêter Maïa » ou Échap pour l'interrompre)");
    const finished = await talk(spokenText(result, docLabel));
    if (!alive || !finished) return;
    say(canRecord ? "Touchez le micro pour poser une autre question." : "Écrivez votre prochaine question.");
    // Pas de relance automatique quand un ticket attend une décision : l'utilisateur doit d'abord lire l'écran.
    if (v.handsFree && canRecord && !result.response.proposed_action && result.response.status !== "refused") listen();
  };

  // Un tour de conversation à partir d'un texte (dicté ou tapé) : même traitement que l'Assistant, en flux.
  const ask = async (question) => {
    busy = true;
    showTab("live");
    const item = { question, equipmentId: v.equipmentId, photoURL: null, result: null };
    v.items.push(item);
    live.querySelector(".voice-empty")?.remove();
    live.append(questionCard(item));
    avatar.set("thinking");
    say("Je réfléchis…");
    const form = new FormData();
    form.append("question", question);
    form.append("channel", "conversation");      // rangé dans l'historique de Maïa, pas dans celui de l'Assistant
    if (v.equipmentId) form.append("equipment_id", v.equipmentId);
    pulse(true);
    try {
      for await (const event of streamAsk(form)) {
        if (event.type === "step" && NARRATION[event.node]) say(NARRATION[event.node]);
        if (event.type === "error") throw new Error(event.detail);
        if (event.type === "result") item.result = event.result;
      }
      if (!item.result) throw new Error("Réponse incomplète. Réessayez.");
      const card = answerCard(item.result);
      live.append(card);
      card.scrollIntoView({ behavior: "smooth", block: "start" });
      refreshCount();                              // l'échange vient d'être enregistré dans l'historique
      busy = false;
      await answerAloud(item.result);
    } catch (e) {
      busy = false;
      avatar.set("idle");
      say(e.message);
      talk(e.message);
    } finally { pulse(false); }
  };

  // Écoute : enregistre jusqu'au silence, transcrit, puis pose la question.
  const listen = async () => {
    if (busy || !alive) return;
    silence("Je vous écoute…");
    recorder = new Recorder({ onLevel: (lvl) => avatar.level(lvl) });
    avatar.set("listening");
    mic.classList.add("recording");
    say("Je vous écoute… (je m'arrête quand vous vous taisez)");
    try {
      const blob = await recorder.record();
      mic.classList.remove("recording");
      if (!alive) return;
      if (!blob) { avatar.set("idle"); say("Je n'ai rien entendu. Touchez le micro et parlez près de lui."); return; }
      avatar.set("thinking");
      say("Je transcris ce que vous avez dit…");
      const question = await transcribe(blob);
      if (!question || question.length < 3) { avatar.set("idle"); say("Je n'ai pas compris. Pouvez-vous répéter ?"); return; }
      await ask(question);
    } catch (e) {
      mic.classList.remove("recording");
      avatar.set("idle");
      say(e.name === "NotAllowedError" ? "Accès au micro refusé : autorisez-le dans la barre d'adresse du navigateur." : e.message);
    }
  };

  // Le gros bouton micro : écouter, ou terminer tout de suite si l'écoute est en cours.
  const mic = h("button", { class: "voice-mic", type: "button", disabled: !canRecord, "aria-label": "Parler à Maïa" }, icon("mic", "big"));
  mic.addEventListener("click", async () => {
    if (recorder?.active) { recorder.stop(); return; }
    if (!v.greeted && v.speakOn) {
      // Première fois : Maïa se présente (le navigateur n'autorise la voix qu'après un geste de l'utilisateur).
      v.greeted = true;
      say("Maïa se présente…");
      const finished = await talk(`Bonjour ${state.user.full_name.split(" ")[0]}, je suis Maïa. Décrivez-moi le problème.`);
      if (alive && finished) listen();
      return;
    }
    listen();
  });
  // Toucher l'avatar pendant qu'il parle l'interrompt aussi.
  avatar.node.addEventListener("click", () => { if (!stopBtn.hidden) silence(); });

  // Saisie au clavier : même conversation, utile dans un lieu bruyant ou sans micro.
  const typed = h("input", { type: "text", maxlength: 2000, placeholder: "…ou écrivez votre question à Maïa", "aria-label": "Question écrite" });
  const typedForm = h("form", { class: "voice-typed" }, typed,
    h("button", { class: "btn primary", type: "submit", "aria-label": "Envoyer" }, icon("send")));
  typedForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const q = typed.value.trim();
    if (q.length < 3 || busy) return;
    typed.value = "";
    silence("Je réfléchis…");
    ask(q);
  });

  say(canRecord ? "Touchez le micro et parlez : Maïa vous répond à voix haute, avec ses sources."
    : "Ce navigateur ne permet pas d'enregistrer la voix : écrivez votre question, Maïa répondra à voix haute.");
  paintLive();

  page.append(h("div", { class: "voice-layout" },
    h("section", { class: "voice-card card" },
      avatar.node,
      h("h2", { class: "voice-name" }, "Maïa", h("small", { text: "assistante vocale de maintenance" })),
      status,
      h("div", { class: "voice-controls" }, mic, stopBtn),
      h("div", { class: "voice-options" }, chip,
        toggle("Mains libres", "handsFree"),
        toggle("Voix", "speakOn", (on) => { if (!on) silence("Voix coupée : les réponses restent affichées."); })),
      typedForm),
    h("section", { class: "voice-panel" },
      h("div", { class: "tabs", role: "tablist" }, tabLive, tabHistory, fresh),
      live, history)));
  showTab(v.tab || "live");
  // Le nombre d'échanges enregistrés s'affiche dans l'onglet dès l'ouverture de la page.
  if (v.tab !== "history") refreshCount();
}

// Page Parc : équipements autorisés ; un clic affiche tickets ouverts et incidents (via le serveur MCP).
// Promise.all (plus bas) lance plusieurs appels en même temps et attend qu'ils soient tous terminés.
function pagePark(page) {
  const detail = h("aside", { class: "detail card paper" }, h("p", { class: "fine", text: "Choisissez un appareil pour voir ses tickets et les incidents comparables." }));
  const show = async (e, button) => {
    page.querySelectorAll(".asset.chosen").forEach((b) => b.classList.remove("chosen"));
    button.classList.add("chosen");
    put(detail, h("div", { class: "detail-head" }, icon(e.type, "big"), h("div", {}, h("h2", { text: e.name }), h("code", { text: e.id }))),
      h("div", { class: "loading", text: "Interrogation du serveur MCP…" }));
    try {
      // Deux appels en parallèle, tous deux transmis au serveur MCP qui revérifie les droits.
      const [tickets, history] = await Promise.all([api(`/equipment/${e.id}/tickets`), api(`/equipment/${e.id}/history`)]);
      detail.querySelector(".loading").replaceWith(
        h("h3", { text: `Tickets ouverts · ${tickets.length}` }),
        tickets.length ? h("ul", { class: "tickets" }, tickets.map((t) => h("li", {}, h("b", { text: `${t.id} · ${t.title}` }),
          h("small", { text: `${t.created_by} · ${t.created_at.slice(0, 16).replace("T", " ")}` }), h("p", { text: t.description }))))
          : h("p", { class: "fine", text: "Aucun ticket ouvert. L'assistant peut en préparer un." }),
        incidents(history));
      detail.querySelector("details").open = true;
    } catch (err) { detail.querySelector(".loading").replaceWith(h("p", { class: "form-error", text: err.message })); }
  };
  page.append(h("div", { class: "park" }, h("div", {}, FAMILIES.map((family) => {
    const items = state.equipment.filter((e) => e.family === family);
    return items.length ? h("section", {}, h("p", { class: "eyebrow", text: family }), h("div", { class: "asset-grid" }, items.map((e) => {
      const b = h("button", { class: "asset" }, icon(e.type, "big"), h("b", { text: e.brand || TYPE_NAMES[e.type] }),
        h("small", { text: e.brand ? TYPE_NAMES[e.type] : "modèle générique" }), h("code", { text: e.id }));
      b.addEventListener("click", () => show(e, b));
      return b;
    }))) : null;
  })), detail));
}

// ------------------------------------------------------------------ bibliothèque
// Page Bibliothèque : documents autorisés, avec éditeur et licence.
function pageLibrary(page) {
  const docs = state.documentList;
  const search = h("input", { type: "search", placeholder: "Filtrer : concentrateur, AirSep, OMS…", "aria-label": "Filtrer les documents" });
  const shelf = h("div", { class: "shelf" });
  const paint = () => {
    // Filtre en direct sur le titre, l'éditeur, la marque et le type d'appareil.
    const q = search.value.toLowerCase();
    put(shelf, ...docs.filter((d) => !q || `${d.title} ${d.publisher} ${d.brand || ""} ${TYPE_NAMES[d.equipment_type]}`.toLowerCase().includes(q))
      .map((d) => h("button", { class: `book ${d.type.replace(/\W+/g, "-")}`, onclick: () => viewer(d) },
        icon(d.equipment_type, "big"), h("span", { class: "book-type", text: d.type }), h("b", { text: d.title.split(" - ").slice(1).join(" - ") || d.title }),
        h("small", { text: `${d.publisher} · ${d.version} · ${d.pages} p. · ${d.language.toUpperCase()}` }))));
  };
  search.addEventListener("input", paint);
  paint();
  page.append(h("div", { class: "library-head" }, h("p", { class: "lede", text: `${docs.length} documents accessibles avec votre profil, tous publiés par leur éditeur et vérifiés par empreinte.` }), search), shelf);
}

// Liseuse : affiche une page du PDF, avec navigation page par page.
async function viewer(d) {
  let pageNo = 1;
  const img = h("img", { alt: "" });
  const label = h("span", { class: "mono" });
  const dialog = h("dialog", { class: "drawer wide" });
  const load = async () => {
    label.textContent = `page ${pageNo} / ${d.pages}`;
    img.alt = `${d.title}, page ${pageNo}`;
    try { img.src = await imageURL(`/documents/${d.document_id}/pages/${pageNo}`); } catch (e) { toast(e.message); }
  };
  // Page suivante ou précédente, sans sortir des bornes du document ; les flèches du clavier fonctionnent aussi.
  const move = (step) => { pageNo = Math.min(d.pages, Math.max(1, pageNo + step)); load(); };
  put(dialog, h("div", { class: "drawer-head" }, h("div", {}, h("p", { class: "eyebrow", text: `${d.publisher} · ${d.licence}` }), h("h2", { text: d.title })),
    h("button", { class: "icon-btn", "aria-label": "Fermer", onclick: () => dialog.close() }, icon("close"))),
  h("div", { class: "pager" }, h("button", { class: "btn ghost", onclick: () => move(-1) }, "← précédente"), label,
    h("button", { class: "btn ghost", onclick: () => move(1) }, "suivante →"),
    h("a", { class: "btn ghost", href: d.url, target: "_blank", rel: "noopener noreferrer" }, "Original ", icon("external"))),
  h("div", { class: "drawer-body" }, h("figure", { class: "page-shot" }, img)));
  dialog.addEventListener("keydown", (e) => { if (e.key === "ArrowRight") move(1); if (e.key === "ArrowLeft") move(-1); });
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  load();
}

// ------------------------------------------------------------------------ journal
// Page Journal : dernières conversations de l'utilisateur.
async function pageJournal(page) {
  page.append(h("div", { class: "loading", text: "Lecture du journal chiffré…" }));
  try {
    const rows = await api("/conversations");
    put(page, rows.length ? h("div", { class: "journal" }, rows.map((row) => {
      const s = STATUS[row.result.response.status];
      const d = h("details", { class: "entry" }, h("summary", {},
        h("span", { class: `dot ${s.tone}` }), h("span", { class: "mono", text: row.created_at.slice(0, 16).replace("T", " ") }),
        h("b", { text: row.question }), row.channel === "conversation" ? h("span", { class: "tag", text: "Maïa" }) : null,
        h("span", { class: `tag ${s.tone}`, text: s.stamp })));
      // La carte réponse n'est construite qu'à la première ouverture de la ligne (chargement plus rapide).
      d.addEventListener("toggle", () => { if (d.open && d.children.length === 1) d.append(answerCard(row.result)); }, { once: false });
      return d;
    })) : h("p", { class: "lede", text: "Aucun échange enregistré. Les échanges sont chiffrés et effacés après 30 jours." }));
  } catch (e) { put(page, h("p", { class: "form-error", text: e.message })); }
}

// -------------------------------------------------------------------- supervision
// Page Supervision (responsables) : volumes, statuts, latences, versions et accès refusés.
async function pageSupervision(page) {
  page.append(h("div", { class: "loading", text: "Calcul des indicateurs…" }));
  try {
    const s = await api("/stats");
    // total au moins 1 : évite une division par zéro quand il n'y a encore aucune demande.
    const total = Math.max(1, s.runs);
    const tile = (label, value, sub) => h("div", { class: "tile card" }, h("small", { text: label }), h("b", { text: value }), sub ? h("span", { class: "fine", text: sub }) : null);
    put(page, 
      h("div", { class: "tiles" },
        tile("Demandes", s.runs, "500 dernières"), tile("Erreurs", s.errors),
        tile("Latence médiane", s.latency_median_s == null ? "–" : `${s.latency_median_s.toFixed(1)} s`),
        tile("Latence p95", s.latency_p95_s == null ? "–" : `${s.latency_p95_s.toFixed(1)} s`, "objectif < 30 s"),
        tile("Appels au modèle", s.llm_calls), tile("Tokens", s.tokens.toLocaleString("fr-FR"))),
      h("section", { class: "card paper" }, h("h3", { text: "Issues des demandes" }), h("div", { class: "bars" },
        Object.entries(STATUS).map(([key, v]) => {
          const n = s.by_status[key] || 0;
          const bar = h("span", { class: `bar ${v.tone}` });
          // Largeur de la barre = part des demandes ayant ce statut.
          bar.style.width = `${(100 * n) / total}%`;
          return h("div", { class: "bar-row" }, h("span", { text: v.stamp }), h("div", { class: "bar-track" }, bar), h("b", { text: n }));
        }))),
      h("div", { class: "split" },
        h("section", { class: "card paper" }, h("h3", { text: "Versions actives" }), h("dl", { class: "versions" },
          Object.entries(s.versions).flatMap(([k, v]) => [h("dt", { text: k.replace(/_/g, " ") }), h("dd", { class: "mono", text: v ?? "–" })]))),
        h("section", { class: "card paper" }, h("h3", { text: "Accès refusés récents" }), s.denied.length ? h("ul", { class: "denied" },
          s.denied.map((d) => h("li", {}, h("span", { class: "mono", text: d.at.slice(5, 16).replace("T", " ") }), h("b", { text: d.user }),
            h("span", { text: `${d.action} → ${d.target}` })))) : h("p", { class: "fine", text: "Aucun refus." }))));
  } catch (e) { put(page, h("p", { class: "form-error", text: e.message })); }
}

// ------------------------------------------------------------------------ démarrage
// Respecte le réglage « réduire les animations » du système.
// matchMedia : lit une préférence du système (ici, l'option d'accessibilité « réduire les animations »).
if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) document.body.classList.add("calm");
// Démarrage : session existante -> application ; sinon écran de connexion.
if (state.token) boot(); else renderLogin();
