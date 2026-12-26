// Le message vocal entrant du chat (lot V2) : un bouton « Dicter » qui enregistre, envoie l'audio au
// serveur local, et dépose le texte reconnu dans la saisie — corrigeable avant l'envoi.
//
// Garde-fous (rien ici ne passe par un LLM, rien n'approuve une action) :
// - le micro ne s'ouvre que pendant l'enregistrement : on le coupe (pistes arrêtées, contexte fermé)
//   à l'arrêt, au plafond de durée et au moindre échec ; dans un appel, il s'ouvre aussi pendant la lecture d'une
//   réponse, sans rien garder, pour que la personne puisse la couper en parlant ;
// - echoCancellation et noiseSuppression sont demandés, en mono, à 16 kHz ;
// - la durée est plafonnée par le réglage du projet (`voice.max_record_seconds`) ;
// - voix désactivée ou moteur local absent : le bouton n'existe pas.

export const SAMPLE_RATE = 16000;

/** Ramène des échantillons flottants de `from` Hz à `to` Hz (interpolation linéaire). */
export function resample(samples, from, to = SAMPLE_RATE) {
  if (from === to || samples.length === 0) return samples;
  const length = Math.max(1, Math.floor((samples.length * to) / from));
  const out = new Float32Array(length);
  const step = from / to;
  for (let i = 0; i < length; i++) {
    const at = i * step;
    const low = Math.floor(at);
    const high = Math.min(low + 1, samples.length - 1);
    out[i] = samples[low] + (samples[high] - samples[low]) * (at - low);
  }
  return out;
}

/** Un WAV PCM 16 bits mono à partir d'échantillons flottants [-1, 1]. */
export function encodeWav(samples, rate = SAMPLE_RATE) {
  const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const text = (offset, value) => { for (let i = 0; i < value.length; i++) view.setUint8(offset + i, value.charCodeAt(i)); };
  text(0, 'RIFF');
  view.setUint32(4, 36 + samples.length * 2, true);
  text(8, 'WAVE');
  text(12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, 'data');
  view.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const clamped = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(44 + i * 2, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
  }
  return new Uint8Array(view.buffer);
}

/** Base64 d'octets, par tranches (un seul `String.fromCharCode` sur des Mo dépasse la pile). */
export function toBase64(bytes) {
  let binary = '';
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}

/** Les mots d'un texte, en minuscules, lettres et chiffres seulement. */
function words(text) {
  return String(text || '').toLowerCase().match(/[\p{L}\p{N}]+/gu) || [];
}

/**
 * Le texte qui part contient-il encore la dictée ? Faux quand il ne reste aucun mot dicté : le contenu
 * a été entièrement réécrit au clavier (ou effacé). Une correction partielle garde la mention.
 */
export function stillDictated(text, dictatedParts) {
  const kept = new Set(words(text));
  if (kept.size === 0) return false;
  return dictatedParts.some((part) => words(part).some((word) => kept.has(word)));
}

/** Au plus ce nombre de jetons de transcription par envoi (le serveur n'en lit pas davantage). */
export const MAX_DICTATION_TOKENS = 8;

/**
 * Les jetons de transcription à renvoyer avec le texte : ceux de la dictée, corrigée ou non, tant qu'elle
 * est encore dans le texte (`pending`) ; aucun une fois le texte entièrement réécrit au clavier, ni sans jeton valide.
 */
export function tokensToSend(pending, tokens) {
  if (!pending || !Array.isArray(tokens)) return [];
  return tokens.filter((token) => typeof token === 'string' && token !== '').slice(-MAX_DICTATION_TOKENS);
}

export const MIC_CONSTRAINTS = {
  audio: { channelCount: 1, sampleRate: SAMPLE_RATE, echoCancellation: true, noiseSuppression: true },
};

/**
 * Monte la saisie vocale. `input` est la zone de texte du chat ; `slot` reçoit le bouton (s'il y a lieu).
 * Retourne `dictationPending(text)` : vrai si le texte qui part contient encore une dictée (à signaler
 * à l'orchestrateur), et `commitDictation()`, à appeler après un envoi RÉUSSI seulement : un envoi
 * refusé rend le texte à la saisie avec sa mention. La dictée tombe si le texte est entièrement réécrit.
 * Rien de ceci n'approuve quoi que ce soit : une permission se confirme par un clic (lot V5).
 */
export function createVoiceInput({ api, input, slot, note, setStatus, readOnly = () => false, onMic = {}, onText = null }) {
  let config = null;
  let unknown = ''; // pourquoi le serveur n'a rien dit du vocal
  let recording = null;
  let opening = null; // le micro demandé et pas encore ouvert : { keep, done }
  let dictated = [];
  let tokens = []; // jetons de transcription du serveur, un par dictée
  let generation = 0; // monte quand les transcriptions demandées jusque-là ne sont plus voulues
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn chat-mic';
  button.textContent = 'Dicter';
  button.setAttribute('aria-pressed', 'false');
  button.hidden = true;
  slot.append(button);

  /** Le résultat d'une dictée, pour qui la pilote (le mode conversation) : le texte, `''` si rien, `null` en cas d'échec. */
  function told(text) {
    try { if (onText) onText(text); } catch { /* un observateur n'interrompt jamais la dictée */ }
  }

  function release(session) {
    // Le micro se referme ici, quoi qu'il arrive.
    try { if (onMic.close) onMic.close(); } catch { /* un observateur n'empêche jamais de couper le micro */ }
    try { session.node.disconnect(); } catch { /* déjà détaché */ }
    try { session.source.disconnect(); } catch { /* déjà détaché */ }
    for (const track of session.stream.getTracks()) track.stop();
    session.context.close().catch(() => {});
    clearTimeout(session.timer);
    clearInterval(session.ticker);
  }

  /**
   * Ouvre le micro : vrai s'il s'est ouvert, faux s'il n'a pas pu, `null` si on l'a coupé avant qu'il ne s'ouvre.
   * `keep: false` : entendre sans rien garder, jusqu'au `start()` suivant.
   */
  async function start({ keep = true } = {}) {
    if (recording) { if (keep) keepFromNow(recording); return true; }
    const mine = opening || { keep };
    if (!opening) { opening = mine; mine.done = open(mine); }
    mine.keep ||= keep;
    return mine.done;
  }

  async function open(mine) {
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function') {
      opening = null;
      note('Ce navigateur ne donne pas accès au micro.', 'error');
      return false;
    }
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia(MIC_CONSTRAINTS);
    } catch (error) {
      if (opening !== mine) return null;
      opening = null;
      note(`Micro refusé ou absent : ${error.message}`, 'error');
      return false;
    }
    if (opening !== mine) { for (const track of stream.getTracks()) track.stop(); return null; } // coupé pendant l'invite
    opening = null;
    let session;
    try { session = plug(stream); } catch (error) {
      for (const track of stream.getTracks()) track.stop(); // ouvert mais inutilisable : il ne reste pas ouvert
      note(`Micro inutilisable : ${error.message}`, 'error');
      return false;
    }
    const { context, source } = session;
    recording = session;
    // Un observateur (la mascotte) peut lire des niveaux sur CE flux, déjà ouvert ; il n'en ouvre jamais un autre.
    try { if (onMic.open) onMic.open({ context, source }); } catch { /* sans effet sur la dictée */ }
    if (mine.keep) keepFromNow(session);
    return true;
  }

  /** Branche le son du flux : ce qui arrive après `keepFromNow` s'accumule. */
  function plug(stream) {
    const Context = window.AudioContext || window.webkitAudioContext;
    const context = new Context({ sampleRate: SAMPLE_RATE });
    try {
      const source = context.createMediaStreamSource(stream);
      const node = context.createScriptProcessor(4096, 1, 1);
      const session = { stream, context, source, node, chunks: [], rate: context.sampleRate, startedAt: 0 };
      node.onaudioprocess = (event) => {
        if (session.startedAt) session.chunks.push(new Float32Array(event.inputBuffer.getChannelData(0)));
      };
      source.connect(node);
      node.connect(context.destination);
      return session;
    } catch (error) {
      context.close().catch(() => {});
      throw error;
    }
  }

  /** À partir d'ici, ce qui se dit est gardé, jusqu'à l'arrêt ou au plafond. */
  function keepFromNow(session) {
    if (session.startedAt) return;
    session.startedAt = Date.now();
    session.timer = setTimeout(() => stop(), config.max_seconds * 1000);
    session.ticker = setInterval(() => {
      const left = Math.max(0, Math.ceil(config.max_seconds - (Date.now() - session.startedAt) / 1000));
      button.textContent = `Arrêter (${left} s)`;
    }, 250);
    button.textContent = `Arrêter (${Math.ceil(config.max_seconds)} s)`;
    button.setAttribute('aria-pressed', 'true');
    setStatus('Enregistrement en cours — le micro est ouvert.');
  }

  async function stop() {
    const session = recording;
    if (!session) return;
    recording = null;
    release(session);
    button.setAttribute('aria-pressed', 'false');
    button.textContent = 'Dicter';
    const total = session.chunks.reduce((sum, chunk) => sum + chunk.length, 0);
    if (total === 0) { setStatus('Micro fermé : rien enregistré.'); told(''); return; }
    const merged = new Float32Array(total);
    let offset = 0;
    for (const chunk of session.chunks) { merged.set(chunk, offset); offset += chunk.length; }
    // Jamais plus que le plafond, même si le minuteur a pris du retard.
    const limit = Math.floor(config.max_seconds * session.rate);
    const samples = resample(merged.subarray(0, limit), session.rate);
    button.disabled = true;
    setStatus('Transcription locale…');
    const asked = generation;
    try {
      const result = await api.voiceTranscribe(toBase64(encodeWav(samples)));
      if (asked !== generation) return;
      const text = (result.text || '').trim();
      if (!text) { setStatus('Rien de reconnu : à redire, ou à taper.'); told(''); return; }
      input.value = input.value.trim() ? `${input.value.trim()} ${text}` : text;
      dictated.push(text);
      tokens.push(result.dictation_token);
      setStatus('Dictée transcrite : à relire avant d’envoyer.');
      input.focus({ preventScroll: true });
      told(text);
    } catch (error) {
      if (asked !== generation) return;
      setStatus('');
      note(`Transcription impossible : ${error.message}`, 'error');
      told(null);
    } finally {
      button.disabled = readOnly();
    }
  }

  button.addEventListener('click', () => { (recording ? stop() : start()); });
  input.addEventListener('input', () => {
    if (dictated.length && !stillDictated(input.value, dictated)) { dictated = []; tokens = []; }
  });

  /** Le bouton est là si on peut dicter, et seulement alors. */
  function placeButton() {
    const on = Boolean(config && config.available) && !readOnly();
    button.hidden = !on;
    if (!on) button.remove(); else if (!button.isConnected) slot.append(button);
  }

  return {
    /** À l'ouverture de l'onglet : demande au serveur si le vocal est disponible, sinon le bouton reste absent. Une demande
     *  restée sans réponse ne fait pas oublier la précédente : une coupure d'un instant n'enlève rien de la page. */
    async refresh() {
      try {
        config = await api.voiceConfig();
      } catch (error) {
        unknown = error.message;
      }
      placeButton();
    },
    /** Active ou désactive la voix pour la personne, dans tous ses projets ; rejette si le cockpit refuse. */
    async choose(on) {
      config = await api.voiceChoose(on, config?.setup.model); // le modèle que la page vient de nommer
      placeButton();
    },
    /** Ce que le serveur dit de la voix (`voice/config`), ou `null` s'il n'a pas répondu. */
    config: () => (readOnly() ? null : config),
    /** Vrai si le vocal est disponible (config lue) : le mode conversation n'existe que là. */
    available: () => Boolean(config && config.available && config.mode === 'voice') && !readOnly(),
    /** Le serveur a répondu sur le vocal (disponible ou non) : on peut dire pourquoi il ne l'est pas. */
    known: () => Boolean(config) && !readOnly(),
    /** Pourquoi le vocal n'est pas utilisable, en clair (`''` s'il l'est). */
    unavailableReason() {
      if (!config) return unknown || 'le serveur n’a pas répondu sur le vocal';
      return config.available ? '' : config.reason || 'le vocal est indisponible';
    },
    isRecording: () => Boolean(recording),
    /** Ouvre / ferme le micro comme le bouton « Dicter » (à la fermeture : transcription, puis `onText`). */
    start,
    stop,
    dictationPending(text = input.value) {
      return dictated.length > 0 && stillDictated(text, dictated);
    },
    /** Les jetons du serveur à envoyer avec ce texte (vide si la dictée est entièrement réécrite). */
    dictationTokens(text = input.value) {
      return tokensToSend(dictated.length > 0 && stillDictated(text, dictated), tokens);
    },
    commitDictation() {
      dictated = [];
      tokens = [];
    },
    /** Le texte d'une transcription déjà demandée ne sera ni écrit ni signalé. */
    forget() { generation += 1; },
    /** Coupe le micro sans rien transcrire, même s'il n'est pas encore ouvert (l'invite du navigateur attend). */
    abort() {
      opening = null;
      if (!recording) return;
      const session = recording;
      recording = null;
      release(session);
      button.textContent = 'Dicter';
      button.setAttribute('aria-pressed', 'false');
    },
  };
}
