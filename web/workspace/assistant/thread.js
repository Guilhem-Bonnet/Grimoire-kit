// Le fil de la conversation, tel que la page « Assistant » le raconte : les événements du serveur deviennent un état.
// Aucun DOM, aucune horloge (`now` est donné) : un test rejoue un tour entier.

import { withoutSpokenTag } from '../voice_outbox.js';

const PILOT_MARK = /\[\[pilote:(on|off)\]\]/g;
/** Ce que le serveur ajoute à un message dicté : c'est dit à l'assistant, la personne sait qu'elle a parlé. */
const DICTATED = '\n\n(dictée vocale, erreurs de reconnaissance possibles)';
const RUNNING = new Set(['pending', 'in_progress']);

/** L'état d'une conversation. `agent` : `asleep` (rien ne tourne), `starting`, `resuming` ou `ready`. */
export function createThread() {
  return {
    id: '',
    seq: 0,
    replayUntil: 0, // l'historique annoncé à la connexion : il se relit d'un coup, il ne se revit pas
    openedAt: 0, // les questions posées avant ce numéro sont données à part, à l'ouverture
    agent: 'asleep',
    busy: false, // il répond, ou s'apprête à répondre : un nouveau message attendrait la fin
    heardAt: 0, // la dernière fois qu'il a dit quelque chose
    model: '',
    limits: null,
    exchanges: [],
    permissions: [],
    questions: [],
    pilot: null, // ce que le pilote a décidé pendant l'absence de la personne : { count, journal }
  };
}

/**
 * Un échange : ce que la personne a dit, puis tout ce que l'assistant a dit et fait, dans l'ordre (`parts`). `voice` : ce
 * qu'il en dirait à voix haute, préparé par le serveur en mode vocal (`lived` : reçu en direct, pas relu dans l'historique).
 */
function newExchange(text = '') {
  return { text, chantier: '', parts: [], plan: [], tokens: 0, cost: null, startedAt: null, endedAt: null, stop: '', spokenToken: '', gesture: '', voice: null };
}

export const lastExchange = (thread) => thread.exchanges.at(-1) || null;
/** La demande à l'écran : la première qui attend une décision de la personne, ou `null`. */
export const firstAsk = (thread) => thread.permissions[0] || thread.questions[0] || null;
export const isWaiting = (thread) => firstAsk(thread) !== null;

/** Applique un événement du flux. Un événement déjà vu (page reconnectée) ne change rien. */
export function apply(thread, event, now) {
  if (event.type === 'hello') { hello(thread, event.state || {}); return; }
  if (event.seq) {
    if (event.seq <= thread.seq) return;
    thread.seq = event.seq;
  }
  const lived = !(event.seq && event.seq <= thread.replayUntil); // sinon : l'historique, relu d'un coup
  const handle = HANDLERS[event.type];
  if (handle) handle(thread, event, lived ? now : null);
  if (event.seq === thread.replayUntil) endOfReplay(thread);
}

function hello(thread, state) {
  if (thread.id !== state.thread) Object.assign(thread, createThread(), { id: state.thread || '' });
  thread.replayUntil = state.seq || 0;
  if (!thread.seq) thread.openedAt = thread.replayUntil;
  thread.busy = Boolean(state.busy);
  thread.agent = state.running ? 'ready' : 'asleep';
  if (thread.seq >= thread.replayUntil) endOfReplay(thread);
}

/** Le cockpit s'est arrêté pendant une réponse : elle n'a pas de fin, il faut la dire, et plus rien n'est demandé. */
function endOfReplay(thread) {
  if (thread.busy) return;
  thread.permissions = [];
  const exchange = lastExchange(thread);
  if (exchange && exchange.parts.length && !exchange.stop) exchange.stop = 'interrupted';
}

const HANDLERS = {
  status(thread, event) { thread.agent = event.state; },
  ready(thread) { thread.agent = 'ready'; },
  user(thread, event, now) {
    const chantier = (event.chantier && event.chantier.titre) || '';
    thread.exchanges.push({ ...newExchange(event.text.replace(DICTATED, '')), chantier, startedAt: now });
    if (event.turn && now !== null) thread.busy = true;
  },
  turn_started(thread, event) { answering(thread).spokenToken = event.spoken_token || ''; },
  update(thread, event, now) { onUpdate(thread, event.update || {}, now); },
  turn_ended(thread, event, now) {
    const exchange = answering(thread);
    exchange.stop = event.stop_reason || 'end_turn';
    exchange.endedAt = now;
    if (now !== null) thread.busy = false;
    thread.permissions = [];
  },
  notice(thread, event) { addText(answering(thread), 'notice', event.text); },
  error(thread, event) { addText(answering(thread), 'error', event.message || 'Erreur inconnue.'); },
  permission(thread, event) {
    thread.permissions.push({ id: String(event.request_id), call: event.tool_call || {}, options: event.options || [] });
  },
  permission_resolved(thread, event) {
    thread.permissions = thread.permissions.filter((asked) => asked.id !== String(event.request_id));
  },
  question(thread, event) {
    if (event.seq && event.seq <= thread.openedAt) return;
    const id = `${event.task_id}/${event.question_id}`;
    if (!thread.questions.some((asked) => asked.id === id)) thread.questions.push({ ...event, id });
  },
  question_resolved(thread, event) {
    thread.questions = thread.questions.filter((asked) => asked.id !== `${event.task_id}/${event.question_id}`);
    const exchange = lastExchange(thread); // la réponse de la personne a tranché la question : personne d'autre ne parle
    if (exchange && !exchange.parts.length && !thread.busy) exchange.stop = 'noted';
  },
  voice_message(thread, { message }, now) {
    if (message.answered) return; // une question d'avant, que la personne vient de trancher
    const of = message.fixed ? thread.permissions.at(-1) : message.ref ? askedAs(thread, message.ref) : answering(thread);
    if (of) of.voice = { ...message, lived: now !== null };
  },
  pilot_summary(thread, event) { thread.pilot = { count: event.count || 0, journal: event.journal || '#journal' }; }, // hors du fil
  pilot_gesture(thread, event) { answering(thread).gesture = event.on ? 'on' : 'off'; },
  // Sans agent à qui parler, le message part en consigne sur une tâche et la réponse vient plus tard.
  kanban_sent(thread) { answering(thread).stop = 'left'; },
  // La réponse d'une session à un message laissé : on dit qui répond, et sur quelle tâche.
  reply(thread, event) {
    addText(answering(thread), 'text', event.task_id ? `**${event.actor || 'session'}** (${event.task_id}) : ${event.text}` : event.text);
  },
};

const askedAs = (thread, ref) => thread.questions.find((asked) => asked.id === `${ref.task_id}/${ref.question_id}`);

/** L'échange auquel l'assistant répond ; il parle parfois sans qu'on lui ait rien dit. */
function answering(thread) {
  if (!thread.exchanges.length) thread.exchanges.push(newExchange());
  return lastExchange(thread);
}

function onUpdate(thread, update, now) {
  const exchange = answering(thread);
  const text = update.content && update.content.type === 'text' ? update.content.text : '';
  switch (update.sessionUpdate) {
    case 'agent_message_chunk':
      if (text) addText(exchange, 'text', text);
      thread.heardAt = now || 0;
      break;
    case 'agent_thought_chunk': if (text) addText(exchange, 'thought', text); break;
    case 'tool_call':
    case 'tool_call_update': addStep(exchange, update); break;
    case 'plan': exchange.plan = update.entries || []; break;
    case 'current_model_update': thread.model = update.model || ''; break;
    case 'limits_update': thread.limits = update; break;
    case 'usage_update':
      exchange.tokens += Object.values(update.tokens || {}).reduce((sum, count) => sum + count, 0);
      if (update.cost) exchange.cost = (exchange.cost || 0) + update.cost.amount;
      break;
    default:
  }
}

/** Le texte arrive par morceaux : il s'ajoute à la phrase en cours, tant que rien d'autre ne l'a interrompue. */
function addText(exchange, kind, text) {
  const last = exchange.parts.at(-1);
  if (last && last.kind === kind && (kind === 'text' || kind === 'thought')) last.text += text;
  else exchange.parts.push({ kind, text });
}

function addStep(exchange, update) {
  const known = exchange.parts.find((part) => part.kind === 'step' && part.id === update.toolCallId);
  const { sessionUpdate, toolCallId, ...facts } = update;
  if (known) Object.assign(known.call, facts);
  else exchange.parts.push({ kind: 'step', id: toolCallId, call: { status: 'pending', ...facts } });
}

// ── Ce que la page en lit ────────────────────────────────────────────────────

/** Ce que l'assistant a dit, passage par passage ; les balises destinées à la voix et au pilote n'y sont pas. */
export function passages(exchange) {
  return exchange.parts
    .filter((part) => part.kind === 'text')
    .map((part) => withoutSpokenTag(part.text, exchange.spokenToken).replace(PILOT_MARK, '').trim())
    .filter(Boolean);
}

export const stepsOf = (exchange) => exchange.parts.filter((part) => part.kind === 'step');
export const doneSteps = (exchange) => stepsOf(exchange).filter((step) => !RUNNING.has(step.call.status));
export const remarksOf = (exchange) => exchange.parts.filter((part) => part.kind === 'notice' || part.kind === 'error');

/** L'action en cours : la dernière commencée qui n'a pas fini. */
export function runningStep(exchange) {
  return stepsOf(exchange).filter((step) => RUNNING.has(step.call.status)).at(-1) || null;
}

/** Est-il en train de parler ? Du texte vient d'arriver ; un silence plus long, c'est qu'il cherche. */
export const isSpeaking = (thread, now) => thread.busy && now - thread.heardAt < 1500;
