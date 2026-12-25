// La conversation vue de la page : une par projet, la même à chaque visite. Le flux du serveur n'est ouvert que s'il sert :
// la page est là, une réponse est en cours ou un message attend son tour ; une demande qui attend le garde ouvert. Quitter la
// page ne coupe donc pas une réponse, et rien de ce que la personne a écrit ne se perd : un message qui n'est pas parti
// redevient son brouillon.

import { api } from '../api.js';
import { apply, createThread, isWaiting, lastExchange } from './thread.js';

const CLOSED = 2; // `EventSource.CLOSED` : le navigateur a renoncé, il ne réessaiera pas de lui-même
const RETRY_MS = 3000;

/** Ce que la personne a écrit et qui n'est pas parti, gardé par l'onglet : recharger la page ne le perd pas. */
function createNotes(project) {
  const key = (name) => `grimoire.assistant.${name}.${project || ''}`;
  return {
    read(name) { try { return sessionStorage.getItem(key(name)) || ''; } catch { return ''; } },
    write(name, text) {
      try {
        if (text) sessionStorage.setItem(key(name), text);
        else sessionStorage.removeItem(key(name));
      } catch { /* sans stockage, seul un rechargement le perd */ }
    },
  };
}

/** Le `follow` de la conversation quittée en dernier : elle seule garde son flux pour une demande qui attend. */
let left = null;

/**
 * Les flux que gardent les conversations hors de l'écran : au plus `max`. Le navigateur n'en accorde que six par serveur ;
 * tous pris, plus rien ne se chargerait dans le cockpit. Une réponse sans place se relit dès qu'une autre a fini.
 */
export function createPlaces(max = 2) {
  const taken = new Set();
  const waiting = new Set();
  return {
    /** Vrai si `follow` a une place ; sinon elle est rappelée quand une se libère. */
    take(follow) {
      const free = taken.has(follow) || taken.size < max;
      (free ? taken : waiting).add(follow);
      if (free) waiting.delete(follow);
      return free;
    },
    release(follow) {
      waiting.delete(follow);
      const [next] = waiting;
      if (taken.delete(follow) && next) next();
    },
  };
}

const shared = createPlaces();

/** Des textes l'un sous l'autre ; un texte absent ne laisse pas de ligne vide. */
const stacked = (...texts) => texts.filter(Boolean).join('\n');

/** `chat` : les routes du projet (`api.chatOf`). Les autres options se remplacent dans un test. */
export function createSession({
  project = '',
  chat = api.chatOf(project),
  notes = createNotes(project),
  open = (url) => new EventSource(url),
  now = Date.now,
  frame = (paint) => requestAnimationFrame(paint),
  later = (retry) => setTimeout(retry, RETRY_MS),
  isVisible = () => document.visibilityState !== 'hidden',
  places = shared,
} = {}) {
  const state = {
    thread: createThread(),
    draft: notes.read('draft'), // le message que la personne écrit
    reply: readReply(), // sa réponse à une question, avec ses mots : { question, text } ; le message, lui, attend à côté
    queued: null, // le message écrit pendant une réponse : il part quand elle est finie
    unsent: notes.read('unsent'), // pourquoi son dernier message lui est revenu, tant que la page ne l'a pas dit
    prepared: false, // un message préparé l'attend, tant que la page ne l'a pas dit
    lost: false, // le cockpit ne répond plus
    unseen: '', // comment s'est finie une réponse que la personne n'a pas vue : `done`, `stopped`, ou vide
    noAgent: false, // personne pour répondre ici : la page le dit à la mascotte permanente
  };
  const listeners = new Set();
  let stream = null;
  let retry = 0;
  let onScreen = false;
  let scheduled = false;
  let sending = false;
  let answering = false; // une réponse est en cours, ou l'était au dernier regard

  const waited = notes.read('queued');
  if (waited) {
    notes.write('queued', '');
    giveBack(waited, 'la page a été rechargée avant');
  }

  /** Prévient au plus une fois par image : une réponse arrive en centaines de morceaux. */
  function changed() {
    if (scheduled) return;
    scheduled = true;
    frame(() => { scheduled = false; for (const listener of listeners) listener(state); });
  }

  // ── Ce que la personne écrit ───────────────────────────────────────────────

  function readReply() {
    try { return JSON.parse(notes.read('reply')); } catch { return null; }
  }

  function setReply(reply) {
    state.reply = reply;
    notes.write('reply', reply ? JSON.stringify(reply) : '');
  }

  function setUnsent(reason) {
    state.unsent = reason;
    notes.write('unsent', reason);
  }

  /** Garde ce qu'elle vient d'écrire : son message, ou sa réponse à une question. */
  function write(text) {
    if (state.reply) { setReply({ ...state.reply, text }); return; }
    state.draft = text;
    notes.write('draft', text);
  }

  /** `text` n'est pas parti : il redevient son message, devant ce qu'elle a commencé d'écrire depuis. */
  function giveBack(text, reason = '') {
    state.draft = stacked(text, state.draft);
    notes.write('draft', state.draft);
    setUnsent(reason);
    changed();
  }

  /** Elle répond à `question` avec ses mots : le message qu'elle écrivait est mis de côté jusque-là. */
  function replyTo(question) {
    if (state.reply && state.reply.question.id === question.id) return;
    leaveReply();
    setReply({ question, text: '' });
    changed();
  }

  /** Elle ne répond plus à la question : ce qu'elle avait écrit redevient son message. */
  function leaveReply(reason = '') {
    if (!state.reply) return;
    const { text } = state.reply;
    setReply(null);
    if (text) giveBack(text, reason);
    changed();
  }

  // ── Le flux ────────────────────────────────────────────────────────────────

  /**
   * Ouvre ou ferme le flux selon le besoin et, hors de la page, selon les places (`createPlaces`). Hors de la page, une
   * demande qui attend garde le flux ouvert, pour se taire si elle est tranchée ailleurs. Elle n'en ouvre jamais : pour le
   * serveur, c'est une visite, et il ne redirait pas ce que le pilote a décidé entre-temps.
   */
  function follow() {
    const needed = Boolean(state.queued) || ((onScreen || answering || sending) && isVisible());
    const kept = left === follow && isWaiting(state.thread) && !state.lost && isVisible();
    const wanted = needed || kept;
    if (onScreen || !wanted) places.release(follow);
    const placed = onScreen || (wanted && places.take(follow));
    if (needed && placed && !stream) connect();
    if (!wanted || !placed) disconnect();
    changed();
  }

  function connect() {
    stream = open(chat.chatStreamUrl());
    stream.addEventListener('chat', (message) => receive(JSON.parse(message.data)));
    stream.addEventListener('open', () => { state.lost = false; changed(); });
    stream.addEventListener('error', () => {
      state.lost = true;
      if (stream && stream.readyState === CLOSED) retry = later(() => { disconnect(); follow(); });
      follow();
    });
  }

  function disconnect() {
    clearTimeout(retry);
    if (stream) stream.close();
    stream = null;
  }

  function receive(event) {
    apply(state.thread, event, now());
    if (event.type === 'question_resolved' && state.reply && state.reply.question.id === `${event.task_id}/${event.question_id}`) {
      leaveReply('cette question a déjà sa réponse');
    }
    settle();
    follow();
  }

  /**
   * Plus rien n'est en cours ? Le message en attente part, sauf si la réponse a été arrêtée ou coupée : il revient alors à la
   * personne. Jamais pendant un envoi : ce qui attend lui passerait devant.
   */
  function settle() {
    const { thread } = state;
    if (thread.busy) answering = true;
    if (thread.busy || sending || thread.seq < thread.replayUntil) return;
    const complete = !answering || lastExchange(thread)?.stop === 'end_turn';
    if (answering && !onScreen) state.unseen = complete ? 'done' : 'stopped';
    answering = false;
    const next = takeQueued();
    if (next && complete) deliver(next.text, next.spoken).catch(() => {}); // refusé, il est déjà redevenu son message
    else if (next) giveBack(next.text, 'ma réponse s’est arrêtée avant la fin');
  }

  // ── L'envoi ────────────────────────────────────────────────────────────────

  function keep(queued) {
    state.queued = queued;
    notes.write('queued', queued ? queued.text : '');
    changed();
  }

  function takeQueued() {
    const { queued } = state;
    if (queued) keep(null);
    return queued;
  }

  /** Envoie `text`. Un message refusé redevient le sien, avec celui qui attendait derrière, dans l'ordre où elle les a écrits. */
  async function deliver(text, spoken, answerTo = null) {
    sending = true;
    try {
      const taken = await chat.chatSend(text, answerTo, { ...spoken, fallback: false });
      if (taken && state.thread.seq < taken.seq) state.thread.busy = true; // la réponse vient, même si le flux ne l'a pas encore dit
    } catch (error) {
      if (!answerTo) giveBack(stacked(text, takeQueued()?.text), error.message);
      throw error;
    } finally {
      sending = false;
      settle();
      follow();
    }
  }

  /** Dit `text` à l'assistant, ou le garde pour la fin de sa réponse. `spoken` : ce que la dictée doit déclarer. */
  async function say(text, spoken = {}) {
    if (!state.thread.busy && !sending) { await deliver(text, spoken); return; }
    const before = state.queued;
    keep(before ? { text: stacked(before.text, text), spoken: joined(before.spoken, spoken) } : { text, spoken });
  }

  /** Répond à une question posée : elle est tranchée sans passer par l'assistant. */
  const answer = (text, { task_id, question_id }, spoken = {}) => deliver(text, spoken, { task_id, question_id });

  /** Répond à `question` avec ses mots. Refusée, sa réponse redevient un message ; coupée en route, elle reste une réponse. */
  async function answerInWords(text, question, spoken = {}) {
    setReply(null);
    try { await answer(text, question, spoken); } catch (error) {
      if (error.code || state.reply) giveBack(text, error.message);
      else { setReply({ question, text }); setUnsent(error.message); }
      changed();
      throw error;
    }
  }

  /** Arrête la réponse. Le message écrit derrière elle ne part plus : il revient tout de suite. */
  function stop() {
    const next = takeQueued();
    if (next) giveBack(next.text, 'tu m’as arrêté avant');
    return chat.chatCancel();
  }

  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', follow);

  return {
    project,
    chat,
    state,
    write,
    say,
    replyTo,
    leaveReply,
    answer,
    answerInWords,
    stop,
    /** Reprend le message en attente avant qu'il ne parte. */
    takeBack() {
      const next = takeQueued();
      if (next) giveBack(next.text);
    },
    /** La page l'a dit : pourquoi le dernier message est revenu. */
    told: () => { state.prepared = false; setUnsent(''); },
    /** La page de cette conversation s'affiche. Le flux qu'une demande gardait, ici ou dans une autre, se ferme d'abord. */
    enter() {
      const before = left;
      left = null;
      before?.();
      onScreen = true;
      state.unseen = '';
      if (!stream) state.lost = false;
      follow();
    },
    /** La page est quittée : le flux ne reste ouvert que le temps de la réponse en cours, ou d'une demande qui attend. */
    leave() {
      onScreen = false;
      left = follow;
      follow();
    },
    follow,
    /** Un message préparé ailleurs, sur la fiche d'une tâche : devant ce qu'elle a déjà écrit, et une seule fois. */
    prepare(text) {
      leaveReply();
      state.prepared = true;
      if (!state.draft.startsWith(text)) giveBack(text);
    },
    setNoAgent(value) {
      if (state.noAgent === value) return;
      state.noAgent = value;
      changed();
    },
    /** Appelle `listener(state)` à chaque changement ; rend la fonction qui arrête. */
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

/** Deux messages n'en font qu'un : les jetons de leurs dictées aussi ; il parle du chantier du dernier. */
function joined(one, other) {
  const tokens = [...(one.tokens || []), ...(other.tokens || [])];
  return { ...one, ...other, ...(tokens.length ? { tokens } : {}) };
}

/** Ce que l'onglet dit d'une conversation : elle t'attend, elle répond, elle a répondu, elle s'est arrêtée. */
export function signalOf({ thread, unseen }) {
  if (isWaiting(thread)) return 'waiting';
  if (thread.busy) return 'answering';
  return unseen;
}

const URGENCY = ['waiting', 'answering', 'stopped', 'done'];

const sessions = new Map();
const watchers = new Set();
const notify = () => { for (const watcher of watchers) watcher(); };

/** La conversation de `project`, créée à la première visite. En changer n'interrompt pas la réponse d'une autre. */
export function sessionOf(project) {
  const key = project || '';
  if (!sessions.has(key)) {
    const session = createSession({ project: key });
    session.subscribe(notify);
    sessions.set(key, session);
  }
  return sessions.get(key);
}

/** Les autres conversations qui ont quelque chose à dire : `[{ project, signal }]`, la plus urgente d'abord. */
export function elsewhere(current = null) {
  return [...sessions.values()]
    .filter((session) => session !== current)
    .map((session) => ({ project: session.project, signal: signalOf(session.state) }))
    .filter(({ signal }) => signal)
    .sort((one, other) => URGENCY.indexOf(one.signal) - URGENCY.indexOf(other.signal));
}

const failed = (exchange) => Boolean(exchange) && (exchange.stop === 'error' || exchange.parts.some(({ kind }) => kind === 'error'));

/** Ce que la mascotte permanente du cockpit sait des conversations (`mascotte_bus.js`) : des faits, aucune requête. */
export function factsOf(states = [...sessions.values()].map(({ state }) => state)) {
  const waiting = states.reduce((sum, { thread }) => sum + thread.permissions.length + thread.questions.length, 0);
  return {
    busy: states.some(({ thread }) => thread.busy),
    waiting,
    error: !waiting && states.some(({ thread }) => failed(lastExchange(thread))), // ce qui attend la personne passe avant
    noAgent: states.length > 0 && states.every(({ noAgent }) => noAgent),
  };
}

/** Appelle `watcher()` à chaque changement d'une conversation, quelle qu'elle soit. */
export function watchSessions(watcher) {
  watchers.add(watcher);
  return () => watchers.delete(watcher);
}
