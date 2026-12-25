// La session : un seul flux, un message qui attend son tour, une réponse que quitter la page ne coupe pas.
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { createSession, signalOf } from '../../web/workspace/assistant/session.js';

let streams;
let sent;
let refusal;
let session;
let retries;

class FakeStream {
  constructor() { this.handlers = {}; this.closed = false; this.readyState = 1; streams.push(this); }
  addEventListener(name, handler) { this.handlers[name] = handler; }
  close() { this.closed = true; }
  push(event) { this.handlers.chat({ data: JSON.stringify(event) }); }
}

const live = () => streams.at(-1);

beforeEach(() => {
  streams = [];
  sent = [];
  refusal = null;
  retries = [];
  const client = {
    chatStreamUrl: () => '/flux',
    chatSend: async (text, _target, spoken) => { if (refusal) throw new Error(refusal); sent.push([text, spoken]); },
  };
  session = createSession({ client, open: () => new FakeStream(), now: () => 1000, frame: (paint) => paint(), later: (retry) => { retries.push(retry); } });
  session.enter('projet');
  live().push({ type: 'hello', seq: 0, state: { thread: 'a', seq: 0 } });
});

const startTurn = (seq = 1) => live().push({ type: 'user', text: 'salut', turn: true, seq });
const endTurn = (seq = 2) => live().push({ type: 'turn_ended', stop_reason: 'end_turn', seq });

test('un message part tout de suite quand il ne fait rien', async () => {
  await session.say('salut', { dictation: true });
  assert.deepEqual(sent, [['salut', { dictation: true }]]);
});

test('pendant une réponse, le message attend la fin puis part', async () => {
  startTurn();
  await session.say('et après ?');
  assert.deepEqual(sent, []);
  assert.equal(session.state.queued.text, 'et après ?');
  endTurn();
  assert.deepEqual(sent, [['et après ?', {}]]);
  assert.equal(session.state.queued, null);
});

test('un message en attente se reprend', async () => {
  startTurn();
  await session.say('non rien');
  assert.equal(session.takeBack().text, 'non rien');
  endTurn();
  assert.deepEqual(sent, []);
});

test('un message en attente qui ne part pas revient avec sa raison', async () => {
  startTurn();
  await session.say('et après ?');
  refusal = 'cockpit arrêté';
  endTurn();
  await new Promise((resolve) => { setImmediate(resolve); });
  assert.deepEqual(session.state.returned, { text: 'et après ?', reason: 'cockpit arrêté' });
});

test('quitter la page laisse finir la réponse, puis ferme le flux et le signale', () => {
  startTurn();
  session.leave();
  assert.equal(live().closed, false);
  assert.equal(signalOf(session.state), 'answering');
  endTurn();
  assert.equal(live().closed, true);
  assert.equal(signalOf(session.state), 'unseen');
  session.enter('projet');
  assert.equal(signalOf(session.state), '');
});

test('quitter la page quand rien ne tourne ferme le flux', () => {
  session.leave();
  assert.equal(live().closed, true);
});

test('une demande pendant qu’on est ailleurs se voit', () => {
  startTurn();
  session.leave();
  live().push({ type: 'permission', request_id: 1, tool_call: {}, options: [], seq: 2 });
  assert.equal(signalOf(session.state), 'waiting');
});

test('changer de projet efface la conversation de l’autre', () => {
  startTurn();
  session.enter('autre');
  assert.equal(streams[0].closed, true);
  assert.equal(session.state.thread.exchanges.length, 0);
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

test('deux messages écrits pendant une réponse partent tous les deux', async () => {
  startTurn();
  await session.say('garde les photos de 2019');
  await session.say('et trie-les par date');
  endTurn();
  assert.deepEqual(sent.map(([text]) => text), ['garde les photos de 2019\n\net trie-les par date']);
});

test('changer de projet garde à chacun son brouillon et son message en attente', async () => {
  startTurn();
  await session.say('suite pour le premier');
  session.state.draft = 'brouillon du premier';
  session.leave();
  session.enter('autre');
  assert.equal(session.state.draft, '');
  assert.equal(session.state.returned, null);
  session.leave();
  session.enter('projet');
  assert.equal(session.state.draft, 'brouillon du premier');
  assert.equal(session.state.returned.text, 'suite pour le premier');
});

test('tant qu’une question attend, le flux reste ouvert, et se ferme quand elle est tranchée', () => {
  live().push({ type: 'question', task_id: 't', question_id: 'q', text: 'Bleu ?', seq: 1 });
  session.leave();
  assert.equal(live().closed, false);
  live().push({ type: 'question_resolved', task_id: 't', question_id: 'q', seq: 2 });
  assert.equal(live().closed, true);
});

