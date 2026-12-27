import assert from 'node:assert/strict';
import { test } from 'node:test';

import { assistantStep, blockedWords, isTechnicalView, messageWords, missingWords, requester, sinceWords, situation, stateWords, urgentPriority } from '../../web/workspace/spaces/travail-logic.js';

const NOW = Date.parse('2026-12-25T12:00:00');
const ago = (minutes) => new Date(NOW - minutes * 60000).toISOString();
const said = (task) => {
  const s = situation(task, NOW);
  return s.text + (s.since ? ` ${sinceWords(s.since, NOW)}` : '');
};

test('une durée se dit en mots courts', () => {
  assert.equal(sinceWords(ago(0), NOW), 'à l’instant');
  assert.equal(sinceWords(ago(12), NOW), 'il y a 12 min');
  assert.equal(sinceWords(ago(120), NOW), 'il y a 2 h');
  assert.equal(sinceWords(ago(60 * 72), NOW), 'il y a 3 j');
  assert.equal(sinceWords('', NOW), '');
});

test('qui a demandé : le nom écrit dans la tâche, jamais deviné', () => {
  assert.equal(requester({ owner: 'guilhem', created_at: ago(120) }, NOW), 'Demandée par guilhem, il y a 2 h');
  assert.equal(requester({ owner: 'assistant', created_at: ago(120) }, NOW), 'Demandée par l’assistant, il y a 2 h');
  assert.equal(requester({ owner: '', created_at: ago(120) }, NOW), 'Demandée il y a 2 h');
  assert.equal(requester({ owner: 'kit-dev' }, NOW), 'Demandée par kit-dev');
  assert.equal(requester({}, NOW), '');
});

test('une phrase dit ce qui se passe', () => {
  assert.equal(said({ board: 'ready' }), 'Pas encore commencée');
  assert.equal(said({ board: 'in_progress' }), 'Personne n’y travaille');
  assert.equal(said({ board: 'ready', presence: { state: 'none', queue_position: 2 } }), 'Pas encore commencée, numéro 2 dans la file');
  assert.equal(said({ board: 'in_progress', presence: { state: 'working', sign_at: ago(2) } }), 'En cours, dernière activité il y a 2 min');
  assert.equal(said({ board: 'in_progress', presence: { state: 'working' } }), 'En cours');
  assert.equal(said({ board: 'in_progress', presence: { state: 'silent', sign_at: ago(12) } }), 'Sans nouvelles depuis 12 min');
  assert.equal(said({ board: 'in_progress', presence: { state: 'silent' } }), 'Sans nouvelles');
  assert.equal(said({ board: 'ready', presence: { state: 'resume', retry_at: '2026-12-25T14:05:00' } }), 'Interrompue, reprend vers 14 h 05');
  assert.equal(said({ board: 'ready', presence: { state: 'resume' } }), 'Interrompue, reprendra dès que possible');
  assert.equal(said({ board: 'review' }), 'Fini, il reste à vérifier');
  assert.equal(said({ board: 'accepted', in_state_since: ago(120) }), 'Terminée il y a 2 h');
  assert.equal(said({ board: 'archived' }), 'Annulée');
});

test('ce qui bloque se dit avec sa raison', () => {
  const human = { board: 'blocked', status: 'waiting', waiting: { reason: 'human', question: { text: 'Fusionner ?' } } };
  assert.equal(said(human), 'Attend ta réponse : Fusionner ?');
  assert.equal(situation(human, NOW).role, 'waiting');
  assert.equal(said({ board: 'blocked', blocked_reason: 'clé absente' }), 'Bloquée : clé absente');
  assert.equal(said({ board: 'blocked' }), 'Bloquée : raison non écrite');
  assert.equal(said({ board: 'blocked', status: 'waiting', waiting: { reason: 'quota', until: '2026-12-25T14:05:00' } }), 'Interrompue, reprend vers 14 h 05');
  assert.equal(said({ board: 'blocked', status: 'waiting', waiting: { reason: 'ci' } }), 'Attend les vérifications automatiques');
  assert.equal(said({ board: 'blocked', status: 'waiting', waiting: { reason: 'paused', until: 'unknown' } }), 'En pause');
});

test('les vues de spécialiste sont techniques sauf celle qui est ouverte', () => {
  assert.equal(isTechnicalView('board4', 'board4'), false);
  assert.equal(isTechnicalView('liste', 'board4'), false);
  assert.equal(isTechnicalView('timeline', 'board4'), true);
  assert.equal(isTechnicalView('timeline', 'timeline'), false);
});

test('ce qui manque à une tâche à vérifier se dit sans jargon', () => {
  assert.equal(missingWords('review.receipt_missing', 'aucun reçu de revue'), 'Il manque une relecture');
  assert.equal(missingWords('review.receipt_unchecked', 'relue ; trop gros'), 'Relue. Ce projet est trop gros pour vérifier ici que rien n’a changé depuis');
  assert.equal(missingWords('autre', 'clé absente'), 'Clé absente');
});

test('seule une priorité haute ou critique se montre', () => {
  assert.equal(urgentPriority({ effective_priority: 'high' }), true);
  assert.equal(urgentPriority({ effective_priority: 'critical' }), true);
  assert.equal(urgentPriority({ effective_priority: 'medium' }), false);
  assert.equal(urgentPriority({}), false);
});

test('les colonnes fines ne sont qu’une précision du mot du tableau', () => {
  assert.deepEqual(stateWords('proposed'), ['À faire', 'Proposée']);
  assert.deepEqual(stateWords('ready'), ['À faire', 'Prête']);
  assert.deepEqual(stateWords('released'), ['Fait', 'Publiée']);
  assert.deepEqual(stateWords('review'), ['À vérifier', '']);
});

test('une seule tâche bloquée se nomme, plusieurs se comptent d’abord', () => {
  assert.equal(blockedWords(['Photo du pain']), 'Bloquée : Photo du pain');
  assert.equal(blockedWords(['Photo du pain', 'Ranger']), '2 bloquées : Photo du pain, Ranger');
  assert.equal(blockedWords(['A', 'B', 'C', 'D']), '4 bloquées : A, B, C, et 1 autre');
  assert.equal(blockedWords(['A', 'B', 'C', 'D', 'E']), '5 bloquées : A, B, C, et 2 autres');
});

test('plusieurs longs titres bloqués ne gardent que leurs premiers mots', () => {
  const long = 'Pilotage de la refonte du site : trois pages à relire';
  assert.equal(blockedWords([long]), `Bloquée : ${long}`);
  assert.equal(blockedWords([long, 'Ranger']), '2 bloquées : Pilotage de la refonte du site…, Ranger');
  assert.equal(blockedWords(['x'.repeat(40), 'Ranger']), `2 bloquées : ${'x'.repeat(32)}…, Ranger`);
});

test('la carte dit où en est un message, et se tait quand la tâche est finie', () => {
  const words = (board, counts) => messageWords({ board, ...counts })?.text ?? null;
  assert.equal(words('in_progress', { directives_pending: 2 }), 'Ton message attend d’être lu (2)');
  assert.equal(words('blocked', { directives_unacknowledged: 1 }), 'Ton message est arrivé, sans réponse (1)');
  assert.equal(words('ready', { directives_pending: 1 }), 'Ton message sera lu au départ');
  assert.equal(words('proposed', { directives_pending: 3 }), 'Tes 3 messages seront lus au départ');
  for (const board of ['accepted', 'released', 'archived']) assert.equal(words(board, { directives_pending: 3 }), null);
  assert.equal(words('in_progress', {}), null);
});

test('chaque tâche ouverte a une suite avec l’assistant, et le message la nomme', () => {
  const step = (board) => assistantStep({ id: 'GAO-1', title: 'Relire le menu', board });
  assert.equal(step('proposed').label, 'Confier à l’assistant');
  assert.deepEqual(step('ready'), step('proposed'));
  assert.equal(step('in_progress').label, 'Demander où ça en est');
  assert.equal(step('blocked').label, 'En parler à l’assistant');
  assert.match(step('review').message, /^Vérifie la tâche « Relire le menu » : .*range la preuve/);
  const technical = assistantStep({ id: 'GAO-1', title: 'Relire le menu', board: 'ready' }, { withId: true });
  assert.match(technical.message, /^Fais la tâche « Relire le menu » \(GAO-1\)\. /);
  for (const board of ['ready', 'in_progress', 'blocked']) assert.match(step(board).message, /la tâche « Relire le menu »[ .]/);
  for (const board of ['accepted', 'released', 'archived']) assert.equal(step(board), null);
});
