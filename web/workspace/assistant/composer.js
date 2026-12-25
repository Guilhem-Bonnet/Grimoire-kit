// La parole de la personne : un champ, le micro quand il existe, « Envoyer » et « Arrêter ». Un message écrit pendant une
// réponse attend la fin ; un message qui n'est pas parti revient dans le champ. Rien d'écrit ne se perd en changeant de page.

import { api } from '../api.js';
import { createVoiceInput } from '../voice.js';
import { el } from './dom.js';

/** Au-delà, un envoi qui traîne se dit : le cockpit est occupé, le message n'est pas encore parti. */
const SLOW_SEND_MS = 800;

/** `onRefused()` : le message n'est pas parti, ce que la page croit savoir de l'assistant est peut-être faux. */
export function createComposer({ session, readOnly, onActivity, onRefused }) {
  let aimed = null; // la question à laquelle le prochain message répond

  const status = el('p', { class: 'as-talk-status', role: 'status' });
  const input = el('textarea', { id: 'as-input', class: 'as-input', rows: '1', enterkeyhint: 'send', autocomplete: 'off' });
  const micSlot = el('span', { class: 'as-mic' });
  const stop = el('button', { type: 'button', class: 'btn', text: 'Arrêter', hidden: true, on: { click: stopAnswer } });
  const send = el('button', { type: 'submit', class: 'btn pri', text: 'Envoyer', title: 'Entrée envoie, Maj+Entrée va à la ligne' });
  const waiting = el('p', { class: 'as-queued', hidden: true });
  const element = el('form', { class: 'as-talk', 'aria-label': 'Parler à l’assistant', on: { submit: (event) => { event.preventDefault(); submit(); } } },
    waiting,
    el('label', { class: 'sr-only', for: input.id, text: 'Ton message' }), input,
    el('div', { class: 'as-talk-row' }, status, micSlot, stop, send));

  const voice = createVoiceInput({
    api, input, slot: micSlot, readOnly, note: say, setStatus: say, onMic: { open: onActivity, close: onActivity },
  });

  function say(text) { status.textContent = text; }

  /** Change le texte du champ, et le garde : changer de page ou la recharger ne le perd pas. */
  function write(text) {
    input.value = text;
    session.notes.write('draft', text);
  }

  /** Rend `text` au champ, devant ce que la personne a commencé d'écrire. */
  function giveBack(text, reason = '') {
    write([text, input.value].filter(Boolean).join('\n'));
    say(reason && `Ton message n’est pas parti : ${reason}.`);
  }

  async function submit() {
    const text = input.value.trim();
    if (!text) return;
    const spoken = voice.dictationPending(text) ? { dictation: true, tokens: voice.dictationTokens(text) } : {};
    const answered = aimed;
    write('');
    say('');
    const slow = setTimeout(() => say('Envoi en cours…'), SLOW_SEND_MS);
    try {
      if (answered) await session.answer(text, answered, spoken);
      else await session.say(text, spoken);
      say(!answered && session.state.thread.permissions.length ? 'Pour ma demande, réponds avec ses boutons.' : '');
      voice.commitDictation();
      aim(null);
    } catch (error) {
      giveBack(text, error.message);
      if (error.code) { aim(null); onRefused(); } // un refus du cockpit, pas une coupure : la question ou l'assistant n'est plus là
    } finally { clearTimeout(slow); }
    onActivity();
  }

  async function stopAnswer() {
    stop.disabled = true;
    try { await session.chat.chatCancel(); } catch (error) { say(`Je n’ai pas pu m’arrêter : ${error.message}`); } finally { stop.disabled = false; }
  }

  function aim(question) {
    aimed = question;
    if (question) focus();
  }

  const focus = () => input.focus({ preventScroll: true });

  function hint({ permissions }) {
    if (aimed) return 'Ta réponse à cette question';
    return permissions.length ? 'Réponds avec les boutons. Ce que tu écris ici attend la suite.' : 'Par exemple : « je voudrais que… »';
  }

  function keepWaiting(queued) {
    waiting.hidden = !queued;
    if (!queued || waiting.dataset.text === queued.text) return;
    waiting.dataset.text = queued.text;
    waiting.replaceChildren(el('span', { text: `Je lis ça juste après : « ${queued.text} »` }),
      el('button', { type: 'button', class: 'as-link', text: 'Reprendre', on: { click: () => { giveBack(session.takeBack().text); focus(); } } }));
  }

  write(session.notes.read('draft'));
  input.addEventListener('input', () => { session.notes.write('draft', input.value); onActivity(); });
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); submit(); }
  });
  voice.refresh();

  return {
    element,
    aim,
    typing: () => document.activeElement === input && input.value !== '',
    recording: () => voice.isRecording(),
    /** Commence le message par `text`, sans rien envoyer ni effacer : la personne relit et complète. */
    suggest(text) {
      write(text + input.value);
      focus();
      onActivity();
    },
    focus,
    render({ thread, queued, returned }) {
      if (aimed && !thread.questions.some((asked) => asked.id === aimed.id)) {
        aim(null);
        if (input.value) say('Cette question a déjà sa réponse. Ce que tu écris ici partira comme un message.');
      }
      stop.hidden = !thread.busy;
      send.textContent = thread.busy ? 'Envoyer après' : 'Envoyer';
      input.placeholder = hint(thread);
      keepWaiting(queued);
      if (returned) {
        session.state.returned = null;
        giveBack(returned.text, returned.reason);
      }
    },
    /** La page est quittée : le micro se coupe. */
    release: () => voice.abort(),
  };
}
