// L'appel : parler au lieu d'écrire. Le mode conversation du cockpit (`conversation.js`) tient la boucle, écouter, envoyer,
// lire la réponse, réécouter, avec la dictée du champ. Ici, ce que le fil lui apprend : il répond, il a fini, il attend un
// clic. Toute lecture à voix haute passe aussi par ici, pendant un appel ou non : une seule voix à la fois.

import { api } from '../api.js';
import { createConversation } from '../conversation.js';
import { createPlayer } from '../voice_outbox.js';
import { firstAsk, lastExchange } from './thread.js';

/**
 * `voice` : la dictée du champ ; `place` : le cadre où l'appel se voit ; `send()` envoie le champ ; `onChange()` : redessiner ;
 * `onEnd(reason)` : l'appel est fini ; `onTrouble(text)` : une lecture n'a pas marché (vide : tout va bien).
 */
export function createCall({ session, voice, place, send, onChange, onEnd, onTrouble }) {
  let line = { mode: 'off', held: false, left: 0, again: false, micOpen: false }; // ce que l'appel montre
  let kept = new Set(); // les messages qu'il a gardés : il les oublie quand le cockpit redémarre
  let told = null; // le dernier échange dit à voix haute : il ne se redit pas tout seul
  let sentAfter = null; // combien d'échanges avant le message qui vient de partir, jusqu'à ce que le fil le reprenne

  const player = createPlayer({ api, onPlay, onStop() { conversation.event({ type: 'play-ended' }); onChange(); } });
  const conversation = createConversation({
    recorder: voice, read, stopReading: hush, onClose: onEnd,
    call: { element: place, show(state) { line = state; onChange(); }, begin, send },
  });
  const unsubscribe = session.subscribe(({ thread }) => follow(thread));

  /** `message` si le serveur peut encore le dire à voix haute, `null` sinon. */
  function sayable(message) {
    return message && voice.known() && (message.lived || kept.has(message.id)) ? message : null;
  }

  const idOf = (message) => (sayable(message) ? message.id : null);

  /** Pendant qu'il parle dans un appel, la personne peut le couper en parlant. */
  function onPlay(sound) {
    // Pas quand c'est la voix du navigateur (`sound` vide) : son écho n'est pas annulé, il se couperait lui-même.
    if (sound && line.mode === 'speak') conversation.overhear();
    onChange();
  }

  /** Coupe la lecture, même si sa voix se prépare encore. */
  function hush() { player.stop(); onChange(); }

  /** Dit le message `id` à voix haute ; vrai si la lecture a commencé. */
  async function read(id) {
    const reading = player.play(id);
    onTrouble(''); // la page se redessine : la voix se prépare
    try { return Boolean(await reading); } catch (error) {
      onTrouble(`Je n’ai pas pu parler à voix haute : ${error.message}`);
      return false;
    }
  }

  /** Où l'appel commence : on écoute la personne, sauf si l'assistant répond déjà ou attend un clic. */
  function begin() {
    const { thread, queued } = session.state;
    player.stop();
    voice.forget(); // une transcription demandée avant cet appel ne s'y invite pas
    told = thread.busy ? null : lastExchange(thread);
    sentAfter = queued ? thread.exchanges.length : null;
    const asked = firstAsk(thread);
    if (asked) return { into: 'ask', voice: idOf(asked.voice) };
    return { into: thread.busy ? 'think' : 'listen' };
  }

  /** Ce qui se lit a quitté l'écran (demande tranchée, autre message envoyé) : sans la barre d'appel, rien ne le couperait. */
  function hushIfGone(thread) {
    if (!player.asked() || line.mode === 'speak') return;
    const said = [firstAsk(thread), thread.busy ? null : lastExchange(thread)];
    if (!said.some((one) => one && one.voice && one.voice.id === player.asked())) player.stop();
  }

  /** Ce que le fil apprend à l'appel : une demande attend un clic, elle est tranchée, ou la réponse est finie. */
  function follow(thread) {
    if (thread.exchanges.length !== sentAfter) sentAfter = null;
    hushIfGone(thread);
    const asked = firstAsk(thread);
    if (asked) { conversation.event({ type: 'permission', voice: idOf(asked.voice) }); return; }
    conversation.event({ type: 'answered' });
    if (line.mode !== 'think' || thread.busy || sentAfter !== null) return;
    const exchange = lastExchange(thread);
    const toTell = exchange && exchange !== told && exchange.stop !== 'cancelled'; // arrêté par la personne, il se tait
    const voiced = toTell ? idOf(exchange.voice) : null;
    told = exchange;
    conversation.event({ type: 'turn-ended', voice: voiced });
  }

  return {
    /** Où en est l'appel : `mode` (`off` hors appel), `held`, `left`, `again` et `micOpen` (voir `conversation_logic.js`). */
    line: () => line,
    /** Peut-on parler tout de suite ? */
    available: () => voice.available(),
    /**
     * « Parler » a-t-il sa place ? Oui dès que le serveur sait dire si on peut, même s'il manque encore quelque chose : le clic
     * mène à la suite. Non si la personne a désactivé la voix, ni pour compléter un texte devant une demande, qui se tranche d'un clic.
     */
    offered: () => Boolean(voice.config()) && voice.config().setup.chosen !== false && !(line.held && firstAsk(session.state.thread)),
    /** Ce que le serveur dit de la voix (`voice/config`) ; `null` tant qu'on ne le sait pas. */
    voice: () => voice.config(),
    /** Active ou désactive la voix ; rejette si le cockpit refuse. */
    async choose(on) {
      await voice.choose(on);
      onChange();
    },
    async refresh() {
      const [box] = await Promise.all([api.voiceOutbox().catch(() => ({})), voice.refresh()]);
      kept = new Set((box.messages || []).map(({ id }) => id));
      onChange();
    },

    talk() { if (line.held) conversation.event({ type: 'talk' }); else conversation.start(); },
    hold: () => conversation.event({ type: 'wait' }),
    /** Coupe la lecture : c'est à la personne, même si la voix n'était pas encore prête. */
    cut() { player.stop(); conversation.event({ type: 'play-ended' }); },
    hangUp: () => conversation.stop('stop'),

    sayable,
    /** L'identifiant du message qui se lit, ou `null` ; `asked` : le même, dès qu'il est demandé. */
    reading: player.playing,
    asked: player.asked,
    /** « Écouter » : lit `message`, ou le coupe. Ce qui allait partir attend, et une dictée en cours se termine. */
    listen(message) {
      if (player.asked() === message.id) { hush(); return; }
      conversation.event({ type: 'wait' });
      if (line.mode === 'listen') { conversation.event({ type: 'replay', id: message.id }); return; }
      voice.stop();
      read(message.id);
    },

    // Ce que la saisie raconte : le micro, le texte reconnu, le message qui part ou qui revient.
    micOpened(mic) {
      if (line.mode === 'off') player.stop(); // « Dicter » pendant une lecture : une seule voix à la fois
      conversation.micOpened(mic);
    },
    micClosed: conversation.micClosed,
    heard: conversation.text,
    sent() { sentAfter = session.state.thread.exchanges.length; conversation.event({ type: 'sent' }); },
    unsent() { sentAfter = null; conversation.event({ type: 'unsent' }); },

    release() {
      unsubscribe();
      conversation.destroy();
      player.stop();
      voice.abort();
    },
  };
}
