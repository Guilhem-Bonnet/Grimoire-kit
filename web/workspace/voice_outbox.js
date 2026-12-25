// La voix sortante : lire un message parlé préparé par le serveur, une lecture à la fois, et retirer de la réponse la
// balise qui le porte. La synthèse n'a lieu qu'à la lecture ; le même geste la coupe. Tout texte passe par textContent.

/**
 * La réponse sans la balise parlée du tour : `<voix-JETON>…</voix-JETON>` (le message parlé se lit
 * par « Écouter »). `token` vient du serveur (`turn_started.spoken_token`) : un contenu cité ne peut
 * pas le connaître, donc rien d'autre n'est masqué. Seule la QUEUE du texte est retirée — la balise finale,
 * ou en cours de flux une balise ouverte (ou son début) qui termine le texte ; une balise suivie d'autre
 * contenu reste affichée telle quelle.
 */
export function withoutSpokenTag(text, token) {
  if (typeof token !== 'string' || !/^[0-9a-f]{8}$/.test(token)) return text;
  const open = `<voix-${token}>`;
  const close = `</voix-${token}>`;
  const at = text.lastIndexOf(open);
  if (at >= 0) {
    const rest = text.slice(at + open.length);
    const end = rest.indexOf(close);
    if (end < 0) return text.slice(0, at); // en cours de flux : la balise ouverte est la queue
    return rest.slice(end + close.length).trim() === '' ? text.slice(0, at) : text;
  }
  for (let n = Math.min(open.length - 1, text.length); n > 0; n -= 1) {
    if (text.endsWith(open.slice(0, n))) return text.slice(0, text.length - n); // début de balise en queue
  }
  return text;
}

/** Un `Audio` jouant un WAV en base64. */
function playWav(base64) {
  const audio = new window.Audio(`data:audio/wav;base64,${base64}`);
  return { audio, done: new Promise((resolve) => { audio.onended = resolve; audio.onerror = resolve; audio.onpause = resolve; audio.play().catch(resolve); }), stop: () => audio.pause() };
}

/** Le navigateur lit le texte avec sa propre voix (moteur « navigateur »). */
export function speakText(text, lang) {
  const synth = window.speechSynthesis;
  const utterance = new window.SpeechSynthesisUtterance(text);
  if (lang) utterance.lang = lang;
  return { done: new Promise((resolve) => { utterance.onend = resolve; utterance.onerror = resolve; synth.speak(utterance); }), stop: () => synth.cancel() };
}

/**
 * La lecture d'un message parlé, une seule à la fois : la page « Assistant » et l’appel passent par ici.
 * `onPlay(audio)` quand elle commence (`null` : c'est le navigateur qui parle), `onStop(id)` quand elle finit ou qu'on la coupe.
 */
export function createPlayer({ api, onPlay = () => {}, onStop = () => {} }) {
  let current = null; // { id, stop } ; `stop` manque tant que la synthèse n'a pas répondu

  function tell(observer, value) {
    try { observer(value); } catch { /* un observateur n'interrompt jamais la lecture */ }
  }

  function stop() {
    const ended = current;
    current = null;
    if (!ended || !ended.stop) return;
    ended.stop();
    tell(onStop, ended.id);
  }

  return {
    stop,
    /** L'identifiant du message en cours de lecture, ou `null`. */
    playing: () => (current && current.stop ? current.id : null),
    /** Le même, dès qu'il est demandé : sa voix se prépare peut-être encore. */
    asked: () => (current ? current.id : null),
    /** Lit le message `id` ; rend ce que le serveur en dit, ou `null` si on l'a coupé avant qu'il ne commence. */
    async play(id) {
      stop();
      const mine = { id, stop: null };
      current = mine;
      try {
        const result = await api.voiceOutboxPlay(id);
        if (current !== mine) return null;
        const sound = result.audio ? playWav(result.audio) : speakText(result.text);
        mine.stop = sound.stop;
        tell(onPlay, sound.audio || null);
        sound.done.then(() => { if (current === mine) stop(); });
        return result.message;
      } catch (error) {
        if (current === mine) current = null;
        throw error;
      }
    },
  };
}
