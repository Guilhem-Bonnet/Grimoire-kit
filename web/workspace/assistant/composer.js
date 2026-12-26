// La parole de la personne : un champ, le micro quand il existe, « Envoyer » et « Arrêter ». Un message écrit pendant une
// réponse attend la fin. Le champ montre ce que la session garde : son message, ou sa réponse à une question, qui se nomme.
// Dans un appel, le même cadre devient une barre : ce qui se passe, « Micro ouvert », « Raccrocher ». Le champ revient dès que
// la personne veut écrire.

import { api } from '../api.js';
import { createVoiceInput } from '../voice.js';
import { createCall } from './call.js';
import { el, fillWhenNew } from './dom.js';
import { hungUp, onCall } from './phrases.js';

/** Au-delà, un envoi qui traîne se dit : le cockpit est occupé, le message n'est pas encore parti. */
const SLOW_SEND_MS = 800;
/** Après « Attends », « Envoyer » prend sa place et le champ prend le focus : un second geste dans ce délai n'est pas voulu. */
const HELD_GUARD_MS = 700;

/**
 * `about` : le chantier qui part avec le message (`about.js`).
 * `onRefused()` : le cockpit a refusé le message, ce que la page croit savoir de l'assistant est peut-être faux.
 * `toConfirm(question, text, send)` : cette question engage la personne, elle relit sa réponse avant qu'elle ne parte.
 * `onTrouble(text)` : une lecture à voix haute n'a pas marché (vide : tout va bien).
 * `onFirstTalk()` : « Parler » est cliqué avant qu'on puisse parler ici.
 */
export function createComposer({ session, readOnly, about, onActivity, onRefused, toConfirm, onTrouble, onFirstTalk }) {
  const { state } = session;
  let heldAt = -HELD_GUARD_MS; // quand la personne a retenu le texte
  let step = ''; // l'étape de l'appel déjà annoncée au lecteur d'écran

  const status = el('p', { class: 'as-talk-status', role: 'status' });
  const input = el('textarea', { id: 'as-input', class: 'as-input', rows: '1', enterkeyhint: 'send', autocomplete: 'off' });
  const micSlot = el('span', { class: 'as-mic' });
  const stop = el('button', { type: 'button', class: 'btn', text: 'Arrêter', hidden: true, on: { click: stopAnswer } });
  const send = el('button', { type: 'submit', class: 'btn pri', text: 'Envoyer', title: 'Entrée envoie, Maj+Entrée va à la ligne' });
  const waiting = el('p', { class: 'as-beside as-queued', hidden: true });
  const target = el('p', { class: 'as-beside as-target', id: 'as-target', hidden: true });

  const now = el('p', { class: 'as-call-now', 'aria-hidden': 'true' });
  const aloud = el('p', { class: 'sr-only', role: 'status' });
  const micOpen = el('span', { class: 'as-call-mic', text: 'Micro ouvert' });
  const talk = el('button', { type: 'button', class: 'btn as-call-talk', text: 'Parler', 'aria-keyshortcuts': 'Alt+Shift+V',
    title: 'Comme au téléphone : tu parles, je te réponds (Alt+Maj+V)', on: { click: () => (call.available() ? call.talk() : onFirstTalk()) } });
  const wait = el('button', { type: 'button', class: 'btn', text: 'Attends', title: 'Garder le texte pour le corriger', on: { click: correct } });
  const cut = el('button', { type: 'button', class: 'btn', text: 'Couper la parole', on: { click: () => call.cut() } });
  // `detail` compte les clics : le second d'un double clic sur « Parler » tombe ici, il ne raccroche pas.
  const hangUp = el('button', { type: 'button', class: 'btn as-call-end', text: 'Raccrocher', title: 'Revenir à l’écrit (Échap)',
    on: { click: (event) => { if (event.detail < 2) call.hangUp(); } } });

  const element = el('form', { class: 'as-talk', 'aria-label': 'Parler à l’assistant', on: { submit: (event) => { event.preventDefault(); sendByHand(); } } },
    waiting, target, about.element,
    el('label', { class: 'sr-only', for: input.id, text: 'Ton message' }), input,
    el('div', { class: 'as-talk-row' }, status, now, micOpen, aloud, micSlot, stop, wait, cut, talk, send, hangUp));

  const voice = createVoiceInput({
    api, input, slot: micSlot, readOnly, note: say, setStatus: say,
    onMic: { open: (mic) => call.micOpened(mic), close: () => call.micClosed() },
    onText: (text) => { session.write(input.value); call.heard(text); },
  });
  const call = createCall({ session, voice, place: element, send: submit, onChange: onActivity, onEnd, onTrouble });

  function say(text) { status.textContent = text; }

  /** « Envoyer » ou Entrée ; l'appel, lui, passe par `submit`. */
  function sendByHand() {
    if (performance.now() - heldAt >= HELD_GUARD_MS) submit();
  }

  function submit() {
    const text = input.value.trim();
    if (!text) { call.unsent(); return; }
    const spoken = voice.dictationPending(text) ? { dictation: true, tokens: voice.dictationTokens(text) } : {};
    if (!state.reply) {
      const chantier = about.chantier();
      session.write('');
      post(() => session.say(text, { ...spoken, chantier })).catch(() => {}); // la session a déjà rendu le message, avec la raison
      return;
    }
    const { question } = state.reply;
    const answer = () => post(() => session.answerInWords(text, question, spoken));
    if (question.reserved) { call.unsent(); toConfirm(question, text, answer); } // rien n'est parti : l'appel garde le texte
    else answer().catch(() => {});
  }

  /** Un envoi : s'il traîne, la page le dit. */
  async function post(sent) {
    say('');
    call.sent();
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

  /** Là où la personne agit : le champ, ou la barre d'appel. */
  const focus = () => (input.hidden ? hangUp : input).focus({ preventScroll: true });

  /** Un geste qui change ce que le champ contient : il se voit aussitôt, et la personne peut écrire. */
  function act(change) {
    change();
    onActivity();
    focus();
  }

  /** « Attends » : le message ne part plus, la personne le corrige puis l'envoie. */
  function correct() {
    heldAt = performance.now();
    call.hold();
    say('Corrige, puis envoie.');
    focus();
  }

  /** L'appel est fini : la dictée a déjà dit pourquoi si le micro ou la transcription ont échoué. */
  function onEnd(reason) {
    if (reason !== 'mic' && reason !== 'error') say(hungUp(reason));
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

  /** Le champ ou la barre d'appel, selon `line`. `busy` : l'assistant répond, on peut l'arrêter. */
  function renderRow(line, busy) {
    const calling = line.mode !== 'off';
    const writing = !calling || line.held;
    element.dataset.call = calling ? line.mode : 'off';
    input.hidden = !writing && !line.left; // le texte qui va partir se relit à sa place
    status.hidden = !writing;
    now.hidden = writing;
    now.textContent = onCall(line);
    micOpen.hidden = !calling || !line.micOpen;
    micSlot.hidden = calling;
    stop.hidden = !busy || line.mode === 'ask'; // la demande à l'écran a déjà son refus
    wait.hidden = !line.left;
    cut.hidden = line.mode !== 'speak';
    cut.title = line.micOpen ? 'Tu peux aussi me couper en parlant' : '';
    talk.hidden = !writing || !call.offered();
    send.hidden = !writing;
    hangUp.hidden = !calling;
  }

  /** Une étape de l'appel commence : elle s'annonce une fois, sans répéter le compte à rebours, mais avec le texte qui va partir. */
  function announce(line) {
    aloud.textContent = [onCall(line), line.left ? input.value : ''].filter(Boolean).join(' : ');
  }

  /** Le bouton qui avait le focus vient de s'effacer : celui qui compte maintenant le prend, au clavier personne ne se perd. */
  function keepFocus(focused, line) {
    const writing = matchMedia('(pointer: fine)').matches ? input : talk; // sur un téléphone, le clavier ne s'ouvre pas seul
    if (line.left) wait.focus({ preventScroll: true });
    else if (!focused.getClientRects().length) (line.mode === 'off' ? writing : hangUp).focus({ preventScroll: true });
  }

  input.addEventListener('input', () => { session.write(input.value); call.hold(); onActivity(); });
  input.addEventListener('pointerdown', () => { if (call.line().left) correct(); });
  input.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    if (!event.repeat) sendByHand(); // une touche tenue ne dit pas « envoie » une seconde fois
  });
  call.refresh();

  return {
    element,
    call,
    /** La personne préfère répondre à `question` avec ses mots : elle écrit, l'appel est fini. */
    aim: (question) => act(() => { call.hangUp(); session.replyTo(question); }),
    typing: () => document.activeElement === input && input.value !== '',
    /** Le champ est-il là ? Pas en plein appel. */
    canWrite: () => !input.hidden,
    recording: () => voice.isRecording(),
    /** Commence le message par `text`, sans rien envoyer ni effacer : la personne relit et complète. */
    suggest: (text) => act(() => session.write(text + input.value)),
    focus,
    render({ thread, draft, reply, queued, unsent, prepared }) {
      if (prepared) {
        session.told();
        say('Relis ce message, puis clique sur « Envoyer ».');
      }
      if (unsent) {
        session.told(); // d'abord : l'appel, en l'apprenant, redessine la page
        say(`Ton message n’est pas parti : ${unsent}.`);
        call.unsent();
      }
      const text = reply ? reply.text : draft;
      if (input.value !== text) input.value = text;
      input.placeholder = hint(thread);
      if (reply) input.setAttribute('aria-describedby', target.id);
      else input.removeAttribute('aria-describedby');
      beside(target, reply && `Tu réponds à : « ${reply.question.text} »`, 'Annuler', () => act(session.leaveReply));
      // Repris, le message ne part plus : un appel n'en attend plus la réponse.
      beside(waiting, queued && `Je lis ça juste après : « ${queued.text} »`, 'Modifier ce message', () => act(() => { session.takeBack(); call.unsent(); }));
      about.render(!reply);
      send.textContent = thread.busy && !reply ? 'Envoyer ensuite' : 'Envoyer';

      const line = call.line();
      const focused = document.activeElement;
      renderRow(line, thread.busy);
      const reached = line.left ? 'left' : `${onCall(line)} ${line.held}`;
      if (reached === step) return;
      step = reached;
      announce(line);
      if (element.contains(focused)) keepFocus(focused, line);
    },
    /** La page est quittée : l'appel se termine, le micro se ferme, la lecture se tait. */
    release: () => call.release(),
  };
}
