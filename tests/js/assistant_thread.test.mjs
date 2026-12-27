// Le fil de la conversation : des événements du serveur à ce que la page raconte.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  apply, createThread, doneSteps, endsBadly, firstAsk, hasFailed, isSpeaking, isWaiting, lastExchange, limitsOf, passages, remarksOf, runningStep, waitedFor, wentWell,
} from '../../web/workspace/assistant/thread.js';

/** Rejoue `events` à la suite ; chacun arrive une seconde après le précédent. */
function play(events, { thread = createThread(), hello = { thread: 'a', seq: 0 } } = {}) {
  apply(thread, { type: 'hello', seq: 0, state: hello }, 0);
  events.forEach((event, rank) => apply(thread, { seq: rank + 1, ...event }, (rank + 1) * 1000));
  return thread;
}

const user = (text) => ({ type: 'user', text, turn: true });
const update = (sessionUpdate, fields) => ({ type: 'update', update: { sessionUpdate, ...fields } });
const said = (text) => update('agent_message_chunk', { content: { type: 'text', text } });
const end = (reason = 'end_turn') => ({ type: 'turn_ended', stop_reason: reason });

test('un tour : le message, la réponse en morceaux, le coût, la durée', () => {
  const thread = play([user('salut'), { type: 'turn_started' }, said('Bon'), said('jour'),
    update('usage_update', { tokens: { input: 10, output: 5 }, cost: { amount: 0.01, currency: 'USD' } }), end()]);
  const exchange = lastExchange(thread);
  assert.equal(exchange.text, 'salut');
  assert.deepEqual(passages(exchange), ['Bonjour']);
  assert.equal(exchange.tokens, 15);
  assert.equal(exchange.cost, 0.01);
  assert.equal(exchange.endedAt - exchange.startedAt, 5000);
  assert.equal(thread.busy, false);
});

test('un bouton parle avec ses mots ; la consigne envoyée reste lisible à part', () => {
  const thread = play([{ ...user('Démarre le cadrage.'), sent: 'Applique la méthode, une question à la fois.' }, user('ok')]);
  assert.deepEqual(thread.exchanges.map(({ text, sent }) => [text, sent]),
    [['Démarre le cadrage.', 'Applique la méthode, une question à la fois.'], ['ok', '']]);
});

test('il est occupé dès le message, avant même que l’assistant ait démarré', () => {
  assert.equal(play([user('salut')]).busy, true);
});

test('un message qui n’ouvre pas de tour (consigne, décision) ne le dit pas occupé', () => {
  assert.equal(play([{ type: 'user', text: 'oui' }]).busy, false);
});

test('un assistant qui démarre dira son modèle : celui d’avant ne vaut plus', () => {
  const thread = play([{ type: 'ready' }, update('current_model_update', { model: 'grand' })]);
  assert.equal(thread.model, 'grand');
  apply(thread, { seq: 9, type: 'ready' }, 9000);
  assert.equal(thread.model, '');
});

test('la limite et le modèle d’un assistant ne valent pas pour un autre, et se retrouvent quand il revient', () => {
  const limit = update('limits_update', { overage: true });
  const thread = play([{ type: 'ready', host: 'claude' }, update('current_model_update', { model: 'grand' }), limit]);
  assert.equal(limitsOf(thread).overage, true);
  apply(thread, { seq: 9, type: 'host', host: 'copilot' }, 9000);
  assert.deepEqual([limitsOf(thread), thread.model, thread.agent], [null, '', 'asleep']);
  apply(thread, { seq: 10, type: 'ready', host: 'claude' }, 10000);
  assert.deepEqual([limitsOf(thread).overage, thread.agent], [true, 'ready']);
});

test('une action coupe la phrase : la suite est un nouveau passage', () => {
  const thread = play([user('va'), said('Je regarde.'), update('tool_call', { toolCallId: 't1', kind: 'read' }), said('Voilà.')]);
  assert.deepEqual(passages(lastExchange(thread)), ['Je regarde.', 'Voilà.']);
});

test('une action suit son cours, et seules les actions finies se comptent', () => {
  const thread = play([user('va'), update('tool_call', { toolCallId: 't1', kind: 'read', status: 'in_progress' })]);
  assert.equal(runningStep(lastExchange(thread)).call.kind, 'read');
  assert.equal(doneSteps(lastExchange(thread)).length, 0);
  apply(thread, { seq: 9, ...update('tool_call_update', { toolCallId: 't1', status: 'completed' }) }, 9000);
  assert.equal(runningStep(lastExchange(thread)), null);
  assert.equal(doneSteps(lastExchange(thread))[0].call.kind, 'read');
});

test('une action interrompue avec la réponse reste dans la liste, et le dit', () => {
  const thread = play([user('va'), update('tool_call', { toolCallId: 't1', kind: 'execute', status: 'in_progress' }), end('cancelled')]);
  assert.equal(doneSteps(lastExchange(thread))[0].call.status, 'interrupted');
});

test('chaque réponse garde qui l’a payée, même si l’abonnement s’épuise en route', () => {
  const thread = play([user('un'), { type: 'turn_started', paid_by: 'quota' }, update('usage_update', { tokens: {} }), end(),
    user('deux'), { type: 'turn_started', paid_by: 'quota' }, update('usage_update', { tokens: {}, overage: true }), end()]);
  assert.deepEqual(thread.exchanges.map(({ paidBy }) => paidBy), ['quota', 'overage']);
});

test('l’attente ne compte ni ses mots, ni le temps où c’est lui qui attend la personne', () => {
  const thread = play([user('va'), said('Alors'), { type: 'permission', request_id: 1, tool_call: {}, options: [] }]);
  assert.equal(waitedFor(thread, 90000), 0);
  apply(thread, { seq: 9, type: 'permission_resolved', request_id: 1 }, 90000);
  assert.equal(waitedFor(thread, 95000), 5);
});

test('les réponses laissées par les agents restent entières et séparées', () => {
  const thread = play([{ type: 'user', text: 'range' }, { type: 'reply', text: 'Je range.' }, { type: 'reply', text: 'C’est rangé.' }],
    { hello: { thread: 'a', seq: 3 } });
  assert.deepEqual(passages(lastExchange(thread)), ['Je range.', 'C’est rangé.']);
  assert.equal(lastExchange(thread).stop, 'answered', 'relue plus tard, elle ne passe pas pour coupée');
  apply(thread, { seq: 9, type: 'reply', actor: 'codeur', task_id: 'T-1', text: 'Et testé.' }, 9000);
  assert.equal(passages(lastExchange(thread)).at(-1), '**codeur** (T-1) : Et testé.', 'on sait qui répond, et sur quelle tâche');
});

test('un événement déjà vu ne compte pas deux fois (page reconnectée)', () => {
  const thread = play([user('salut'), said('Bonjour'), end()]);
  play([user('salut'), said('Bonjour'), end()], { thread, hello: { thread: 'a', seq: 3 } });
  assert.equal(thread.exchanges.length, 1);
  assert.deepEqual(passages(lastExchange(thread)), ['Bonjour']);
});

test('une autre conversation efface la précédente', () => {
  const thread = play([user('salut'), said('Bonjour'), end()]);
  apply(thread, { type: 'hello', seq: 0, state: { thread: 'b', seq: 0 } }, 0);
  assert.equal(thread.exchanges.length, 0);
});

test('l’historique se relit sans durée ni tour en cours', () => {
  const thread = play([user('salut'), said('Bonjour'), end()], { hello: { thread: 'a', seq: 3 } });
  assert.equal(thread.busy, false);
  assert.equal(lastExchange(thread).startedAt, null);
  assert.equal(lastExchange(thread).stop, 'end_turn');
});

test('une réponse coupée par l’arrêt du cockpit le dit, et ne demande plus rien', () => {
  const thread = play([user('salut'), said('Bon'), { type: 'permission', request_id: 1, tool_call: {}, options: [] }], { hello: { thread: 'a', seq: 3 } });
  assert.equal(lastExchange(thread).stop, 'interrupted');
  assert.equal(isWaiting(thread), false);
});

test('une demande attend la personne jusqu’à sa réponse ou la fin du tour', () => {
  const thread = play([user('va'), { type: 'permission', request_id: 7, tool_call: { kind: 'execute' }, options: [] }]);
  assert.equal(isWaiting(thread), true);
  apply(thread, { seq: 9, type: 'permission_resolved', request_id: '7' }, 9000);
  assert.equal(isWaiting(thread), false);
});

test('une question dont on ne sait pas si elle est réservée à la personne se confirme', () => {
  const asked = (question_id, fields) => ({ type: 'question', task_id: 'T', question_id, text: 'Bleu ?', ...fields });
  const { questions } = play([asked('dite libre', { reserved: false }), asked('réservée', { reserved: true }), asked('sans le dire')]);
  assert.deepEqual(questions.map(({ reserved }) => reserved), [false, true, true]);
});

test('les questions relues de l’historique ne reviennent pas : celles qui attendent sont données à l’ouverture', () => {
  const asked = { type: 'question', task_id: 'T', question_id: 'q', text: 'Bleu ou vert ?' };
  const thread = createThread();
  apply(thread, { type: 'hello', seq: 0, state: { thread: 'a', seq: 5 } }, 0);
  apply(thread, { seq: 0, ...asked, question_id: 'ouverte' }, 0);
  apply(thread, { seq: 1, ...asked, question_id: 'ancienne' }, 0);
  apply(thread, { seq: 6, ...asked, question_id: 'nouvelle' }, 0);
  assert.deepEqual(thread.questions.map((question) => question.question_id), ['ouverte', 'nouvelle']);
});

test('répondre à une question ne laisse pas la personne sans retour', () => {
  const thread = play([{ type: 'user', text: 'Bleu' }, { type: 'question_resolved', task_id: 'T', question_id: 'q' }]);
  assert.equal(lastExchange(thread).stop, 'noted');
});

test('les balises de la voix et du pilote ne s’affichent pas', () => {
  const thread = play([user('va'), { type: 'turn_started', spoken_token: 'k1' }, said('Fait. [[pilote:on]]')]);
  assert.deepEqual(passages(lastExchange(thread)), ['Fait.']);
});

const spoken = (id, fields = {}) => ({ type: 'voice_message', message: { id, ref: null, fixed: false, answered: false, ...fields } });

test('ce qu’il dirait à voix haute reste avec la réponse, la demande ou la question', () => {
  const thread = play([user('va'), { type: 'permission', request_id: 1 }, spoken('v1', { fixed: true })]);
  assert.equal(firstAsk(thread).voice.id, 'v1');
  assert.equal(lastExchange(thread).voice, null, 'l’annonce d’une demande n’est pas la réponse');
  apply(thread, { seq: 4, ...spoken('v2') }, 4000);
  apply(thread, { seq: 5, ...end() }, 5000);
  assert.equal(lastExchange(thread).voice.id, 'v2');
  apply(thread, { type: 'question', task_id: 'T', question_id: 'q', text: 'Bleu ?' }, 6000);
  apply(thread, spoken('v3', { ref: { task_id: 'T', question_id: 'q' } }), 6000);
  assert.equal(firstAsk(thread).voice.id, 'v3');
  apply(thread, spoken('v0', { answered: true }), 7000); // une vieille question d'entretien, tranchée par le message
  assert.equal(lastExchange(thread).voice.id, 'v2');
});

test('un message parlé relu de l’historique se distingue : le serveur l’a peut-être oublié', () => {
  assert.equal(lastExchange(play([user('va'), spoken('v1'), end()])).voice.lived, true);
  assert.equal(lastExchange(play([user('va'), spoken('v1'), end()], { hello: { thread: 'a', seq: 3 } })).voice.lived, false);
});

test('la mention d’une dictée est pour l’assistant, pas pour la personne', () => {
  const thread = play([user('bonjour\n\n(dictée vocale, erreurs de reconnaissance possibles)')]);
  assert.equal(lastExchange(thread).text, 'bonjour');
});

test('une erreur et une remarque se gardent à part de la réponse', () => {
  const thread = play([user('va'), { type: 'error', message: 'plus de mémoire' }, end('error')]);
  assert.deepEqual(remarksOf(lastExchange(thread)), [{ kind: 'error', text: 'plus de mémoire' }]);
  assert.deepEqual(passages(lastExchange(thread)), []);
});

test('il parle tant que les mots arrivent, puis il cherche', () => {
  const thread = play([user('va'), said('Alors')]);
  assert.equal(isSpeaking(thread, 2500), true);
  assert.equal(isSpeaking(thread, 9000), false);
});

test('ce que la mascotte permanente reçoit : occupé, demandes en attente, erreur, personne pour répondre', async () => {
  const { factsOf } = await import('../../web/workspace/assistant/session.js');
  const thread = createThread();
  apply(thread, { type: 'user', seq: 1, text: 'salut', turn: true, chantier: { titre: 'Dicter une idée' } }, 1000);
  assert.equal(thread.exchanges[0].chantier, 'Dicter une idée');
  apply(thread, { type: 'permission', seq: 2, request_id: 'r', options: [] }, 1000);
  assert.deepEqual(factsOf([{ thread, noAgent: false }]), { busy: true, waiting: 1, error: false, noAgent: false });
  apply(thread, { type: 'error', seq: 3, message: 'panne' }, 1000);
  apply(thread, { type: 'turn_ended', seq: 4, stop_reason: 'error' }, 1000);
  assert.deepEqual(factsOf([{ thread, noAgent: true }]), { busy: false, waiting: 0, error: true, noAgent: true });
  const other = { thread: { ...createThread(), questions: [{ id: 'T/q' }] }, noAgent: false };
  assert.deepEqual(factsOf([{ thread, noAgent: true }, other]), { busy: false, waiting: 1, error: false, noAgent: false },
    'la demande d’un projet passe avant l’erreur d’un autre');
});

const step = (id, status) => update('tool_call_update', { toolCallId: id, status });
const asks = (id, options) => ({ type: 'permission', request_id: 'r1', tool_call: { toolCallId: id }, options });
const CHOICES = [{ option_id: 'oui', kind: 'allow_once' }, { option_id: 'explain', kind: 'reject_once' }];

test('une action refusée n’a pas raté : elle n’a pas eu lieu', () => {
  const rows = [['oui', false], ['explain', true], [null, true]];
  for (const [option_id, declined] of rows) {
    const thread = play([user('x'), step('a', 'in_progress'), asks('a', CHOICES), { type: 'permission_resolved', request_id: 'r1', option_id }, step('a', 'failed'), end()]);
    const [done] = doneSteps(lastExchange(thread));
    assert.equal(Boolean(done.call.declined), declined, option_id);
    assert.equal(hasFailed(done), !declined);
  }
});

test('une action refusée puis acceptée, et qui rate, a bien raté', () => {
  const answered = (option_id) => ({ type: 'permission_resolved', request_id: 'r1', option_id });
  const thread = play([user('x'), step('a', 'in_progress'), asks('a', CHOICES), answered('explain'), asks('a', CHOICES), answered('oui'), step('a', 'failed'), end()]);
  assert.equal(hasFailed(doneSteps(lastExchange(thread))[0]), true);
});

test('la réponse à une question qui n’est pas une action n’en invente pas une', () => {
  const thread = play([user('x'), asks('folder-trust', CHOICES), { type: 'permission_resolved', request_id: 'r1', option_id: 'explain' }]);
  assert.deepEqual(lastExchange(thread).parts, []);
});

test('un échange finit mal sur une erreur ou sur une dernière action ratée, pas sur une action rattrapée', () => {
  const after = (...events) => endsBadly(lastExchange(play([user('x'), ...events])));
  assert.equal(after(step('a', 'failed'), end()), true);
  assert.equal(after(step('a', 'failed'), step('b', 'completed'), end()), false);
  assert.equal(after({ type: 'error', message: 'non' }, end('error')), true);
  assert.equal(after(said('Voilà.'), end()), false);
  assert.equal(endsBadly(null), false);
});

test('la mascotte ne fête que ce qui a marché du début à la fin', () => {
  const after = (...events) => wentWell(lastExchange(play([user('x'), ...events])));
  assert.equal(after(step('a', 'completed'), said('Voilà.'), end()), true);
  assert.equal(after(step('a', 'failed'), step('b', 'completed'), end()), false, 'une action ratée, même rattrapée');
  assert.equal(after(said('Voilà.'), end('cancelled')), false);
  assert.equal(after({ type: 'error', message: 'non' }, end()), false);
  assert.equal(wentWell(null), false);
});
