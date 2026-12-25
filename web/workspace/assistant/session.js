// La conversation vue de la page : une par projet, la même à chaque visite. Le flux du serveur n'est ouvert que s'il sert :
// la page est là, ou une réponse est en cours, et l'onglet est visible. Quitter la page ne coupe donc pas une réponse.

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
} = {}) {
  const state = {
    thread: createThread(),
    queued: null, // le message écrit pendant une réponse : il part quand elle est finie
    returned: null, // celui qui n'est pas parti : { text, reason }
    lost: false, // le cockpit ne répond plus
    unseen: '', // comment s'est finie une réponse que la personne n'a pas vue : `done`, `stopped`, ou vide
  };
  const listeners = new Set();
  let stream = null;
  let retry = 0;
  let onScreen = false;
  let scheduled = false;
  let sending = false;
  let answering = false; // une réponse est en cours, ou l'était au dernier regard

  const unsent = notes.read('queued');
  if (unsent) state.returned = { text: unsent, reason: 'la page a été rechargée avant' };

  /** Prévient au plus une fois par image : une réponse arrive en centaines de morceaux. */
  function changed() {
    if (scheduled) return;
    scheduled = true;
    frame(() => { scheduled = false; for (const listener of listeners) listener(state); });
  }

  /** Ouvre ou ferme le flux selon le besoin : le navigateur n'en accorde que six par serveur, tous onglets compris. */
  function follow() {
    const needed = isVisible() && (onScreen || answering || sending);
    if (needed && !stream) connect();
    if (!needed) disconnect();
    changed();
  }

  function connect() {
    stream = open(chat.chatStreamUrl());
    stream.addEventListener('chat', (message) => receive(JSON.parse(message.data)));
    stream.addEventListener('open', () => { state.lost = false; changed(); });
    stream.addEventListener('error', () => {
      state.lost = true;
      if (stream && stream.readyState === CLOSED) retry = later(() => { disconnect(); follow(); });
      changed();
    });
  }

  function disconnect() {
    clearTimeout(retry);
    if (stream) stream.close();
    stream = null;
  }

  function receive(event) {
    const { thread } = state;
    apply(thread, event, now());
    if (thread.busy) answering = true;
    else if (answering && !sending && thread.seq >= thread.replayUntil) { answering = false; answered(); }
    changed();
  }

  /** La réponse est finie. Le message en attente ne part que si elle l'est vraiment : arrêtée ou coupée, il revient. */
  function answered() {
    const last = lastExchange(state.thread);
    const complete = Boolean(last) && last.stop === 'end_turn';
    if (!onScreen) state.unseen = complete ? 'done' : 'stopped';
    if (state.queued && complete) sendQueued();
    else giveBack('ma réponse s’est arrêtée avant la fin');
    follow();
  }

  async function sendQueued() {
    const { text, spoken } = takeBack();
    try { await deliver(text, spoken); } catch (error) { state.returned = { text, reason: error.message }; follow(); }
  }

  /** Le message en attente ne partira pas : la page le rend à la personne, avec la raison. */
  function giveBack(reason) {
    if (state.queued) state.returned = { text: takeBack().text, reason };
  }

  function keep(queued) {
    state.queued = queued;
    notes.write('queued', queued ? queued.text : '');
    changed();
  }

  /** Reprend le message en attente avant qu'il ne parte. */
  function takeBack() {
    const { queued } = state;
    keep(null);
    return queued;
  }

  async function deliver(text, spoken, answerTo = null) {
    sending = true;
    try {
      await chat.chatSend(text, answerTo, { ...spoken, fallback: false });
    } catch (error) {
      giveBack(error.message); // écrit derrière celui-ci : il n'a plus de réponse à attendre
      throw error;
    } finally { sending = false; }
  }

  /** Dit `text` à l'assistant, ou le garde pour la fin de sa réponse. `spoken` : ce que la dictée doit déclarer. */
  async function say(text, spoken = {}) {
    if (!state.thread.busy && !sending) { await deliver(text, spoken); return; }
    const before = state.queued;
    keep(before ? { text: `${before.text}\n${text}`, spoken: joined(before.spoken, spoken) } : { text, spoken });
  }

  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', follow);

  return {
    project,
    chat,
    notes,
    state,
    say,
    takeBack,
    /** Répond à une question posée : elle est tranchée sans passer par l'assistant. */
    answer: (text, { task_id, question_id }, spoken = {}) => deliver(text, spoken, { task_id, question_id }),
    /** La page de cette conversation s'affiche. */
    enter() {
      onScreen = true;
      state.unseen = '';
      if (!stream) state.lost = false;
      follow();
    },
    /** La page est quittée : le flux ne reste ouvert que le temps de la réponse en cours. */
    leave() {
      onScreen = false;
      follow();
    },
    follow,
    /** Appelle `listener(state)` à chaque changement ; rend la fonction qui arrête. */
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

/** Deux messages dictés n'en font qu'un : leurs jetons aussi. */
function joined(one, other) {
  const tokens = [...(one.tokens || []), ...(other.tokens || [])];
  return { ...(one.dictation || other.dictation ? { dictation: true } : {}), ...(tokens.length ? { tokens } : {}) };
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

/** Appelle `watcher()` à chaque changement d'une conversation, quelle qu'elle soit. */
export function watchSessions(watcher) {
  watchers.add(watcher);
  return () => watchers.delete(watcher);
}
