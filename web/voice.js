// MediMaint AI : voix et avatar.
//  - Recorder : enregistre le micro et s'arrête tout seul quand l'utilisateur se tait (détection de silence).
//  - speak()  : lit un texte à voix haute avec une voix française du système (synthèse locale, gratuite).
//  - Avatar   : « Maïa », personnage SVG dont la bouche est un tracé d'ECG ; quatre états :
//               repos, écoute, réflexion, parole.
// La transcription (voix -> texte) est faite par le serveur (/voice/transcribe, Whisper chez Groq).
// ============================================================================================
// NOTIONS UTILES POUR CE FICHIER
//   - « export » : rend une fonction/classe utilisable depuis un autre fichier (app.js l'importe).
//   - Promise (promesse) : objet qui représente un résultat futur ; « await » attend ce résultat.
//   - MediaRecorder : enregistreur audio intégré au navigateur. getUserMedia : demande l'accès au micro
//     (le navigateur affiche une autorisation la première fois).
//   - Web Audio (AudioContext, AnalyserNode) : analyse du son en direct, ici pour mesurer le volume.
//   - speechSynthesis : synthèse vocale intégrée au navigateur et au système (voix Windows) : gratuite, locale,
//     aucune donnée envoyée à un service externe pour la lecture.
//   - requestAnimationFrame : exécute une fonction à la prochaine image affichée (~60 fois par seconde).
// ============================================================================================

// ------------------------------------------------------------------ prise en charge
// Le mode vocal a besoin de trois API du navigateur : accès au micro, enregistrement, synthèse vocale.
// Edge et Chrome les ont toutes ; sinon l'interface masque les boutons vocaux.
export const canRecord = Boolean(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
export const canSpeak = "speechSynthesis" in window;

// ------------------------------------------------------------------ enregistrement
// Boolean(...) convertit en vrai/faux ; « ?. » évite une erreur si mediaDevices n'existe pas.
// Seuils de la détection de parole, sur le niveau sonore moyen (RMS, entre 0 et 1).
const SPEECH_LEVEL = 0.035;     // au-dessus : l'utilisateur parle
const SILENCE_MS = 1400;        // silence après avoir parlé : fin de la question
const NO_SPEECH_MS = 7000;      // personne ne parle au début : on abandonne
const MAX_MS = 45000;           // une question ne dépasse pas 45 s

export class Recorder {
  // onLevel(niveau) est appelé environ 60 fois par seconde : il anime l'avatar pendant l'écoute.
  constructor({ onLevel = () => {} } = {}) {
    this.onLevel = onLevel;
    // Classe = modèle d'objet ; « new Recorder() » crée un enregistreur, « this » désigne cet objet.
    this.active = false;
  }

  // Démarre l'enregistrement ; la promesse renvoie le fichier audio (Blob), ou null si rien n'a été dit.
  async record() {
    // echoCancellation : évite que la voix de Maïa (haut-parleurs) soit réenregistrée par le micro.
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    // Format préféré : webm/Opus (compact). Les navigateurs qui ne l'ont pas choisissent eux-mêmes.
    const type = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/webm"].find((t) => MediaRecorder.isTypeSupported(t));
    const recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
    const chunks = [];
    recorder.addEventListener("dataavailable", (e) => { if (e.data.size) chunks.push(e.data); });

    // Analyseur Web Audio : mesure en continu le volume du micro, sans rien envoyer nulle part.
    // Blob = morceau de données binaires (ici l'audio) que l'on peut envoyer au serveur dans un FormData.
    const context = new AudioContext();
    const analyser = context.createAnalyser();
    analyser.fftSize = 1024;
    context.createMediaStreamSource(stream).connect(analyser);
    const samples = new Float32Array(analyser.fftSize);

    this.active = true;
    // fftSize : taille de la fenêtre d'analyse (nombre d'échantillons sonores lus à chaque mesure).
    const started = performance.now();
    let spoke = false, lastVoice = started;

    return new Promise((resolve) => {
      // Fin commune : coupe le micro (le voyant du navigateur s'éteint) et rend le résultat.
      const finish = () => {
        this.active = false;
        stream.getTracks().forEach((t) => t.stop());
        // new Promise((resolve) => ...) : on appellera resolve(résultat) quand l'enregistrement sera terminé.
        context.close();
        this.onLevel(0);
      };
      recorder.addEventListener("stop", () => {
        finish();
        resolve(spoke && chunks.length ? new Blob(chunks, { type: recorder.mimeType || "audio/webm" }) : null);
      });
      // stop() peut aussi être appelé de l'extérieur (bouton « Terminer »).
      this.stop = () => { if (recorder.state === "recording") recorder.stop(); };

      const tick = () => {
        if (recorder.state !== "recording") return;
        // Niveau RMS = racine de la moyenne des carrés des échantillons : le « volume » perçu.
        analyser.getFloatTimeDomainData(samples);
        let sum = 0;
        for (const v of samples) sum += v * v;
        const level = Math.sqrt(sum / samples.length);
        this.onLevel(Math.min(1, level * 8));
        const now = performance.now();
        if (level > SPEECH_LEVEL) { spoke = true; lastVoice = now; }
        // Trois raisons d'arrêter : silence après la parole, aucune parole, durée maximale.
        if ((spoke && now - lastVoice > SILENCE_MS) || (!spoke && now - started > NO_SPEECH_MS) || now - started > MAX_MS) {
          recorder.stop();
          return;
        }
        requestAnimationFrame(tick);        // prochaine mesure à la prochaine image affichée
      };
      recorder.start(250);                  // un morceau toutes les 250 ms : rien n'est perdu si on arrête tôt
      requestAnimationFrame(tick);
    });
  }
}

// ------------------------------------------------------------------ synthèse vocale
// Choisit la meilleure voix française disponible : voix « naturelles » d'Edge, puis voix Windows (Hortense, Denise...).
function frenchVoice() {
  const voices = speechSynthesis.getVoices().filter((v) => v.lang?.toLowerCase().startsWith("fr"));
  // Score de chaque voix : +2 si elle est « naturelle/neurale », +1 si elle est en français de France.
  const score = (v) => (/natural|neural|online/i.test(v.name) ? 2 : 0) + (v.lang === "fr-FR" ? 1 : 0);
  return voices.sort((a, b) => score(b) - score(a))[0] || null;
}
// Les voix sont chargées de façon asynchrone par le navigateur : on les demande une première fois dès le chargement.
if (canSpeak) speechSynthesis.getVoices();

// Découpe en phrases de moins de 220 caractères : certains navigateurs coupent les énoncés trop longs.
function sentences(text) {
  // Expression régulière : morceaux de texte qui se terminent par une ponctuation forte.
  const parts = text.replace(/\s+/g, " ").match(/[^.!?;:]+[.!?;:]?/g) || [];
  const out = [];
  for (const p of parts) {
    const s = p.trim();
    if (!s) continue;
    if (out.length && (out[out.length - 1] + " " + s).length < 220) out[out.length - 1] += " " + s;
    else out.push(s);
  }
  return out;
}

// Numéro de la lecture en cours. stopSpeaking() l'incrémente : une lecture dont le numéro a changé s'arrête
// au lieu d'enchaîner sa phrase suivante (speechSynthesis.cancel() n'arrête que la phrase en cours).
let generation = 0;

// Lit le texte ; les rappels animent l'avatar. Renvoie une promesse résolue à la fin (ou à l'interruption).
export function speak(text, { onStart = () => {}, onWord = () => {}, onEnd = () => {} } = {}) {
  stopSpeaking();
  const mine = generation;              // numéro de CETTE lecture
  return new Promise((resolve) => {
    const queue = sentences(text);
    if (!canSpeak || !queue.length) { onEnd(); resolve(); return; }
    const voice = frenchVoice();
    let first = true;
    const next = () => {
      const s = queue.shift();
      // Fin du texte, ou lecture interrompue entre-temps (bouton Arrêter, Échap, nouvelle question).
      if (!s || mine !== generation) { onEnd(); resolve(); return; }
      // SpeechSynthesisUtterance : un « énoncé » à prononcer (texte + voix + vitesse) ; on les enchaîne un par un.
      const u = new SpeechSynthesisUtterance(s);
      u.lang = "fr-FR";
      if (voice) u.voice = voice;
      u.rate = 1.03;                      // légèrement plus rapide que la normale, sans perdre en clarté
      u.onstart = () => { if (first) { first = false; onStart(); } };
      u.onboundary = (e) => { if (e.name === "word" || e.name === undefined) onWord(); };   // un mot prononcé
      // À la fin d'une phrase, on lance la suivante (next) : la lecture avance ainsi phrase par phrase.
      u.onend = next;
      u.onerror = next;                   // une phrase illisible ne bloque pas la suite
      speechSynthesis.speak(u);
    };
    next();
  });
}

// Arrête immédiatement toute lecture : la phrase en cours (cancel) et les suivantes (changement de numéro).
export function stopSpeaking() {
  generation += 1;
  if (canSpeak) speechSynthesis.cancel();
}

// Vrai pendant qu'une phrase est prononcée.
export function isSpeaking() { return canSpeak && speechSynthesis.speaking; }

// Version « parlée » d'une réponse : sans mise en forme, sans identifiants techniques, avec les sources en clair.
// docLabel(id) donne le titre lisible d'un document (fourni par app.js).
export function spokenText(result, docLabel) {
  const r = result.response;
  const clean = (t) => String(t || "")
    .replace(/\*\*/g, "")                       // gras Markdown
    .replace(/^\s*[-•]\s+/gm, "")               // puces
    .replace(/^\s*(\d+)[.)]\s+/gm, "$1 : ")     // « 1. Vérifier » -> « 1 : Vérifier »
    .replace(/\b[a-z]+_[a-z0-9_]+\b/g, "")      // identifiants internes éventuels (section_3_6...)
    .replace(/\s+/g, " ").trim();
  const parts = [clean(r.answer)];
  if (r.clarification_question) parts.push(clean(r.clarification_question));
  if (r.status === "answered" && r.citations.length) {
    // Deux sources au plus à l'oral ; toutes restent cliquables à l'écran.
    // new Map(...) indexée par document : une seule mention par document, même s'il est cité plusieurs fois.
    const named = [...new Map(r.citations.map((c) => [c.document_id, c])).values()].slice(0, 2)
      .map((c) => `${docLabel(c.document_id)}, page ${c.page}`);
    parts.push(`Sources : ${named.join(", et ")}.`);
  }
  if (r.proposed_action) {
    // Choix de sécurité : un ticket ne s'approuve jamais à la voix (un « oui » mal compris créerait un ticket).
    parts.push("J'ai préparé un bon de travail. Vérifiez-le à l'écran, puis approuvez-le ou rejetez-le.");
  }
  return parts.filter(Boolean).join(" ");
}

// ------------------------------------------------------------------ avatar
// Dessin SVG statique (aucune donnée reçue n'y est insérée). Les classes CSS du conteneur choisissent l'état ;
// les variables --level (volume du micro) et --amp (amplitude de la bouche) sont modifiées par le code.
const AVATAR_SVG = `
<svg viewBox="0 0 240 240" role="img" aria-label="Maïa, l'assistante vocale de MediMaint">
  <circle class="halo h1" cx="120" cy="120" r="104"/>
  <circle class="halo h2" cx="120" cy="120" r="104"/>
  <g class="body">
    <path class="shoulders" d="M52 236c6-38 34-58 68-58s62 20 68 58"/>
    <path class="collar" d="M98 182l22 22 22-22"/>
    <g class="head">
      <rect class="face" x="58" y="40" width="124" height="132" rx="56"/>
      <path class="hair" d="M60 96c0-40 26-60 60-60s60 20 60 60c-10-22-34-34-60-34S70 74 60 96z"/>
      <path class="earpiece" d="M58 104h-8a6 6 0 0 0-6 6v20a6 6 0 0 0 6 6h8"/>
      <path class="mic-arm" d="M48 136c0 18 10 28 30 30"/><circle class="mic-dot" cx="80" cy="166" r="4"/>
      <path class="earpiece" d="M182 104h8a6 6 0 0 1 6 6v20a6 6 0 0 1-6 6h-8"/>
      <rect class="visor" x="74" y="88" width="92" height="34" rx="17"/>
      <g class="eyes"><ellipse class="eye" cx="100" cy="105" rx="7" ry="8"/><ellipse class="eye" cx="140" cy="105" rx="7" ry="8"/></g>
      <path class="mouth" d="M88 146h16l5-8 7 16 6-12 4 4h26"/>
      <circle class="cheek" cx="84" cy="134" r="6"/><circle class="cheek" cx="156" cy="134" r="6"/>
    </g>
    <path class="badge-cross" d="M134 210h12M140 204v12"/>
  </g>
</svg>`;

// L'avatar n'est qu'un dessin SVG ; ses animations (clignement, halos, bouche) sont décrites dans styles.css.
export class Avatar {
  constructor() {
    this.node = document.createElement("div");
    this.node.className = "avatar-stage idle";
    this.node.innerHTML = AVATAR_SVG;
    this.decay = null;
  }

  // État courant : "idle" (repos), "listening" (écoute), "thinking" (réflexion), "speaking" (parole).
  set(state) {
    this.node.classList.remove("idle", "listening", "thinking", "speaking");
    this.node.classList.add(state);
    if (state !== "listening") this.level(0);
  }

  // Volume du micro (0 à 1) : les halos grandissent quand l'utilisateur parle.
  level(v) { this.node.style.setProperty("--level", v.toFixed(3)); }

  // Un mot prononcé : la bouche-ECG s'ouvre puis retombe doucement, comme un battement.
  word() {
    this.node.style.setProperty("--amp", (0.6 + Math.random() * 0.6).toFixed(2));
    clearTimeout(this.decay);
    this.decay = setTimeout(() => this.node.style.setProperty("--amp", "0.15"), 160);
  }
}
