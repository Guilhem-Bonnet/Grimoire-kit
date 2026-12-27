// Des pages simples : la phrase d'état des Projets, les tâches, les filtres de la Mémoire, les modèles locaux, la ligne de l'Assistant.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { kitPhrase, phraseEtat, phraseTaches } from '../../web/workspace/spaces/apercu-logic.js';
import { availableGestures } from '../../web/workspace/spaces/pilotage-logic.js';
import { activeFilters, memoryCount, souvenirTitle } from '../../web/workspace/spaces/memoire-logic.js';
import { autorisations, isAuthorized, localModels, searchOnly, splitLocals } from '../../web/workspace/spaces/modeles-logic.js';
import { restLine } from '../../web/workspace/assistant/phrases.js';

const pilotage = (extra = {}) => ({
  pause: { project: null, machine: null }, breaker: { open: false, failures: 0 }, timer: { installed: false }, ...extra,
});
const since = new Date(2026, 0, 5, 14, 5).toISOString();

test('tout va bien : la phrase dit si quelque chose se lance tout seul', () => {
  assert.equal(phraseEtat(pilotage(), {}), 'Tout va bien. Rien ne se lance tout seul : Grimoire attend tes demandes.');
  assert.equal(phraseEtat(pilotage({ timer: { installed: true } }), {}), 'Tout va bien. Des tâches se lancent toutes seules.');
});

test('une seule phrase, la plus importante d’abord : blocage, pause, tâche bloquée, tâches en cours', () => {
  const all = pilotage({ breaker: { open: true, failures: 3 }, pause: { project: { since }, machine: null } });
  assert.equal(phraseEtat(all, { inProgress: 2, blocked: 1 }), 'Bloqué après 3 échecs de suite.');
  assert.equal(phraseEtat({ ...all, breaker: { open: false } }, { inProgress: 2 }), 'En pause depuis 14 h 05.');
  assert.equal(phraseEtat(pilotage(), { inProgress: 2, blocked: 1 }), 'Une tâche est bloquée.');
  assert.equal(phraseEtat(pilotage(), { inProgress: 2 }), '2 tâches en cours.');
  assert.equal(phraseEtat(pilotage(), { inProgress: 1 }), '1 tâche en cours.');
});

test('sans échec compté, pause machine ou lecture ratée : rien n’est inventé', () => {
  assert.equal(phraseEtat(pilotage({ breaker: { open: true, failures: 0 } }), {}), 'Les lancements sont bloqués.');
  assert.equal(phraseEtat(pilotage({ pause: { project: null, machine: {} } }), {}), 'En pause.');
  assert.equal(phraseEtat(null, {}), 'Impossible de savoir si tout va bien : la lecture a échoué.');
});

test('les tâches : les zéros ne s’affichent pas', () => {
  assert.equal(phraseTaches({ todo: 2, inProgress: 1, review: 1 }), '2 à faire, 1 en cours, 1 à vérifier');
  assert.equal(phraseTaches({ todo: 0, inProgress: 0, review: 3, blocked: 1 }), '1 bloquée, 3 à vérifier');
  assert.equal(phraseTaches({}), '');
});

test('Grimoire : à jour, en retard, absent ou illisible', () => {
  assert.equal(kitPhrase({ scaffolded: true, upToDate: true }).text, 'Grimoire est à jour.');
  assert.deepEqual(kitPhrase({ scaffolded: true, upToDate: false }), { text: 'Une mise à jour est disponible.', action: true });
  assert.equal(kitPhrase({ scaffolded: true, upToDate: false }, { pending: true }).text, 'Une mise à jour attend ta décision.');
  assert.equal(kitPhrase({ scaffolded: false }).text, 'Grimoire n’est pas installé dans ce projet.');
  assert.equal(kitPhrase(null).text, 'Impossible de lire l’état de Grimoire ici.');
});

test('les gestes d’arrêt sont techniques tant que rien ne tourne', () => {
  const tech = (running, state = pilotage()) => (
    availableGestures(state, 'project', { running }).filter((g) => g.tech).map((g) => g.id));
  assert.deepEqual(tech(false), ['drain', 'hold', 'trip']);
  assert.deepEqual(tech(true), ['trip']);
  assert.deepEqual(tech(false, pilotage({ timer: { installed: true } })), ['hold', 'trip'], 'quelque chose peut partir : la pause se montre');
  assert.ok(!availableGestures(pilotage(), 'row').some((g) => g.tech), '« Tous les projets » garde la pause');
  assert.equal(availableGestures(pilotage(), 'project').find((g) => g.id === 'hold').label, 'Tout arrêter');
  const open = availableGestures(pilotage({ breaker: { open: true } }), 'project').find((g) => g.id === 'reset');
  assert.ok(!open.tech, 'débloquer reste visible');
});

test('le souvenir d’une tâche commence par son nom, pas par son identifiant', () => {
  const said = (title) => souvenirTitle({ title });
  assert.equal(said('Tâche GAO-photo-001 (Photo du pain) bloquée : Il manque la photo'), '« Photo du pain » bloquée : Il manque la photo');
  assert.equal(said('Leçon de GAO-soupe-002 (Ajouter une soupe (froide)) : la servir à la fin'), '« Ajouter une soupe (froide) » : la servir à la fin');
  assert.equal(said('Tâche GAO-photo-001 (Refaire toutes les photos du menu (pain et…'), '« Refaire toutes les photos du menu (pain et… »');
  assert.equal(said('Tâche GAO-photo-001 (Refaire les photos (PR #7))…'), '« Refaire les photos (PR #7… »');
  assert.equal(said('Tâche ménagère : ranger la cuisine'), 'Tâche ménagère : ranger la cuisine');
  assert.equal(said('Tâche ménagère : ranger (la cuisine…'), 'Tâche ménagère : ranger (la cuisine…');
  assert.equal(souvenirTitle({ text: 'On sale à la fin.' }), 'On sale à la fin.');
  assert.equal(souvenirTitle({}), '(entrée vide)');
});

test('la Mémoire compte des souvenirs, et les groupes de filtres changés', () => {
  assert.equal(memoryCount(1), '1 souvenir');
  assert.equal(memoryCount(12), '12 souvenirs');
  const base = { types: new Set(['a', 'b']), defaultTypes: ['a', 'b'], kinds: 2, allKinds: 2, projects: 1, allProjects: 1, period: 'all', superseded: false };
  assert.equal(activeFilters(base), 0);
  assert.equal(activeFilters({ ...base, types: new Set(['a']), period: '7', superseded: true }), 3);
  assert.equal(activeFilters({ ...base, types: new Set(['a', 'c']), kinds: 1, projects: 0 }), 3);
});

const model = (key, extra = {}) => ({ key, label: key, egress: 'rien', cost: 'gratuit-local', ...extra });
const usages = [
  { id: 'conversation', label: 'Conversation', authorized: [{ key: 'a', detected: true, daily_cap_tokens: 5 }] },
  { id: 'redaction', label: 'Rédaction', authorized: [{ key: 'gone', detected: false, daily_cap_tokens: null }] },
];

test('seuls les modèles gratuits dont rien ne sort sont proposés comme locaux', () => {
  const list = [model('a'), model('cloud', { egress: 'texte', cost: 'payant' }), model('loin', { egress: 'texte' })];
  assert.deepEqual(localModels(list).map((m) => m.key), ['a']);
});

test('un modèle de recherche dans la mémoire ne se propose pas pour discuter', () => {
  for (const name of ['nomic-embed-text:latest', 'mxbai-embed-large', 'bge-m3', 'all-minilm:l6']) assert.ok(searchOnly(name), name);
  for (const name of ['qwen2.5:7b', 'gpt-oss:20b', 'llama3.2:3b']) assert.ok(!searchOnly(name), name);
});

test('autoriser ou retirer réécrit chaque usage sans toucher aux autres autorisations détectées', () => {
  assert.deepEqual(autorisations(usages, 'b', true), [
    { usage: 'conversation', models: [{ key: 'a', daily_cap_tokens: 5 }, { key: 'b', daily_cap_tokens: null }] },
    { usage: 'redaction', models: [{ key: 'b', daily_cap_tokens: null }] },
  ]);
  assert.deepEqual(autorisations(usages, 'a', false), [{ usage: 'conversation', models: [] }]);
  assert.ok(isAuthorized(usages, 'a'));
  assert.ok(!isAuthorized(usages, 'b'));
});

test('la ligne de l’Assistant : ce qui se passe, et ce que ça coûte seulement s’il y a quelque chose', () => {
  assert.equal(restLine({ tokens: 0 }), 'Je ne démarre que quand tu m’écris.');
  assert.equal(restLine({ voice: true, tokens: null }), 'Je ne démarre que quand tu m’écris ou me parles.');
  assert.match(restLine({ tokens: 12400 }), /^Je ne démarre que quand tu m’écris\. Aujourd’hui : 12\s400 jetons\.$/);
});

test('les modèles de l’ordinateur : ceux qui servent d’abord, et seuls ceux qui discutent se comptent', () => {
  const models = [{ key: 'a', label: 'qwen2.5:7b' }, { key: 'b', label: 'nomic-embed-text' }, { key: 'c', label: 'gpt-oss:20b' }];
  const { allowed, others, count } = splitLocals(models, [{ id: 'conversation', authorized: [{ key: 'c' }] }]);
  assert.deepEqual(allowed.map((m) => m.key), ['c']);
  assert.deepEqual(others.map((m) => m.key), ['a', 'b']);
  assert.equal(count, 1);
});
