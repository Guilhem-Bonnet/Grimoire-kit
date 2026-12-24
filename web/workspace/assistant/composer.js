// La parole de la personne : un champ, le micro quand il existe, « Envoyer » et « Arrêter ». Un message écrit pendant une
// réponse attend la fin ; un message qui n'est pas parti revient dans le champ.

import { api } from '../api.js';
import { createVoiceInput } from '../voice.js';
import { el } from './dom.js';

export function createComposer({ session, readOnly, onActivity }) {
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

  /** Rend `text` au champ, devant ce que la personne a commencé d'écrire. */
  function giveBack(text, reason = '') {
    input.value = [text, input.value].filter(Boolean).join('\n');
    say(reason && `Ton message n’est pas parti : ${reason}`);
  }

  async function submit() {
    const text = input.value.trim();
    if (!text) return;
    const spoken = voice.dictationPending(text) ? { dictation: true, tokens: voice.dictationTokens(text) } : {};
    input.value = '';
    say('');
    try {
      if (aimed) await api.chatSend(text, { task_id: aimed.task_id, question_id: aimed.question_id }, spoken);
      else await session.say(text, spoken);
      voice.commitDictation();
      aim(null);
    } catch (error) { giveBack(text, error.message); }
    onActivity();
  }

  async function stopAnswer() {
    stop.disabled = true;
    try { await api.chatCancel(); } catch (error) { say(`Je n’ai pas pu m’arrêter : ${error.message}`); } finally { stop.disabled = false; }
  }

  function aim(question) {
    aimed = question;
    input.placeholder = question ? 'Ta réponse à cette question' : 'Par exemple : « je voudrais que… »';
    if (question) input.focus({ preventScroll: true });
  }

  function keepWaiting(queued) {
    waiting.hidden = !queued;
    if (!queued || waiting.dataset.text === queued.text) return;
    waiting.dataset.text = queued.text;
    waiting.replaceChildren(el('span', { text: `Je lis ça juste après : « ${queued.text} »` }),
      el('button', { type: 'button', class: 'as-link', text: 'Reprendre', on: { click: () => { giveBack(session.takeBack().text); input.focus(); } } }));
  }

  aim(null);
  input.addEventListener('input', onActivity);
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); submit(); }
  });
  voice.refresh();

  return {
    element,
    aim,
    typing: () => document.activeElement === input && input.value !== '',
    recording: () => voice.isRecording(),
    /** Remplit le champ sans envoyer : la personne relit et complète. */
    suggest(text) {
      input.value = text;
      input.focus();
      onActivity();
    },
    focus: () => input.focus({ preventScroll: true }),
    render(state) {
      stop.hidden = !state.thread.busy;
      send.textContent = state.thread.busy ? 'Envoyer après' : 'Envoyer';
      keepWaiting(state.queued);
      if (state.returned) {
        giveBack(state.returned.text, state.returned.reason);
        state.returned = null;
      }
    },
    /** La page est quittée : le micro se coupe. */
    release: () => voice.abort(),
  };
}
