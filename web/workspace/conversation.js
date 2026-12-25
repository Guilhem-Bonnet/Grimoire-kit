// Le mode conversation de la mascotte (chat d'un projet et Atelier) : parler sans clavier, quand le vocal est actif.
//
// Un geste explicite l'ouvre (le bouton « Converser » ou Alt+Maj+V) ; ensuite la boucle est écoute (la dictée
// existante, `voice.js`) → texte dicté dans la saisie → ENVOI PAR LA PERSONNE (clic ou Entrée : rien n'est envoyé
// ici, et une dictée ne déclenche jamais un geste de l'assistant) → réponse lue (la synthèse existante) → écoute.
// La machine d'états est pure (`conversation_logic.js`, testée sous Node) ; ce fichier l'exécute.
//
// L'appel de la page « Assistant » (`call`, voir `assistant/call.js`) est cette même boucle, avec sa propre barre et un
// envoi qui part seul après trois secondes visibles.
//
// Garde-fous :
// - le micro ne s'ouvre qu'après le geste, par la dictée existante ; un indicateur « Micro ouvert » reste visible
//   tant qu'il l'est ; rien n'est enregistré hors du mode ; ce module n'ouvre jamais de flux lui-même : son analyseur
//   de niveau se branche sur celui de la dictée (`micOpened`) ;
// - arrêt immédiat : le bouton, Échap, la perte de focus de l'onglet (onglet masqué ou fenêtre qui perd le focus), une
//   permission qui attend ; sortie automatique après un silence prolongé ;
// - états annoncés poliment (`aria-live="polite"`), tout au clavier, aucune route réseau nouvelle.

import {
  MODES, REASONS, SHORTCUT_LABEL, captionFor, initial, isShortcut, mascotteActionFor, secondsLeft, step,
} from './conversation_logic.js';

const POLL_MS = 100;
const START_GRACE_MS = 2000;
const registry = new Set();
let shortcutBound = false;
let startedAt = -1e9; // le dernier démarrage, pour ne pas confondre l'invite du micro avec une perte de focus
let asking = 0; // les micros demandés et pas encore ouverts : l'invite est peut-être à l'écran

function visible(node) {
  return node.isConnected && node.getClientRects().length > 0;
}

/** La personne est partie : le micro ne reste pas ouvert sans elle. */
function lost() {
  for (const conversation of registry) if (conversation.active()) conversation.stop('focus');
}

function bindShortcut() {
  if (shortcutBound) return;
  shortcutBound = true;
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      for (const conversation of registry) if (conversation.active()) conversation.stop('escape');
      return;
    }
    if (!isShortcut(event)) return;
    const owner = [...registry].reverse().find((conversation) => conversation.available() && visible(conversation.element));
    if (!owner) return;
    event.preventDefault();
    owner.toggle();
  });
  document.addEventListener('visibilitychange', () => { if (document.hidden) lost(); });
  // L'invite d'autorisation du micro prend le focus le temps d'y répondre : la fenêtre qui s'ouvre n'arrête pas le mode.
  window.addEventListener('blur', () => {
    if (asking) return; // `record()` revérifie le focus une fois le micro ouvert
    const early = START_GRACE_MS - (performance.now() - startedAt);
    if (early <= 0) lost();
    else setTimeout(() => { if (!asking && !document.hasFocus()) lost(); }, early); // partie pour de bon ?
  });
}

/** Ce que le chat et l'Atelier montrent du mode : un bouton, « Micro ouvert », l'état annoncé, et pourquoi le vocal manque. */
function buttonView() {
  const element = document.createElement('div');
  element.className = 'conv';
  element.setAttribute('data-role', 'conversation');
  const toggleButton = document.createElement('button');
  toggleButton.type = 'button';
  toggleButton.className = 'conv-toggle';
  toggleButton.setAttribute('data-act', 'conversation');
  toggleButton.setAttribute('aria-pressed', 'false');
  toggleButton.setAttribute('aria-keyshortcuts', 'Alt+Shift+V');
  toggleButton.title = `Mode conversation : parler sans clavier (${SHORTCUT_LABEL}). Échap arrête.`;
  toggleButton.textContent = 'Converser';
  const mic = document.createElement('span');
  mic.className = 'conv-mic';
  mic.setAttribute('data-role', 'conversation-mic');
  mic.textContent = 'Micro ouvert';
  mic.hidden = true;
  const status = document.createElement('span');
  status.className = 'conv-status';
  status.setAttribute('aria-live', 'polite');
  status.setAttribute('data-role', 'conversation-status');
  // Vocal indisponible : le bouton reste, désactivé (`aria-disabled`, donc atteignable au clavier), avec la raison et le geste.
  const note = document.createElement('span');
  note.className = 'conv-note';
  note.id = `conv-note-${Math.random().toString(36).slice(2, 8)}`;
  note.setAttribute('data-role', 'conversation-note');
  note.hidden = true;
  element.append(toggleButton, mic, status, note);
  return {
    element,
    toggleButton,
    show({ mode, micOpen, reason, missing }) {
      const on = mode !== 'off';
      toggleButton.setAttribute('aria-pressed', String(on));
      toggleButton.textContent = on ? 'Arrêter la conversation' : 'Converser';
      element.dataset.mode = mode;
      mic.hidden = !micOpen;
      const text = on ? captionFor(mode) : REASONS[reason] || '';
      if (status.textContent !== text) status.textContent = text;
      toggleButton.setAttribute('aria-disabled', String(Boolean(missing)));
      if (missing) toggleButton.setAttribute('aria-describedby', note.id);
      else toggleButton.removeAttribute('aria-describedby');
      note.hidden = !missing;
      note.textContent = missing ? `Vocal indisponible : ${missing}. `
        + 'Pour l’activer : interaction.mode: voice dans project-context.yaml, puis installer le moteur '
        + '(pip install \'grimoire-kit[voice]\').' : '';
    },
  };
}

/**
 * `recorder` : la dictée existante (`start()` rend faux si le micro n'a pas pu s'ouvrir, `stop()` transcrit, `abort()` coupe
 * sans transcrire, `isRecording()`, `available()`). `read(id)` lit la réponse et rend vrai si la lecture a démarré (la fin est
 * rapportée par `event({ type: 'play-ended' })`) ; `stopReading()` la coupe. `firstRead()` : vrai si le mode doit d'abord
 * lire quelque chose (la question de l'assistant de l'Atelier). `onMode(mode, action)` : l'état, et l'action de la mascotte.
 *
 * `call` : un appel, à la place du bouton. `call.element` est l'endroit où il se voit (le raccourci ne l'ouvre que là),
 * `call.show(state)` le dessine, `call.begin()` dit où il commence (`into` et `voice` de `start`), `call.send()` envoie le
 * texte dicté.
 */
export function createConversation({
  recorder, read, stopReading = () => {}, firstRead = () => false, onMode = () => {}, onClose = () => {},
  unavailableReason = () => '', call = null,
}) {
  const view = call || buttonView();
  let model = initial();
  let missing = ''; // pourquoi le vocal manque ici ; vide s'il est là
  let micOpen = false;
  let analyser = null;
  let samples = null;
  let timer = 0;
  let destroyed = false;
  let shown = '';
  const api = {};

  /** Redessine quand quelque chose de visible a changé : l'état, le micro, ou une seconde du compte à rebours. */
  function paint() {
    const { mode, held, reason, empties } = model;
    const state = { mode, held, reason, micOpen, missing, again: empties > 0, left: secondsLeft(model, performance.now()) };
    const key = JSON.stringify(state);
    if (key === shown) return;
    shown = key;
    view.show(state);
  }

  function sampleLevel() {
    if (!analyser) return 0;
    analyser.getFloatTimeDomainData(samples);
    let sum = 0;
    for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
    return Math.min(1, Math.sqrt(sum / samples.length) * 5);
  }

  /** Ouvre le micro ; tant que le navigateur en demande l'accès, perdre le focus n'est pas partir. */
  async function openMic(options) {
    asking += 1;
    try { return await recorder.start(options); } finally { asking -= 1; }
  }

  /** Écoute la personne. Si le focus n'est pas revenu une fois le micro ouvert, c'est qu'elle est ailleurs. */
  async function record() {
    const opened = await openMic();
    if (opened === false) api.event({ type: 'stop', reason: 'mic' }); // `null` : coupé entre-temps
    else setTimeout(() => { if (!document.hasFocus()) lost(); }, 1000);
  }

  async function run(effects) {
    for (const effect of effects) {
      if (effect.do === 'record') {
        await record();
      } else if (effect.do === 'send') {
        call.send();
      } else if (effect.do === 'hush') {
        stopReading();
      } else if (effect.do === 'finish') {
        recorder.stop();
      } else if (effect.do === 'abort-recording') {
        recorder.abort();
      } else if (effect.do === 'read') {
        let started = false;
        try { started = Boolean(await read(effect.id)); } catch { started = false; }
        if (!started) api.event({ type: 'play-ended' });
      } else if (effect.do === 'close') {
        clearInterval(timer);
        timer = 0;
        recorder.abort();
        stopReading();
        try { onClose(effect.reason); } catch { /* sans effet sur l'arrêt */ }
      }
    }
  }

  api.event = (event) => {
    if (destroyed) return;
    const out = step(model, { now: performance.now(), ...event });
    const before = model.mode;
    model = out.model;
    paint();
    if (model.mode !== before) {
      try { onMode(model.mode, mascotteActionFor(model.mode)); } catch { /* l'affichage n'arrête pas la boucle */ }
    }
    run(out.effects);
  };

  api.element = view.element;
  api.active = () => model.mode !== 'off';
  api.mode = () => model.mode;
  api.available = () => Boolean(recorder.available());
  api.start = () => {
    if (api.active() || !api.available()) return;
    for (const other of registry) if (other !== api && other.active()) other.stop('stop'); // un seul micro à la fois
    startedAt = performance.now();
    api.event({ type: 'start', ...(call ? { call: true, ...call.begin() } : { read: Boolean(firstRead()) }) });
    clearInterval(timer);
    timer = setInterval(() => {
      // Avant le reste : derrière une fenêtre ni « Attends » ni le compte à rebours ne se voient, rien ne doit partir.
      if (call && document.querySelector('dialog[open]')) { api.stop('dialog'); return; }
      if (micOpen) api.event({ type: 'level', level: sampleLevel() });
      api.event({ type: 'tick' });
    }, POLL_MS);
  };
  api.stop = (reason = 'stop') => { if (api.active()) api.event({ type: 'stop', reason }); };
  api.toggle = () => (api.active() ? api.stop('stop') : api.start());
  /** Pendant une lecture : entendre la personne sans rien garder, pour qu'elle puisse la couper en parlant. */
  api.overhear = () => openMic({ keep: false });
  /** À appeler par l'hôte : la dictée vient de rendre son texte (`''` rien, `null` échec). */
  api.text = (text) => api.event({ type: 'transcribed', text });
  /** Le micro de la dictée vient de s'ouvrir : un analyseur de niveau se branche sur CE flux (jamais un autre). */
  api.micOpened = ({ context, source }) => {
    micOpen = true;
    paint();
    api.event({ type: 'mic' });
    try {
      analyser = context.createAnalyser();
      analyser.fftSize = 1024;
      source.connect(analyser);
      samples = new Float32Array(analyser.fftSize);
    } catch { analyser = null; }
  };
  api.micClosed = () => {
    micOpen = false;
    paint();
    if (analyser) { try { analyser.disconnect(); } catch { /* déjà détaché */ } }
    analyser = null;
  };
  /** Relit si le vocal est disponible : sans lui, le bouton reste, désactivé, avec la raison, et un mode ouvert se ferme. */
  api.sync = () => {
    missing = api.available() ? '' : unavailableReason() || 'raison inconnue';
    paint();
    if (missing && api.active()) api.stop('unavailable');
  };
  api.destroy = () => {
    api.stop('stop');
    destroyed = true;
    clearInterval(timer);
    registry.delete(api);
  };
  api.modes = MODES;

  if (!call) view.toggleButton.addEventListener('click', () => { if (api.available() || api.active()) api.toggle(); });
  registry.add(api);
  bindShortcut();
  return api;
}
