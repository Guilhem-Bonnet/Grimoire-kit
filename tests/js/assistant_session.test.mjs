// La session : une conversation par projet, un flux ouvert seulement s'il sert, un message en attente qui ne part jamais à tort.
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { host } from '../../web/workspace/api.js';
import { createPlaces, createSession, elsewhere, sessionOf, signalOf } from '../../web/workspace/assistant/session.js';

let streams;
let sent;
let refusal;
let cancels;
let seqOfNext; // le numéro que le cockpit donne au message, quand le flux ne l'a pas encore raconté
let session;
let retries;
let visible;
let stored;
let places;

class FakeStream {
  constructor(url) { this.url = url; this.handlers = {}; this.closed = false; this.readyState = 1; streams.push(this); }
  addEventListener(name, handler) { this.handlers[name] = handler; }
  close() { this.closed = true; }
  push(event) { this.handlers.chat({ data: JSON.stringify(event) }); }
}

const live = () => streams.at(-1);
const settled = () => new Promise((resolve) => { setImmediate(resolve); });
const hello = (state = {}) => live().push({ type: 'hello', seq: 0, state: { thread: 'a', seq: 0, ...state } });
const startTurn = (seq = 1) => live().push({ type: 'user', text: 'salut', turn: true, seq });
const endTurn = (reason = 'end_turn', seq = 2) => live().push({ type: 'turn_ended', stop_reason: reason, seq });
/** Ce que le champ montre, et ce que la page dit d'un message revenu. */
const field = () => [session.state.reply ? session.state.reply.text : session.state.draft, session.state.unsent];
const texts = () => sent.map(([text]) => text);

const QUESTION = { id: 't/q', task_id: 't', question_id: 'q', text: 'On publie ?' };
const TARGET = { task_id: 't', question_id: 'q' };
const cut = new Error('API locale injoignable');

function newSession() {
  const chat = {
    chatStreamUrl: () => '/flux',
    chatSend: async (text, target, options) => { if (refusal) throw refusal; sent.push([text, target, options]); return { seq: target ? undefined : seqOfNext }; },
    chatCancel: async () => { cancels += 1; },
  };
  const notes = { read: (name) => stored[name] || '', write: (name, text) => { stored[name] = text; } };
  return createSession({
    project: 'alpha', chat, notes, open: (url) => new FakeStream(url), now: () => 1000, frame: (paint) => paint(),
    later: (retry) => { retries.push(retry); }, isVisible: () => visible, places,
  });
}

beforeEach(() => {
  streams = [];
  sent = [];
  refusal = null;
  cancels = 0;
  seqOfNext = 0;
  retries = [];
  visible = true;
  stored = {};
  places = createPlaces();
  session = newSession();
  session.enter();
  hello();
});

test('un message part tout de suite quand il ne fait rien, et jamais en consigne sans accord', async () => {
  await session.say('salut', { dictation: true });
  assert.deepEqual(sent, [['salut', null, { dictation: true, fallback: false }]]);
});

test('pendant une réponse, le message attend la fin puis part', async () => {
  startTurn();
  await session.say('et après ?');
  assert.deepEqual(sent, []);
  assert.equal(session.state.queued.text, 'et après ?');
  endTurn();
  assert.deepEqual(sent, [['et après ?', null, { fallback: false }]]);
  assert.equal(session.state.queued, null);
});

test('un second message écrit pendant la réponse s’ajoute au premier, avec ce qu’il doit à la dictée', async () => {
  startTurn();
  await session.say('un', { dictation: true, tokens: ['j1'] });
  await session.say('deux', { tokens: ['j2'] });
  endTurn();
  assert.deepEqual(sent, [['un\ndeux', null, { dictation: true, tokens: ['j1', 'j2'], fallback: false }]]);
});

test('le chantier dont on parle part avec les messages qui ont attendu', async () => {
  const chantier = { slug: 'photos' };
  startTurn();
  await session.say('un', { chantier });
  await session.say('deux', { chantier });
  endTurn();
  assert.deepEqual(sent, [['un\ndeux', null, { chantier, fallback: false }]]);
});

test('un message en attente se reprend', async () => {
  startTurn();
  await session.say('non rien');
  session.takeBack();
  assert.deepEqual(field(), ['non rien', '']);
  endTurn();
  assert.deepEqual(sent, []);
});

for (const reason of ['cancelled', 'error', 'max_tokens']) {
  test(`une réponse finie en « ${reason} » rend le message en attente au lieu de l’envoyer`, async () => {
    startTurn();
    await session.say('et après ?');
    endTurn(reason);
    assert.deepEqual(sent, []);
    assert.equal(session.state.queued, null);
    assert.deepEqual(field(), ['et après ?', 'ma réponse s’est arrêtée avant la fin']);
  });
}

test('le cockpit redémarré ou une nouvelle conversation rend le message en attente', async () => {
  startTurn();
  await session.say('et après ?');
  live().push({ type: 'hello', seq: 0, state: { thread: 'b', seq: 0 } });
  assert.deepEqual(sent, []);
  assert.equal(field()[0], 'et après ?');
});

test('« Arrêter » rend aussitôt le message en attente, même si la réponse finissait à l’instant', async () => {
  startTurn();
  await session.say('ensuite, supprime le dossier');
  const stopping = session.stop();
  endTurn('end_turn');
  await stopping;
  assert.deepEqual(sent, []);
  assert.deepEqual(field(), ['ensuite, supprime le dossier', 'tu m’as arrêté avant']);
  assert.equal(cancels, 1);
});

test('un message en attente survit au rechargement de la page, une seule fois, sans partir tout seul', async () => {
  startTurn();
  await session.say('et après ?');
  session = newSession();
  assert.deepEqual(field(), ['et après ?', 'la page a été rechargée avant']);
  session.told();
  session = newSession();
  assert.deepEqual(field(), ['et après ?', '']);
  session.enter();
  hello({ busy: false });
  assert.deepEqual(sent, []);
});

test('un message parti ne revient pas au rechargement', async () => {
  startTurn();
  await session.say('et après ?');
  endTurn();
  session = newSession();
  assert.deepEqual([texts(), field()], [['et après ?'], ['', '']]);
});

test('un message revenu pendant qu’on est ailleurs survit aussi au rechargement', async () => {
  startTurn();
  await session.say('et après ?');
  session.leave();
  endTurn('cancelled');
  session = newSession();
  assert.deepEqual(field(), ['et après ?', 'ma réponse s’est arrêtée avant la fin']);
});

test('un message en attente qui ne part pas revient avec sa raison', async () => {
  startTurn();
  await session.say('et après ?');
  session.write('un début');
  refusal = cut;
  endTurn();
  await settled();
  assert.deepEqual(field(), ['et après ?\nun début', cut.message]);
});

test('deux messages coup sur coup : si le premier échoue, les deux reviennent, dans l’ordre', async () => {
  refusal = cut;
  const first = assert.rejects(session.say('un'), cut);
  await session.say('deux');
  await first;
  assert.deepEqual([sent, session.state.queued, field()], [[], null, ['un\ndeux', cut.message]]);
});

test('un message écrit pendant que celui en attente part se garde aussi', async () => {
  startTurn();
  await session.say('un');
  refusal = cut;
  endTurn();
  await session.say('deux');
  await settled();
  assert.deepEqual(field(), ['un\ndeux', cut.message]);
});

test('la réponse finie pendant un autre envoi, le message en attente part juste après lui', async () => {
  startTurn();
  await session.say('la suite');
  const decided = session.answer('Oui', QUESTION);
  endTurn();
  assert.deepEqual(texts(), ['Oui']);
  await decided;
  await settled();
  assert.deepEqual(texts(), ['Oui', 'la suite']);
});

test('un message écrit pendant que part une réponse à une question part juste après elle', async () => {
  const decided = session.answer('Oui', QUESTION);
  await session.say('et maintenant ?');
  await decided;
  await settled();
  assert.deepEqual([texts(), session.state.queued], [['Oui', 'et maintenant ?'], null]);
});

test('le cockpit a pris le message, le flux ne l’a pas encore dit : le suivant attend, et la page quittée suit la réponse', async () => {
  seqOfNext = 1;
  await session.say('un');
  await session.say('deux');
  assert.deepEqual([texts(), session.state.queued.text], [['un'], 'deux']);
  session.takeBack();
  session.leave();
  assert.deepEqual([signalOf(session.state), live().closed], ['answering', false]);
  startTurn();
  endTurn();
  assert.deepEqual([signalOf(session.state), live().closed], ['done', true]);
});

test('répondre avec ses mots met de côté le message commencé, et ne vise que cette question', async () => {
  session.write('supprime les vieux brouillons');
  session.replyTo(QUESTION);
  assert.deepEqual(field(), ['', '']);
  session.write('oui');
  await session.answerInWords('oui', QUESTION);
  assert.deepEqual(sent, [['oui', TARGET, { fallback: false }]]);
  assert.deepEqual([session.state.reply, field()], [null, ['supprime les vieux brouillons', '']]);
});

test('un message préparé sur une fiche se pose devant le brouillon, une seule fois, et rien ne part', () => {
  session.write('et la soupe ?');
  session.prepare('Fais la tâche.');
  session.prepare('Fais la tâche.');
  assert.deepEqual([field(), sent, session.state.prepared], [['Fais la tâche.\net la soupe ?', ''], [], true]);
  session.told();
  assert.equal(session.state.prepared, false);
  // Une réponse commencée à une question n'est pas confondue avec lui : son texte reste, sans la question.
  session.replyTo(QUESTION);
  session.write('oui');
  session.prepare('Vérifie.');
  assert.equal(session.state.reply, null);
  assert.deepEqual(field(), ['Vérifie.\noui\nFais la tâche.\net la soupe ?', '']);
});

test('une réponse commencée garde sa question d’une page à l’autre et au rechargement', () => {
  session.replyTo(QUESTION);
  session.write('oui, publie');
  session.leave();
  session = newSession();
  assert.deepEqual(session.state.reply, { question: QUESTION, text: 'oui, publie' });
  session.leaveReply();
  assert.deepEqual([session.state.reply, field()], [null, ['oui, publie', '']]);
});

test('une question tranchée ailleurs rend sa réponse à la personne au lieu de l’envoyer à une autre', () => {
  session.replyTo(QUESTION);
  session.write('surtout pas');
  live().push({ type: 'question_resolved', task_id: 't', question_id: 'autre', seq: 1 });
  assert.equal(session.state.reply.question, QUESTION);
  live().push({ type: 'question_resolved', ...TARGET, seq: 2 });
  assert.deepEqual([session.state.reply, field()], [null, ['surtout pas', 'cette question a déjà sa réponse']]);
});

test('une réponse coupée en route reste une réponse ; refusée, elle redevient un message', async () => {
  session.replyTo(QUESTION);
  refusal = cut;
  await assert.rejects(session.answerInWords('oui', QUESTION), cut);
  assert.deepEqual([session.state.reply.question, field()], [QUESTION, ['oui', cut.message]]);
  refusal = Object.assign(new Error('aucune question en attente'), { code: 409 });
  await assert.rejects(session.answerInWords('oui', QUESTION), refusal);
  assert.deepEqual([session.state.reply, field()], [null, ['oui', 'aucune question en attente']]);
});

test('quitter la page laisse finir la réponse, puis ferme le flux et le signale', () => {
  startTurn();
  session.leave();
  assert.equal(live().closed, false);
  assert.equal(signalOf(session.state), 'answering');
  endTurn();
  assert.equal(live().closed, true);
  assert.equal(signalOf(session.state), 'done');
  session.enter();
  assert.equal(signalOf(session.state), '');
});

test('une réponse arrêtée pendant qu’on est ailleurs ne se dit pas « a répondu »', () => {
  startTurn();
  session.leave();
  endTurn('error');
  assert.equal(signalOf(session.state), 'stopped');
});

test('quitter la page quand rien ne tourne ferme le flux', () => {
  session.leave();
  assert.equal(live().closed, true);
});

test('tant qu’une question attend, le flux reste ouvert, et se ferme quand elle est tranchée', () => {
  live().push({ type: 'question', ...TARGET, text: 'Bleu ?', seq: 1 });
  session.leave();
  assert.equal(live().closed, false);
  live().push({ type: 'question_resolved', ...TARGET, seq: 2 });
  assert.equal(live().closed, true);
});

test('une question par projet visité n’épuise pas les connexions : seule la dernière conversation affichée suit la sienne', () => {
  const [stream] = streams;
  stream.push({ type: 'question', ...TARGET, text: 'Bleu ?', seq: 1 });
  session.leave();
  assert.equal(stream.closed, false);
  newSession().enter();
  assert.equal(stream.closed, true);
  assert.equal(signalOf(session.state), 'waiting');
});

test('hors de l’écran, deux réponses au plus gardent leur flux : la suivante reprend le sien dès qu’une autre finit', () => {
  const answers = () => { hello(); startTurn(); return live(); };
  const first = answers();
  session.leave();
  const [second, third] = [newSession(), newSession()].map((other) => { other.enter(); const stream = answers(); other.leave(); return { other, stream }; });
  assert.deepEqual([first.closed, second.stream.closed, third.stream.closed], [false, false, true]);
  assert.equal(signalOf(third.other.state), 'answering');

  const shown = newSession(); // la page affichée ne partage pas ces places
  shown.enter();
  assert.deepEqual([live().closed, streams.length], [false, 4]);
  first.push({ type: 'turn_ended', stop_reason: 'end_turn', seq: 2 });
  assert.deepEqual([first.closed, streams.length], [true, 5]);
  hello({ seq: 2 });
  startTurn();
  endTurn();
  assert.deepEqual([signalOf(third.other.state), live().closed], ['done', true]);
  assert.equal(second.stream.closed, false);
});

test('de retour à l’écran, une conversation sans place retrouve son flux et rend la sienne', () => {
  const quit = (other) => { other.enter(); hello(); startTurn(); other.leave(); return live(); };
  const [first, second, third] = [session, newSession(), newSession()];
  quit(first);
  const held = quit(second);
  assert.equal(quit(third).closed, true);
  third.enter();
  assert.equal(live().closed, false);
  const before = streams.length;
  third.leave();
  assert.deepEqual([live().closed, held.closed, streams.length], [true, false, before]);
});

test('hors de la page, une demande qui attend n’ouvre jamais de flux : le serveur croirait à une visite', () => {
  live().push({ type: 'question', ...TARGET, text: 'Bleu ?', seq: 1 });
  session.leave();
  visible = false;
  session.follow();
  visible = true;
  session.follow();
  assert.deepEqual([streams.length, live().closed], [1, true]);
  session.enter();
  session.leave();
  live().readyState = 0; // coupé : le navigateur le rouvrirait de lui-même
  live().handlers.error();
  assert.deepEqual([streams.length, live().closed], [2, true]);
});

test('de retour sur la page, le flux gardé pour une demande se rouvre : le serveur redit ce que le pilote a décidé', () => {
  const [stream] = streams;
  stream.push({ type: 'question', ...TARGET, text: 'Bleu ?', seq: 1 });
  session.leave();
  session.enter();
  assert.deepEqual([stream.closed, streams.length, live().closed], [true, 2, false]);
});

test('un onglet masqué ne garde aucune connexion ; revenu, il retrouve la fin de la réponse', () => {
  startTurn();
  visible = false;
  session.follow();
  assert.equal(live().closed, true);
  visible = true;
  session.follow();
  assert.equal(streams.length, 2);
  hello({ seq: 2, busy: false });
  startTurn();
  endTurn();
  assert.equal(session.state.thread.busy, false);
});

test('un onglet masqué où un message attend garde sa connexion : le message part à la fin de la réponse', async () => {
  startTurn();
  await session.say('et après ?');
  visible = false;
  session.follow();
  assert.equal(live().closed, false);
  endTurn();
  assert.deepEqual([texts(), live().closed], [['et après ?'], true]);
});

test('reconnecté, le message en attente ne part qu’une fois la fin de la réponse relue', async () => {
  startTurn();
  await session.say('et après ?');
  hello({ seq: 2, busy: false });
  assert.deepEqual(sent, []);
  endTurn();
  assert.deepEqual(texts(), ['et après ?']);
});

test('une demande pendant qu’on est ailleurs se voit', () => {
  startTurn();
  session.leave();
  live().push({ type: 'permission', request_id: 1, tool_call: {}, options: [], seq: 2 });
  assert.equal(signalOf(session.state), 'waiting');
});

test('un flux perdu se dit, et se retrouve', () => {
  live().handlers.error();
  assert.equal(session.state.lost, true);
  live().handlers.open();
  assert.equal(session.state.lost, false);
});

test('une coupure que le navigateur répare seul n’ouvre pas un second flux', () => {
  live().readyState = 0;
  live().handlers.error();
  assert.equal(session.state.lost, true);
  assert.equal(retries.length, 0);
  live().handlers.open();
  assert.equal(session.state.lost, false);
});

test('un flux refusé se rouvre, et la page le dit en attendant', () => {
  live().readyState = 2;
  live().handlers.error();
  assert.equal(session.state.lost, true);
  retries[0]();
  assert.equal(streams.length, 2);
  live().handlers.open();
  assert.equal(session.state.lost, false);
});

test('chaque projet a sa conversation, et chaque appel nomme le sien', async () => {
  const calls = [];
  globalThis.fetch = async (url, options) => { calls.push([url, options]); return { ok: true, status: 200, text: async () => '{}' }; };
  globalThis.requestAnimationFrame = () => {};
  host.kind = 'cockpit';
  host.scopeAll = true;
  host.readOnly = false;
  const [alpha, beta] = [sessionOf('alpha'), sessionOf('beta')];
  assert.equal(sessionOf('alpha'), alpha);
  assert.notEqual(alpha, beta);
  await alpha.chat.chatPermission(1, 'allow_once');
  await alpha.chat.chatCancel();
  await beta.say('salut');
  assert.deepEqual(calls.map(([url]) => url.split('/chat/')[1]), ['permission?project=alpha', 'cancel?project=alpha', 'send?project=beta']);
  assert.match(alpha.chat.chatStreamUrl(), /project=alpha$/);
});

test('les autres conversations se signalent, celle qui attend la personne d’abord', () => {
  const [alpha, beta, gamma] = ['un', 'deux', 'trois'].map(sessionOf);
  alpha.state.unseen = 'done';
  beta.state.thread.permissions = [{ id: '1' }];
  gamma.state.thread.busy = true;
  assert.deepEqual(elsewhere(), [
    { project: 'deux', signal: 'waiting' }, { project: 'trois', signal: 'answering' }, { project: 'un', signal: 'done' }]);
  assert.deepEqual(elsewhere(beta).map(({ project }) => project), ['trois', 'un']);
});
