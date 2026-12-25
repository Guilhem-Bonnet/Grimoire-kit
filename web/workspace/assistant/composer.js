// La parole de la personne : un champ, le micro quand il existe, « Envoyer » et « Arrêter ». Un message écrit pendant une
// réponse attend la fin ; un message qui n'est pas parti revient dans le champ. Dans un appel, le même cadre devient une
// barre : ce qui se passe, « Micro ouvert », « Raccrocher ». Le champ revient dès que la personne veut écrire.

import { api } from '../api.js';
import { createVoiceInput } from '../voice.js';
import { createCall } from './call.js';
import { el } from './dom.js';
import { hungUp, onCall } from './phrases.js';

/** Après « Attends », « Envoyer » prend sa place et le champ prend le focus : un second geste dans ce délai n'est pas voulu. */
const HELD_GUARD_MS = 700;

export function createComposer({ session, readOnly, about, onActivity, onTrouble }) {
  let heldAt = -HELD_GUARD_MS; // quand la personne a retenu le texte
  let step = ''; // l'étape de l'appel déjà annoncée au lecteur d'écran

  const status = el('p', { class: 'as-talk-status', role: 'status' });
  const input = el('textarea', { id: 'as-input', class: 'as-input', rows: '1', enterkeyhint: 'send', autocomplete: 'off' });
  const micSlot = el('span', { class: 'as-mic' });
  const stop = el('button', { type: 'button', class: 'btn', text: 'Arrêter', hidden: true, on: { click: stopAnswer } });
  const send = el('button', { type: 'submit', class: 'btn pri', text: 'Envoyer', title: 'Entrée envoie, Maj+Entrée va à la ligne' });
  const waiting = el('p', { class: 'as-queued', hidden: true });

  const now = el('p', { class: 'as-call-now', 'aria-hidden': 'true' });
  const aloud = el('p', { class: 'sr-only', role: 'status' });
  const micOpen = el('span', { class: 'as-call-mic', text: 'Micro ouvert' });
  const talk = el('button', { type: 'button', class: 'btn as-call-talk', text: 'Parler', 'aria-keyshortcuts': 'Alt+Shift+V',
    title: 'Comme au téléphone : tu parles, je te réponds (Alt+Maj+V)', on: { click: () => call.talk() } });
  const wait = el('button', { type: 'button', class: 'btn', text: 'Attends', title: 'Garder le texte pour le corriger', on: { click: correct } });
  const cut = el('button', { type: 'button', class: 'btn', text: 'Couper', on: { click: () => call.cut() } });
  // `detail` compte les clics : le second d'un double clic sur « Parler » tombe ici, il ne raccroche pas.
  const hangUp = el('button', { type: 'button', class: 'btn as-call-end', text: 'Raccrocher', title: 'Revenir à l’écrit (Échap)',
    on: { click: (event) => { if (event.detail < 2) call.hangUp(); } } });

  const element = el('form', { class: 'as-talk', 'aria-label': 'Parler à l’assistant', on: { submit: (event) => { event.preventDefault(); sendByHand(); } } },
    waiting, about.element,
    el('label', { class: 'sr-only', for: input.id, text: 'Ton message' }), input,
    el('div', { class: 'as-talk-row' }, status, now, micOpen, aloud, micSlot, stop, wait, cut, talk, send, hangUp));

  const voice = createVoiceInput({
    api, input, slot: micSlot, readOnly, note: say, setStatus: say,
    onMic: { open: (mic) => call.micOpened(mic), close: () => call.micClosed() }, onText: (text) => call.heard(text),
  });
  const call = createCall({ session, voice, place: element, send: submit, onChange: onActivity, onEnd, onTrouble });

  function say(text) { status.textContent = text; }

  /** « Envoyer » ou Entrée ; l'appel, lui, passe par `submit`. */
  function sendByHand() {
    if (performance.now() - heldAt >= HELD_GUARD_MS) submit();
  }

  /** Rend `text` au champ, devant ce que la personne a commencé d'écrire. */
  function giveBack(text, reason = '') {
    input.value = [text, input.value].filter(Boolean).join('\n');
    say(reason && `Ton message n’est pas parti : ${reason}`);
  }

  async function submit() {
    const text = input.value.trim();
    if (!text) { call.unsent(); return; }
    const { aimed } = session.state;
    const spoken = voice.dictationPending(text) ? { dictation: true, tokens: voice.dictationTokens(text) } : {};
    input.value = '';
    say('');
    onTrouble('');
    call.sent();
    try {
      if (aimed) await api.chatSend(text, { task_id: aimed.task_id, question_id: aimed.question_id }, spoken);
      else await session.say(text, { ...spoken, chantier: about.chantier() });
      voice.commitDictation();
      aim(null);
    } catch (error) { giveBack(text, error.message); call.unsent(); }
    onActivity();
  }

  async function stopAnswer() {
    stop.disabled = true;
    try { await api.chatCancel(); } catch (error) { say(`Je n’ai pas pu m’arrêter : ${error.message}`); } finally { stop.disabled = false; }
  }

  /** La question à laquelle le prochain message répond ; la session la garde d'une visite à l'autre, avec le brouillon. */
  function aim(question) {
    session.state.aimed = question;
    showAim();
    if (question) { call.hangUp(); input.focus({ preventScroll: true }); }
  }

  function showAim() {
    input.placeholder = session.state.aimed ? 'Ta réponse à cette question' : 'Par exemple : « je voudrais que… »';
  }

  /** « Attends » : le message ne part plus, la personne le corrige puis l'envoie. */
  function correct() {
    heldAt = performance.now();
    call.hold();
    say('Corrige, puis envoie.');
    input.focus({ preventScroll: true });
  }

  /** L'appel est fini : la dictée a déjà dit pourquoi si le micro ou la transcription ont échoué. */
  function onEnd(reason) {
    if (reason !== 'mic' && reason !== 'error') say(hungUp(reason));
  }

  function keepWaiting(queued) {
    waiting.hidden = !queued;
    if (!queued || waiting.dataset.text === queued.text) return;
    waiting.dataset.text = queued.text;
    waiting.replaceChildren(el('span', { text: `Je lis ça juste après : « ${queued.text} »` }),
      el('button', { type: 'button', class: 'as-link', text: 'Reprendre', on: { click: takeBack } }));
  }

  /** Le message en attente revient dans le champ ; un appel n'en attend plus la réponse. */
  function takeBack() {
    giveBack(session.takeBack().text);
    call.unsent();
    input.focus();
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
    talk.hidden = !writing || !call.available();
    send.hidden = !writing;
    send.textContent = busy ? 'Envoyer après' : 'Envoyer';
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

  showAim();
  input.value = session.state.draft;
  input.addEventListener('input', () => { call.hold(); onActivity(); });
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
    aim,
    typing: () => document.activeElement === input && input.value !== '',
    recording: () => voice.isRecording(),
    /** Remplit le champ sans envoyer : la personne relit et complète. */
    suggest(text) {
      input.value = text;
      input.focus();
      onActivity();
    },
    /** Là où la personne agit : le champ, ou la barre d'appel. */
    focus: () => (input.hidden ? hangUp : input).focus({ preventScroll: true }),
    render(state) {
      if (state.returned) {
        giveBack(state.returned.text, state.returned.reason);
        state.returned = null;
        call.unsent();
      }
      showAim(); // la question visée a pu être tranchée ailleurs
      const line = call.line();
      const focused = document.activeElement;
      renderRow(line, state.thread.busy);
      about.render();
      const reached = line.left ? 'left' : `${onCall(line)} ${line.held}`;
      if (reached !== step) {
        step = reached;
        announce(line);
        if (element.contains(focused)) keepFocus(focused, line);
      }
      keepWaiting(state.queued);
    },
    /** La page est quittée : l'appel se termine, le micro se ferme, la lecture se tait. */
    release() {
      session.state.draft = input.value;
      call.release();
    },
  };
}
