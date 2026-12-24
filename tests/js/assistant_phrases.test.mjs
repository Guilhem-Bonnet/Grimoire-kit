// Ce que l'assistant écrit : des phrases simples, justes, sans rien inventer.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { bill, doing, limitNotice, modelName, needsReading, preparing, stopped, wants } from '../../web/workspace/assistant/phrases.js';

const at = (path) => ({ locations: [{ path }] });

test('ce qu’il fait et ce qu’il demande, par nature d’action', () => {
  assert.equal(doing({ kind: 'read', ...at('/projet/docs/plan.md') }), 'Je lis plan.md');
  assert.equal(doing({ kind: 'search', rawInput: { pattern: 'TODO' } }), 'Je cherche « TODO »');
  assert.equal(doing({ kind: 'fetch', rawInput: { url: 'https://www.exemple.fr/page' } }), 'Je consulte exemple.fr');
  assert.equal(doing({ kind: 'edit' }), 'Je modifie un fichier');
  assert.equal(wants({ kind: 'execute', title: 'Lister les fichiers' }), 'Je voudrais lancer cette commande');
  assert.equal(wants({ kind: 'delete', ...at('a.txt') }), 'Je voudrais supprimer a.txt');
});

test('un outil inconnu garde son nom, une question se pose telle quelle', () => {
  assert.equal(doing({ kind: 'other', title: 'mcp__calendrier' }), "J'utilise un outil : mcp__calendrier");
  assert.equal(wants({ kind: 'other', title: 'Fais-tu confiance à ce dossier ?' }), 'Fais-tu confiance à ce dossier ?');
});

test('avant de répondre, il arrive, relit ou réfléchit', () => {
  assert.equal(preparing('asleep', 0), 'J’arrive…');
  assert.equal(preparing('resuming', 0), 'Je relis notre conversation…');
  assert.equal(preparing('ready', 2), 'Je réfléchis…');
  assert.match(preparing('ready', 40), /grosse question/);
});

test('le coût dit la durée, les jetons et qui paie', () => {
  const exchange = { startedAt: 0, endedAt: 72000, tokens: 1200, cost: 0.034 };
  assert.match(bill(exchange, 'quota'), /^1 min 12 · 1\s200 jetons · compris dans ton abonnement$/);
  assert.match(bill(exchange, 'api'), /payé à l’usage : 0,03 \$$/);
  assert.match(bill({ ...exchange, cost: 0.001 }, 'api'), /moins de 0,01 \$$/);
  assert.equal(bill({ startedAt: null, endedAt: null, tokens: 0, cost: null }, 'quota'), '');
});

test('la limite ne se dit que quand elle compte', () => {
  assert.equal(limitNotice(null), '');
  assert.equal(limitNotice({ status: 'allowed', utilization: 0.4 }), '');
  assert.equal(limitNotice({ status: 'allowed_warning', window: 'five_hour', utilization: 0.91 }), 'Tu approches de ta limite de 5 heures : 91 % utilisés.');
  assert.match(limitNotice({ status: 'rejected', window: 'seven_day', resets_at: 4102444800 }), /^Tu as atteint ta limite de la semaine, retour .+ à \d\d:\d\d\.$/);
});

test('le nom d’un modèle se lit', () => {
  assert.equal(modelName('claude-opus-5-6[1m]'), 'Opus 5.6');
  assert.equal(modelName('claude-haiku-5-5-20261001'), 'Haiku 5.5');
  assert.equal(modelName('claude-sonnet-6-20270101'), 'Sonnet 6');
  assert.equal(modelName('gemini-4-neon'), 'gemini-4-neon');
  assert.equal(modelName(''), '');
});

test('une fin normale ne se commente pas, une fin coupée si', () => {
  assert.equal(stopped('end_turn'), '');
  assert.equal(stopped('cancelled'), 'Tu m’as arrêté.');
});

test('une réponse longue, une liste ou du code se lisent en colonne', () => {
  assert.equal(needsReading(['Bonjour.']), false);
  assert.equal(needsReading(['Deux choses :\n- la première\n- la seconde']), true);
  assert.equal(needsReading(['Lance :\n\n```\nmake\n```']), true);
  assert.equal(needsReading(['mot '.repeat(100)]), true);
});
