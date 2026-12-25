// La logique pure du mode conversation (mascotte, vocal) : une boucle écoute → (envoi humain) → réponse → écoute.
//
// Rien ici ne touche au micro, au DOM ni au réseau : ce fichier se teste sous Node (`tests/js/conversation.test.mjs`).
// `step(model, event)` rend le nouveau modèle et les EFFETS à exécuter ; le branchement (`conversation.js`) les exécute.
//
// Règles :
// - le mode ne s'ouvre que par un geste explicite (`start`) et ne s'ouvre jamais de lui-même ;
// - l'écoute s'arrête à la fin de la parole (un silence court après avoir parlé) ; un souffle bref est ignoré ;
// - rien n'est envoyé ici : le texte dicté attend l'envoi humain (`review`), puis `sent` ouvre l'attente de la réponse ;
// - l'arrêt est immédiat à tout moment (`stop`, Échap, perte de focus de l'onglet, une permission qui attend) ;
// - un silence prolongé (rien dit à l'écoute, ou rien envoyé après la dictée) ferme le mode.
//
// L'APPEL (`start` avec `call: true`, la page « Assistant » seulement) change trois règles, pour parler sans rien cliquer :
// - le texte dicté part seul (effet `send`) après `SEND_AFTER_MS`, le temps de le lire ; « Attends » (`wait`) le retient ;
// - parler pendant la lecture la coupe ;
// - une demande d'accord ferme le micro mais garde l'appel (`ask`) : il reprend quand un clic l'a tranchée.

/**
 * Les états : `off`, `listen` (micro ouvert), `transcribe`, `review` (texte dicté, à relire et envoyer), `think`, `speak`,
 * et dans un appel `ask` (une demande attend un clic, micro fermé).
 */
export const MODES = ['off', 'listen', 'transcribe', 'review', 'think', 'speak', 'ask'];

/** Niveau (0..1, voir `sampleLevel` dans `conversation.js`) à partir duquel on tient pour de la parole. */
export const SPEECH_LEVEL = 0.08;
/** Silence qui clôt une phrase après avoir parlé. */
export const END_SILENCE_MS = 1400;
/** Une parole plus courte que cela (un bruit, un clic) n'est pas une phrase. */
export const MIN_SPEECH_MS = 300;
/** À l'écoute sans que personne ne parle : le mode se ferme. */
export const NO_SPEECH_MS = 15000;
/** Texte dicté, rien envoyé : le mode se ferme. */
export const REVIEW_MAX_MS = 60000;
/** Un tour qui ne rend jamais la main : le mode se ferme. */
export const THINK_MAX_MS = 600000;
/** Dictées vides de suite avant de fermer. */
export const EMPTY_LIMIT = 2;
/** Dans un appel, le texte dicté reste sous les yeux ce temps-là avant de partir. */
export const SEND_AFTER_MS = 3000;
/** Couper la lecture en parlant : une voix nette et qui dure, pas une toux ni ce qui reste de l'écho. */
export const CUT_IN_LEVEL = 0.16;
export const CUT_IN_MS = 400;
/** Entre deux syllabes, le niveau retombe : ce n'est pas encore se taire. */
export const CUT_IN_GAP_MS = 250;
/** Le raccourci : Alt+Maj+V. */
export const SHORTCUT_LABEL = 'Alt+Maj+V';

export function initial() {
  return { mode: 'off', since: 0, spokeAt: 0, lastVoiceAt: 0, empties: 0, pendingVoice: null, reason: '', call: false, held: false, announced: null };
}

/** Le raccourci Alt+Maj+V (sans Ctrl ni Méta), par la touche physique : indépendant de la disposition du clavier. */
export function isShortcut(event) {
  return Boolean(event) && event.altKey === true && event.shiftKey === true && !event.ctrlKey && !event.metaKey
    && (event.code === 'KeyV' || event.key === 'V' || event.key === 'v');
}

/** Pourquoi le mode s'est fermé, en clair (annoncé à la personne). */
export const REASONS = {
  stop: 'Conversation arrêtée.',
  escape: 'Conversation arrêtée (Échap).',
  focus: 'Conversation arrêtée : l’onglet a perdu le focus, le micro est fermé.',
  silence: 'Conversation fermée après un silence prolongé.',
  permission: 'Conversation arrêtée : une permission attend ton clic.',
  error: 'Conversation arrêtée : la dictée a échoué.',
  mic: 'Conversation arrêtée : le micro n’a pas pu s’ouvrir.',
  unavailable: 'Conversation arrêtée : le vocal n’est plus disponible.',
};

/** Le libellé visible de chaque état. */
export function captionFor(mode) {
  return {
    off: '', listen: 'je t’écoute', transcribe: 'transcription…', review: 'relis puis envoie', think: 'réfléchit', speak: 'parle',
  }[mode] || '';
}

/** L'action de la mascotte pendant la conversation (`null` : elle suit ses états habituels). */
export function mascotteActionFor(mode) {
  return { listen: 'ecoute', transcribe: 'reflechit', think: 'reflechit', speak: 'parle' }[mode] || null;
}

/** Dans un appel : les secondes qui restent avant que le texte dicté parte ; 0 quand rien ne va partir. */
export function secondsLeft(model, now) {
  if (model.mode !== 'review' || !model.call || model.held) return 0;
  return Math.max(1, Math.ceil((SEND_AFTER_MS - (now - model.since)) / 1000));
}

const to = (model, mode, now, extra = {}) => ({ ...model, mode, since: now, held: false, ...extra });
const closed = (model, reason) => ({ ...initial(), reason, pendingVoice: null, empties: 0, spokeAt: 0, lastVoiceAt: 0, since: model.since });
const listening = (model, now) => to(model, 'listen', now, { spokeAt: 0, lastVoiceAt: 0 });
const reading = (model, now) => to(model, 'speak', now, { spokeAt: 0, lastVoiceAt: 0 });
const holding = (model, now) => to(model, 'review', now, { held: true });

/** Une voix pendant la lecture : si elle dure, elle la coupe. La phrase commence après : un « stop », ou son écho, n'envoie rien. */
function cutIn(m, now, level) {
  if (!(level >= CUT_IN_LEVEL)) return { model: now - m.lastVoiceAt > CUT_IN_GAP_MS ? { ...m, spokeAt: 0 } : m, effects: [] };
  const voice = { spokeAt: m.spokeAt || now, lastVoiceAt: now };
  if (now - voice.spokeAt < CUT_IN_MS) return { model: { ...m, ...voice }, effects: [] };
  return { model: listening(m, now), effects: [{ do: 'hush' }, { do: 'record' }] };
}

/** Une demande attend un clic : micro fermé, lecture coupée ; son annonce (`voice`) se lit une fois, micro fermé. */
function asked(m, now, voice) {
  if (m.mode === 'review') return { model: m.held ? m : holding(m, now), effects: [] }; // le texte dicté ne part pas
  const first = m.mode !== 'ask';
  const model = first ? to(m, 'ask', now, { announced: null }) : m;
  const effects = first ? [{ do: 'abort-recording' }, { do: 'hush' }] : [];
  if (!voice || voice === model.announced) return { model, effects };
  return { model: { ...model, announced: voice }, effects: [...effects, { do: 'read', id: voice }] };
}

/**
 * Un pas de la machine. Événements : `start {now, read}`, `level {now, level}`, `tick {now}`, `transcribed {now, text}`
 * (`text` vide : rien reconnu ; `null` : échec), `sent {now}`, `voice {id}` (un message parlé est arrivé),
 * `turn-ended {now, voice}`, `play-ended {now}`, `mic {now}` (il vient de s'ouvrir), `permission`, `stop {reason}`.
 * Dans un appel : `start {now, call, into, voice}` (`into` : `listen`, `think` s'il répond déjà, `ask` si une demande attend),
 * `wait {now}` (« Attends », ou une correction au clavier), `talk {now}` (reparler pour compléter le texte retenu),
 * `unsent {now}` (l'envoi a échoué), `permission {now, voice}`, `answered {now}` (la demande est tranchée),
 * `replay {now, id}` (réécouter une réponse).
 * Effets : `{ do: 'record' | 'finish' | 'abort-recording' | 'read' | 'close' | 'send' | 'hush', id?, reason? }`.
 */
export function step(model, event) {
  const m = model;
  const now = event.now ?? 0;
  const none = { model: m, effects: [] };
  if (event.type === 'start') {
    if (m.mode !== 'off') return none;
    const into = event.into || (event.read ? 'speak' : 'listen');
    const opened = to({ ...initial(), call: event.call === true }, into, now);
    if (into === 'ask') return asked(opened, now, event.voice);
    return { model: opened, effects: { listen: [{ do: 'record' }], speak: [{ do: 'read' }] }[into] || [] };
  }
  if (m.mode === 'off') return none;
  switch (event.type) {
    case 'stop':
      return { model: closed(m, event.reason || 'stop'), effects: [{ do: 'close', reason: event.reason || 'stop' }] };
    case 'permission':
      if (m.call) return asked(m, now, event.voice);
      return { model: closed(m, 'permission'), effects: [{ do: 'close', reason: 'permission' }] };
    case 'answered':
      return m.mode === 'ask' ? { model: to(m, 'think', now), effects: [{ do: 'hush' }] } : none;
    case 'wait':
      return m.mode === 'review' && m.call ? { model: holding(m, now), effects: [] } : none;
    case 'talk':
      return m.mode === 'review' && m.call ? { model: listening(m, now), effects: [{ do: 'hush' }, { do: 'record' }] } : none;
    case 'unsent':
      return m.call && (m.mode === 'think' || m.mode === 'ask') ? { model: holding(m, now), effects: [] } : none;
    case 'replay':
      if (m.mode !== 'listen') return none;
      return { model: reading(m, now), effects: [{ do: 'abort-recording' }, { do: 'read', id: event.id }] };
    case 'mic': // le silence se compte à partir d'ici, pas pendant que le navigateur demande l'accès
      return m.mode === 'listen' ? { model: { ...m, since: now }, effects: [] } : none;
    case 'level': {
      if (m.mode === 'speak' && m.call) return cutIn(m, now, event.level);
      if (m.mode !== 'listen' || !(event.level >= SPEECH_LEVEL)) return none;
      return { model: { ...m, spokeAt: m.spokeAt || now, lastVoiceAt: now }, effects: [] };
    }
    case 'tick': {
      if (m.mode === 'listen') {
        if (m.spokeAt && now - m.lastVoiceAt >= END_SILENCE_MS) {
          if (m.lastVoiceAt - m.spokeAt < MIN_SPEECH_MS) return { model: { ...m, spokeAt: 0, lastVoiceAt: 0 }, effects: [] }; // un bruit
          return { model: to(m, 'transcribe', now), effects: [{ do: 'finish' }] };
        }
        if (!m.spokeAt && now - m.since >= NO_SPEECH_MS) return { model: closed(m, 'silence'), effects: [{ do: 'close', reason: 'silence' }] };
      } else if (m.mode === 'review' && m.call && !m.held) {
        if (now - m.since >= SEND_AFTER_MS) return { model: to({ ...m, pendingVoice: null }, 'think', now), effects: [{ do: 'send' }] };
      } else if (m.mode === 'review' && now - m.since >= REVIEW_MAX_MS) {
        return { model: closed(m, 'silence'), effects: [{ do: 'close', reason: 'silence' }] };
      } else if ((m.mode === 'think' || m.mode === 'ask') && now - m.since >= THINK_MAX_MS) {
        return { model: closed(m, 'silence'), effects: [{ do: 'close', reason: 'silence' }] };
      }
      return none;
    }
    case 'transcribed': {
      // Une demande est arrivée pendant la transcription : le texte est là, il attend la personne.
      if (m.mode === 'ask' && event.text) return { model: holding(m, now), effects: [] };
      if (m.mode !== 'transcribe' && m.mode !== 'listen') return none;
      if (event.text === null) return { model: closed(m, 'error'), effects: [{ do: 'close', reason: 'error' }] };
      // En quittant l'écoute le micro se ferme : sans cela, il garderait ce qui se dit pendant « Je réfléchis ».
      const shut = m.mode === 'listen' ? [{ do: 'abort-recording' }] : [];
      if (String(event.text).trim()) return { model: to(m, 'review', now, { empties: 0 }), effects: shut };
      const empties = m.empties + 1;
      if (empties >= EMPTY_LIMIT) return { model: closed(m, 'silence'), effects: [{ do: 'close', reason: 'silence' }] };
      return { model: listening({ ...m, empties }, now), effects: [...shut, { do: 'record' }] };
    }
    case 'sent': {
      // Un message parlé d'avant l'envoi n'est pas la réponse : on ne retient que ce qui arrive ensuite.
      if (m.mode === 'review') return { model: to({ ...m, pendingVoice: null }, 'think', now), effects: [] };
      if (m.mode === 'listen') return { model: to({ ...m, pendingVoice: null }, 'think', now), effects: [{ do: 'abort-recording' }] };
      return none;
    }
    case 'voice':
      return { model: { ...m, pendingVoice: event.id ?? null }, effects: [] };
    case 'turn-ended': {
      if (m.mode !== 'think') return none;
      const id = event.voice ?? m.pendingVoice;
      if (id !== null && id !== undefined) return { model: reading({ ...m, pendingVoice: null }, now), effects: [{ do: 'read', id }] };
      return { model: listening(m, now), effects: [{ do: 'record' }] };
    }
    case 'play-ended':
      if (m.mode !== 'speak') return none;
      return { model: listening(m, now), effects: [{ do: 'record' }] };
    default:
      return none;
  }
}
