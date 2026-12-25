// La session : une conversation par projet, un flux ouvert seulement s'il sert, un message en attente qui ne part jamais à tort.
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { host } from '../../web/workspace/api.js';
import { createSession, elsewhere, sessionOf, signalOf } from '../../web/workspace/assistant/session.js';

let streams;
let sent;
let refusal;
let session;
let retries;
let visible;
let stored;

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

function newSession() {
  const chat = {
    chatStreamUrl: () => '/flux',
    chatSend: async (text, target, options) => { if (refusal) throw new Error(refusal); sent.push([text, target, options]); },
  };
  const notes = { read: (name) => stored[name] || '', write: (name, text) => { stored[name] = text; } };
  return createSession({
    project: 'alpha', chat, notes, open: (url) => new FakeStream(url), now: () => 1000, frame: (paint) => paint(),
    later: (retry) => { retries.push(retry); }, isVisible: () => visible,
  });
}

beforeEach(() => {
  streams = [];
  sent = [];
  refusal = null;
  retries = [];
  visible = true;
  stored = {};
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

test('un message en attente se reprend', async () => {
  startTurn();
  await session.say('non rien');
  assert.equal(session.takeBack().text, 'non rien');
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
    assert.equal(session.state.returned.text, 'et après ?');
  });
}

test('le cockpit redémarré ou une nouvelle conversation rend le message en attente', async () => {
  startTurn();
  await session.say('et après ?');
  live().push({ type: 'hello', seq: 0, state: { thread: 'b', seq: 0 } });
  assert.deepEqual(sent, []);
  assert.equal(session.state.returned.text, 'et après ?');
});

test('un message en attente survit au rechargement de la page, sans partir tout seul', async () => {
  startTurn();
  await session.say('et après ?');
  session = newSession();
  assert.equal(session.state.returned.text, 'et après ?');
  session.enter();
  hello({ busy: false });
  assert.deepEqual(sent, []);
});

test('un message en attente qui ne part pas revient avec sa raison', async () => {
  startTurn();
  await session.say('et après ?');
  refusal = 'cockpit arrêté';
  endTurn();
  await settled();
  assert.deepEqual(session.state.returned, { text: 'et après ?', reason: 'cockpit arrêté' });
});

test('deux messages coup sur coup : le second attend, et revient si le premier échoue', async () => {
  refusal = 'cockpit arrêté';
  const first = assert.rejects(session.say('un'), /cockpit arrêté/);
  await session.say('deux');
  await first;
  assert.deepEqual(sent, []);
  assert.deepEqual(session.state.returned, { text: 'deux', reason: 'cockpit arrêté' });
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

test('un onglet masqué ne garde aucune connexion ; revenu, il retrouve la fin et envoie ce qui attendait', async () => {
  startTurn();
  await session.say('et après ?');
  visible = false;
  session.follow();
  assert.equal(live().closed, true);
  visible = true;
  session.follow();
  assert.equal(streams.length, 2);
  hello({ seq: 2, busy: false });
  assert.deepEqual(sent, [], 'la fin de la réponse n’est pas encore relue');
  startTurn();
  endTurn();
  assert.deepEqual(sent, [['et après ?', null, { fallback: false }]]);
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
