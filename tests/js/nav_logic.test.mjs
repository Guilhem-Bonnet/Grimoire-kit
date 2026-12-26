// Navigation de la coque : anciens liens, groupe « Avancé », préférence des détails techniques.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  advancedOpen, fitLevel, resolveSection, setAdvancedOpen, setTechnical, technicalPref, visibleSections,
} from '../../web/workspace/nav_logic.js';

const space = (id, sections, extra = {}) => {
  const out = { id, sections, ...extra };
  for (const s of sections) s.space = out;
  return out;
};
const SPACES = [
  space('assistant', [{ id: 'assistant' }]),
  space('travail', [{ id: 'travail' }]),
  space('flotte', [{ id: 'flotte' }, { id: 'en-direct' }, { id: 'projets' }]),
  space('configuration', [
    { id: 'modeles' }, { id: 'depenses' }, { id: 'preferences' },
    { id: 'hotes', advanced: true }, { id: 'fichiers', advanced: true },
  ], { landing: 'modeles' }),
];
const LEGACY = { piloter: 'flotte', source: 'fichiers' };
const go = (target, last = {}) => {
  const section = resolveSection(SPACES, target, last, LEGACY);
  return [section.space.id, section.id];
};

test('les anciens liens ouvrent toujours la bonne page', () => {
  assert.deepEqual(go('flotte'), ['flotte', 'flotte']);
  assert.deepEqual(go('hotes'), ['configuration', 'hotes']);
  assert.deepEqual(go('projets'), ['flotte', 'projets']);
  assert.deepEqual(go('piloter'), ['flotte', 'flotte']);
  assert.deepEqual(go('source'), ['configuration', 'fichiers']);
  assert.deepEqual(go('inconnu'), ['assistant', 'assistant']);
});

test('Réglages arrive sur Modèles, puis rouvre la dernière rubrique vue', () => {
  assert.deepEqual(go('configuration'), ['configuration', 'modeles']);
  assert.deepEqual(go('configuration', { configuration: 'depenses' }), ['configuration', 'depenses']);
});

test('une page qui porte le nom de son espace reste atteignable après une autre', () => {
  assert.deepEqual(go('flotte', { flotte: 'projets' }), ['flotte', 'flotte']);
});

test('groupe replié : la rubrique ouverte reste visible, les autres non', () => {
  const sections = SPACES[3].sections;
  const ids = (open, current) => visibleSections(sections, open, current).map((s) => s.id);
  assert.deepEqual(ids(false, 'modeles'), ['modeles', 'depenses', 'preferences']);
  assert.deepEqual(ids(false, 'hotes'), ['modeles', 'depenses', 'preferences', 'hotes']);
  assert.deepEqual(ids(true, 'modeles'), ['modeles', 'depenses', 'preferences', 'hotes', 'fichiers']);
});

function store(initial = {}) {
  const data = { ...initial };
  return { getItem: (k) => (k in data ? data[k] : null), setItem: (k, v) => { data[k] = String(v); } };
}

test('« Avancé » est replié par défaut et se souvient de son état', () => {
  const s = store();
  assert.equal(advancedOpen(s), false);
  setAdvancedOpen(s, true);
  assert.equal(advancedOpen(s), true);
  setAdvancedOpen(s, false);
  assert.equal(advancedOpen(s), false);
});

test('les détails techniques sont éteints par défaut, gardés par navigateur', () => {
  const s = store();
  assert.equal(technicalPref(s), 'off');
  setTechnical(s, true);
  assert.equal(technicalPref(s), 'on');
  setTechnical(s, false);
  assert.equal(technicalPref(s), 'off');
});

test('sans stockage (navigation privée), les défauts tiennent', () => {
  const broken = { getItem: () => { throw new Error('non'); }, setItem: () => { throw new Error('non'); } };
  assert.equal(technicalPref(broken), 'off');
  assert.equal(advancedOpen(broken), false);
  setTechnical(broken, true);
  setAdvancedOpen(broken, true);
});

test('la barre se resserre seulement autant qu’il faut', () => {
  assert.equal(fitLevel((level) => level >= 0), 0);
  assert.equal(fitLevel((level) => level >= 1), 1);
  assert.equal(fitLevel(() => false), 3);
});

test('sans stockage du tout, les préférences gardent leur défaut sans lever', () => {
  assert.equal(technicalPref(null), 'off');
  assert.equal(advancedOpen(null), false);
  setTechnical(null, true);
  setAdvancedOpen(null, true);
});
