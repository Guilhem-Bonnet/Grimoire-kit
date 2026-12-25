// La parole de la personne : un champ, le micro quand il existe, « Envoyer » et « Arrêter ». Un message écrit pendant une
// réponse attend la fin. Le champ montre ce que la session garde : son message, ou sa réponse à une question, qui se nomme.

import { api } from '../api.js';
import { createVoiceInput } from '../voice.js';
import { el, fillWhenNew } from './dom.js';

/** Au-delà, un envoi qui traîne se dit : le cockpit est occupé, le message n'est pas encore parti. */
const SLOW_SEND_MS = 800;

/**
 * `onRefused()` : le cockpit a refusé le message, ce que la page croit savoir de l'assistant est peut-être faux.
 * `toConfirm(question, text, send)` : cette question engage la personne, elle relit sa réponse avant qu'elle ne parte.
 */
export function createComposer({ session, readOnly, onActivity, onRefused, toConfirm }) {
  const { state } = session;

  const status = el('p', { class: 'as-talk-status', role: 'status' });
  const input = el('textarea', { id: 'as-input', class: 'as-input', rows: '1', enterkeyhint: 'send', autocomplete: 'off' });
  const micSlot = el('span', { class: 'as-mic' });
  const stop = el('button', { type: 'button', class: 'btn', text: 'Arrêter', hidden: true, on: { click: stopAnswer } });
  const send = el('button', { type: 'submit', class: 'btn pri', text: 'Envoyer', title: 'Entrée envoie, Maj+Entrée va à la ligne' });
  const waiting = el('p', { class: 'as-beside as-queued', hidden: true });
  const target = el('p', { class: 'as-beside as-target', id: 'as-target', hidden: true });
  const element = el('form', { class: 'as-talk', 'aria-label': 'Parler à l’assistant', on: { submit: (event) => { event.preventDefault(); submit(); } } },
    waiting, target,
    el('label', { class: 'sr-only', for: input.id, text: 'Ton message' }), input,
    el('div', { class: 'as-talk-row' }, status, micSlot, stop, send));

  const voice = createVoiceInput({
    api, input, slot: micSlot, readOnly, note: say, setStatus: say, onMic: { open: onActivity, close: onActivity },
    onText: () => session.write(input.value),
  });

  function say(text) { status.textContent = text; }

  function submit() {
    const text = input.value.trim();
    if (!text) return;
    const spoken = voice.dictationPending(text) ? { dictation: true, tokens: voice.dictationTokens(text) } : {};
    if (!state.reply) {
      session.write('');
      post(() => session.say(text, spoken)).catch(() => {}); // la session a déjà rendu le message, avec la raison
      return;
    }
    const { question } = state.reply;
    const answer = () => post(() => session.answerInWords(text, question, spoken));
    if (question.reserved) toConfirm(question, text, answer);
    else answer().catch(() => {});
  }

  /** Un envoi : s'il traîne, la page le dit. */
  async function post(sent) {
    say('');
    const slow = setTimeout(() => say('Envoi en cours…'), SLOW_SEND_MS);
    const done = sent();
    onActivity(); // le champ est de nouveau à elle
    try {
      await done;
      say(state.queued && state.thread.permissions.length ? 'Pour ma demande, réponds avec ses boutons.' : '');
      voice.commitDictation();
    } catch (error) {
      say('');
      if (error.code) onRefused(); // un refus du cockpit, pas une coupure
      throw error;
    } finally {
      clearTimeout(slow);
      onActivity();
    }
  }

  async function stopAnswer() {
    stop.disabled = true;
    try { await session.stop(); } catch (error) { say(`Je n’ai pas pu m’arrêter : ${error.message}`); } finally { stop.disabled = false; }
  }

  const focus = () => input.focus({ preventScroll: true });

  /** Un geste qui change ce que le champ contient : il se voit aussitôt, et la personne peut écrire. */
  function act(change) {
    change();
    onActivity();
    focus();
  }

  /** Une ligne au-dessus du champ, et de quoi y revenir. */
  function beside(line, text, name, click) {
    line.hidden = !text;
    fillWhenNew(line, text, () => (text ? [el('span', { text }), el('button', { type: 'button', class: 'as-link', text: name, on: { click } })] : []));
  }

  function hint({ permissions }) {
    if (state.reply) return 'Ta réponse à cette question';
    return permissions.length ? 'Réponds avec les boutons. Ce que tu écris ici attend la suite.' : 'Par exemple : « je voudrais que… »';
  }

  input.addEventListener('input', () => { session.write(input.value); onActivity(); });
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); submit(); }
  });
  voice.refresh();

  return {
    element,
    /** La personne préfère répondre à `question` avec ses mots. */
    aim: (question) => act(() => session.replyTo(question)),
    typing: () => document.activeElement === input && input.value !== '',
    recording: () => voice.isRecording(),
    /** Commence le message par `text`, sans rien envoyer ni effacer : la personne relit et complète. */
    suggest: (text) => act(() => session.write(text + input.value)),
    focus,
    render({ thread, draft, reply, queued, unsent }) {
      const text = reply ? reply.text : draft;
      if (input.value !== text) input.value = text;
      input.placeholder = hint(thread);
      if (reply) input.setAttribute('aria-describedby', target.id);
      else input.removeAttribute('aria-describedby');
      beside(target, reply && `Tu réponds à : « ${reply.question.text} »`, 'Annuler', () => act(session.leaveReply));
      beside(waiting, queued && `Je lis ça juste après : « ${queued.text} »`, 'Reprendre', () => act(session.takeBack));
      stop.hidden = !thread.busy;
      send.textContent = thread.busy && !reply ? 'Envoyer après' : 'Envoyer';
      if (unsent) {
        say(`Ton message n’est pas parti : ${unsent}.`);
        session.told();
      }
    },
    /** La page est quittée : le micro se coupe. */
    release: () => voice.abort(),
  };
}
