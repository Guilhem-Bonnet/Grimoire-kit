// La conversation vue de la page : un seul flux du serveur, partagé par la page et la pastille de son onglet. Quitter la
// page ne coupe pas une réponse en cours ; une fois finie, et plus rien à trancher, le flux se ferme et plus rien ne tourne.

import { api } from '../api.js';
import { apply, createThread, isWaiting, lastExchange } from './thread.js';

const CLOSED = 2; // `EventSource.CLOSED` : le navigateur a renoncé, il ne réessaiera pas de lui-même
const RETRY_MS = 3000;

/** `client`, `open`, `now`, `frame` et `later` se remplacent dans un test. */
export function createSession({
  client = api,
  open = (url) => new EventSource(url),
  now = Date.now,
  frame = (paint) => requestAnimationFrame(paint),
  later = (retry) => setTimeout(retry, RETRY_MS),
} = {}) {
  const state = {
    thread: createThread(),
    queued: null, // le message écrit pendant une réponse : il part quand elle finit
    returned: null, // celui qui n'a pas pu partir : { text, reason }
    lost: false, // le cockpit ne répond plus
    unseen: false, // une réponse est arrivée pendant que la page était quittée
    draft: '', // ce qui a été écrit sans être envoyé, gardé d'une visite à l'autre
    aimed: null, // la question à laquelle le prochain message répond
    noAgent: false, // personne pour répondre ici : la page le dit à la mascotte permanente
  };
  const listeners = new Set();
  let stream = null;
  let retry = 0;
  let project;
  let onScreen = false;
  let scheduled = false;
  const aside = new Map(); // ce qui a été écrit pour un autre projet, rendu quand on y revient

  /** Prévient au plus une fois par image : une réponse arrive en centaines de morceaux. */
  function changed() {
    if (scheduled) return;
    scheduled = true;
    frame(() => { scheduled = false; for (const listener of listeners) listener(state); });
  }

  function connect() {
    stream = open(client.chatStreamUrl());
    stream.addEventListener('chat', (message) => receive(JSON.parse(message.data)));
    stream.addEventListener('open', () => { state.lost = false; changed(); });
    stream.addEventListener('error', () => {
      state.lost = true;
      if (stream && stream.readyState === CLOSED) retry = later(() => { disconnect(); connect(); });
      changed();
    });
  }

  function disconnect() {
    clearTimeout(retry);
    if (stream) stream.close();
    stream = null;
  }

  function receive(event) {
    const answering = state.thread.busy;
    apply(state.thread, event, now());
    // Tranchée ailleurs. Seul cet événement le dit : une question pas encore relue n'est pas une question tranchée.
    if (event.type === 'question_resolved' && state.aimed?.id === `${event.task_id}/${event.question_id}`) state.aimed = null;
    if (answering && !state.thread.busy) answered();
    else if (!onScreen && idle()) disconnect(); // la question qu'on attendait vient d'être tranchée
    changed();
  }

  /** Plus rien à suivre : ni réponse en cours, ni demande qui attend. */
  const idle = () => !state.thread.busy && !isWaiting(state.thread);

  function answered() {
    if (state.queued) { sendQueued(); return; }
    if (onScreen) return;
    state.unseen = true;
    if (idle()) disconnect();
  }

  async function sendQueued() {
    const { text, spoken } = takeBack();
    try { await client.chatSend(text, null, spoken); } catch (error) {
      state.returned = { text, reason: error.payload?.noTarget ? 'aucun projet n’est choisi' : error.message };
    }
    changed();
  }

  /** Reprend le message en attente avant qu'il ne parte. */
  function takeBack() {
    const { queued } = state;
    state.queued = null;
    changed();
    return queued;
  }

  /** Un second message écrit pendant la même réponse part à la suite du premier, sans l'effacer. */
  function queue(text, spoken) {
    const before = state.queued;
    state.queued = !before ? { text, spoken } : {
      text: `${before.text}\n\n${text}`,
      spoken: {
        ...before.spoken,
        ...spoken,
        ...(before.spoken.dictation || spoken.dictation
          ? { dictation: true, tokens: [...(before.spoken.tokens || []), ...(spoken.tokens || [])] } : {}),
      },
    };
    changed();
  }

  /** Change de projet : ce qui était écrit pour l'autre reste avec lui ; un message en attente n'est pas parti. */
  function switchTo(slug) {
    const unsent = state.queued || state.returned;
    if (project !== undefined) {
      aside.set(project, {
        draft: state.draft,
        aimed: state.aimed,
        returned: unsent && { text: unsent.text, reason: unsent.reason || 'tu as changé de projet' },
      });
    }
    disconnect();
    Object.assign(state, { thread: createThread(), queued: null, noAgent: false },
      aside.get(slug) || { draft: '', aimed: null, returned: null });
    project = slug;
  }

  /** Dit `text` à l'assistant, ou le garde pour la fin de sa réponse. `spoken` : ce que la dictée doit déclarer. */
  async function say(text, spoken = {}) {
    if (state.thread.busy) queue(text, spoken);
    else await client.chatSend(text, null, spoken);
  }

  return {
    state,
    say,
    takeBack,
    setNoAgent(value) {
      if (state.noAgent === value) return;
      state.noAgent = value;
      changed();
    },
    /** La page s'affiche sur `slug` ; la conversation d'un autre projet s'efface d'abord. */
    enter(slug) {
      if (slug !== project) switchTo(slug);
      onScreen = true;
      state.unseen = false;
      if (!stream) connect();
      changed();
    },
    /** La page est quittée : le flux ne reste ouvert que le temps de la réponse en cours, ou d'une demande qui attend. */
    leave() {
      onScreen = false;
      if (idle()) disconnect();
      changed();
    },
    /** Appelle `listener(state)` à chaque changement ; rend la fonction qui arrête. */
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

/** Ce que l'onglet dit de la conversation : elle t'attend, elle répond, elle a répondu. */
export function signalOf({ thread, unseen }) {
  if (isWaiting(thread)) return 'waiting';
  if (thread.busy) return 'answering';
  return unseen ? 'unseen' : '';
}

/** Ce que la mascotte permanente du cockpit sait de la conversation (`mascotte_bus.js`) : des faits, aucune requête. */
export function factsOf({ thread, noAgent }) {
  const last = lastExchange(thread);
  const failed = Boolean(last) && (last.stop === 'error' || last.parts.some((part) => part.kind === 'error'));
  return { busy: thread.busy, waiting: thread.permissions.length + thread.questions.length, error: failed, noAgent };
}

/** La conversation du cockpit : la même pour toutes les visites de la page. */
export const session = createSession();
