// Ce que l'assistant écrit : des phrases simples, justes, sans rien inventer.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  askedFor, bill, doing, hungUp, isNamed, limitNotice, modelName, needsReading, nobodyHere, onCall, preparing, sayElsewhere, stopped, voiceStage, wants, whatWasDone,
} from '../../web/workspace/assistant/phrases.js';

const at = (path) => ({ locations: [{ path }] });

test('ce qu’il fait et ce qu’il demande, par nature d’action', () => {
  assert.equal(doing({ kind: 'read', ...at('/projet/docs/plan.md') }), 'Je lis plan.md');
  assert.equal(doing({ kind: 'search', rawInput: { pattern: 'TODO' } }), 'Je cherche « TODO »');
  assert.equal(doing({ kind: 'fetch', rawInput: { url: 'https://www.exemple.fr/page' } }), 'Je consulte exemple.fr');
  assert.equal(doing({ kind: 'edit' }), 'Je modifie un fichier');
  assert.equal(wants({ kind: 'execute', title: 'Lister les fichiers' }), 'Je voudrais lancer une commande sur ton ordinateur');
  assert.equal(wants({ kind: 'delete', ...at('a.txt') }), 'Je voudrais supprimer a.txt');
});

test('créer, retoucher et remplacer un fichier ne se demandent pas pareil', () => {
  const write = (oldText, more = {}) => ({ kind: 'edit', content: [{ type: 'diff', path: 'docs/notes.md', oldText, newText: 'b' }], ...more });
  assert.equal(wants(write(null)), 'Je voudrais créer notes.md');
  assert.equal(wants(write('a')), 'Je voudrais modifier notes.md');
  assert.equal(wants(write('a', { replaces: true })), 'Je voudrais remplacer tout le contenu de notes.md');
  assert.equal(wants(write(null, { replaces: true })), 'Je voudrais remplacer tout le contenu de notes.md');
  const several = { kind: 'edit', content: ['a.py', 'b.py'].map((path) => ({ type: 'diff', path, oldText: 'x', newText: 'y' })) };
  assert.equal(wants(several), 'Je voudrais modifier 2 fichiers');
});

test('une demande ne se comprend que si elle nomme ce qu’elle fait, et à quoi', () => {
  const named = [{ title: 'Delete files' }, { kind: 'delete', ...at('a.txt') }, { kind: 'fetch', rawInput: { url: 'https://exemple.fr' } }];
  assert.deepEqual(named.map(isNamed), [true, true, true]);
  const unnamed = [{ toolCallId: 't1' }, at('a.txt'), { kind: 'delete' }, { kind: 'execute', ...at('a.txt') }, { kind: 'think' }];
  assert.deepEqual(unnamed.map(isNamed), [false, false, false, false, false]);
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

test('en appel, il dit où on en est', () => {
  assert.equal(onCall({ mode: 'listen' }), 'J’ouvre le micro');
  assert.equal(onCall({ mode: 'listen', micOpen: true }), 'Je t’écoute');
  assert.equal(onCall({ mode: 'listen', micOpen: true, again: true }), 'Je n’ai pas compris. Je t’écoute');
  assert.equal(onCall({ mode: 'transcribe' }), 'Je transcris');
  assert.equal(onCall({ mode: 'review', left: 3 }), 'J’envoie dans 3 s');
  assert.equal(onCall({ mode: 'think' }), 'Je réfléchis');
  assert.equal(onCall({ mode: 'speak' }), 'Je te réponds');
  assert.equal(onCall({ mode: 'ask' }), 'J’attends ta réponse');
  assert.equal(onCall({ mode: 'off' }), '');
});

test('il dit pourquoi il a raccroché, sauf quand c’est la personne', () => {
  assert.match(hungUp('focus'), /quitté la fenêtre/);
  assert.match(hungUp('silence'), /n’entendais plus rien/);
  assert.equal(hungUp('stop'), '');
  assert.equal(hungUp('escape'), '');
});

test('la voix : ce qui manque, et quoi faire, sans jamais nommer un fichier de réglages', () => {
  const said = (setup, more = {}) => voiceStage({ available: false, mode: 'text', reason: 'la voix est éteinte', ...more, setup: { missing: '', download_mb: 0, ...setup } });
  const stages = [
    ['off', said({})],
    ['off', said({ missing: 'model', download_mb: 500 })],
    ['preparing', said({ missing: 'model', download_mb: 500, preparing: true }, { mode: 'voice' })],
    ['failed', said({ missing: 'model', failure: 'disque plein' }, { mode: 'voice' })],
    ['engine', said({ missing: 'engine' }, { mode: 'voice' })],
    ['blocked', said({}, { mode: 'voice', reason: 'moteur inconnu' })],
    ['on', said({}, { available: true, mode: 'voice' })],
  ];
  for (const [stage, view] of stages) {
    assert.equal(view.stage, stage);
    assert.doesNotMatch(view.text, /yaml|interaction|undefined/);
  }
  assert.match(stages[1][1].text, /environ 500 Mo, une seule fois/);
  assert.match(said({ missing: 'model' }).text, /un modèle dont je ne connais pas le poids, une seule fois/, 'sans chiffre plutôt qu’un chiffre inventé');
  const theirs = said({ missing: 'model', model: 'quelqu-un/gros-modele', from_project: true }).text;
  assert.match(theirs, /«\squelqu-un\/gros-modele\s», que demande ce projet/, 'un modèle choisi par le projet se nomme avant le clic');
  assert.match(stages[3][1].text, /disque plein/);
  assert.match(stages[5][1].text, /moteur inconnu/);
});

test('le coût dit la durée, les jetons et qui paie', () => {
  const exchange = { startedAt: 0, endedAt: 72000, tokens: 1200, cost: 0.034 };
  assert.match(bill({ ...exchange, paidBy: 'quota' }), /^1 min 12 · 1\s200 jetons · compris dans ton abonnement$/);
  assert.match(bill({ ...exchange, paidBy: 'overage' }), /1\s200 jetons · en plus de ton abonnement : 0,03 \$$/);
  assert.match(bill({ ...exchange, paidBy: 'api' }), /payé à l’usage : 0,03 \$$/);
  assert.match(bill({ ...exchange, paidBy: 'api', cost: 0.001 }), /moins de 0,01 \$$/);
  assert.match(bill({ ...exchange, paidBy: '' }), /jetons$/);
  assert.equal(bill({ startedAt: null, endedAt: null, tokens: 0, cost: null, paidBy: 'quota' }), '');
});

test('une limite passée ne se dit plus, un abonnement dépassé toujours', () => {
  const limits = { status: 'rejected', window: 'five_hour', resets_at: 100 };
  assert.match(limitNotice(limits, 99000), /^Tu as atteint/);
  assert.equal(limitNotice(limits, 100000), '');
  assert.match(limitNotice({ status: 'allowed', overage: true }), /se paie en plus/);
});

test('une question du pilote dit de quel travail elle vient et pourquoi elle se pose', () => {
  assert.deepEqual(askedFor({ task_title: 'Publier', why: 'La version est prête.', kept: 'publication' }),
    ['Pour la tâche « Publier ».', 'La version est prête.', 'Je te le demande parce que : publication.']);
  assert.deepEqual(askedFor({ recommended: 'attendre' }), ['Recommandé : attendre']);
  assert.deepEqual(askedFor({}), []);
});

test('une autre conversation se dit par son projet', () => {
  assert.equal(sayElsewhere({ project: 'recettes', signal: 'waiting' }), 'L’assistant de « recettes » attend ta réponse.');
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
  assert.equal(needsReading(['a', 'b', 'c', 'd']), true, 'aucun passage ne se cache');
});

test('une action ratée se compte dans la ligne repliée', () => {
  assert.equal(whatWasDone(1, 0), 'Ce que j’ai fait : 1 action');
  assert.equal(whatWasDone(1, 1), 'Ce que j’ai fait : 1 action, ratée');
  assert.equal(whatWasDone(3, 1), 'Ce que j’ai fait : 3 actions, dont 1 ratée');
  assert.equal(whatWasDone(3, 2), 'Ce que j’ai fait : 3 actions, dont 2 ratées');
});

test('sans assistant, la phrase et les boutons parlent des mêmes', () => {
  assert.match(nobodyHere([]), /Il me faut un assistant installé/);
  assert.equal(nobodyHere(['Codex']), 'J’ai trouvé Codex sur cette machine : tu veux lui parler ?');
  assert.equal(nobodyHere(['Codex', 'Copilot']), 'J’ai trouvé Codex et Copilot sur cette machine : avec qui veux-tu parler ?');
});
