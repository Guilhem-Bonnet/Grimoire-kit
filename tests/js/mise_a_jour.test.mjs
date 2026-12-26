// Mettre à jour un projet : ce que l'écran dit, sans mot de la machine.
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  emptyPreview, previewPhrase, resultView, reviewRequest, stepView, versionChange, waitsForAnswer,
} from '../../web/workspace/spaces/mise-a-jour-logic.js';

const STEPS = ['backup', 'preview', 'orphans', 'apply', 'overrides', 'memory', 'needs-hosts', 'verify', 'destructive'];
const STATES = ['fait', 'proposition', 'sauté', 'erreur', 'checkpoint en attente'];
const MACHINE_WORDS = /checkpoint|orphelin|override|kit|flow|run\b|destructi|orphan/i;

test('chaque étape et chaque état se lisent sans mot de la machine', () => {
  for (const id of STEPS) {
    for (const status of STATES) {
      const { label, word } = stepView({ id, status });
      assert.doesNotMatch(`${label} ${word}`, MACHINE_WORDS);
      assert.notEqual(label, id);
      assert.notEqual(word, status);
    }
  }
});

test('un aperçu ne dit pas qu’une étape a manqué', () => {
  assert.equal(stepView({ id: 'apply', status: 'sauté' }, { dryRun: true }).word, 'pas jouée dans l’aperçu');
  assert.equal(stepView({ id: 'apply', status: 'sauté' }).word, 'pas atteinte');
  assert.equal(stepView({ id: 'backup', status: 'fait' }, { dryRun: true }).word, 'faite');
});

test('la version ne se répète pas quand elle ne change pas', () => {
  assert.equal(versionChange({ upVersion: '3.139.0', installed: '3.140.0' }), '3.139.0 → 3.140.0');
  assert.equal(versionChange({ upVersion: '3.140.0', installed: '3.140.0' }), '3.140.0');
  assert.equal(versionChange({ installed: '3.140.0' }), '3.140.0');
  assert.equal(versionChange(null), '');
});

test('sans fichier à écrire, il n’y a rien à confirmer, sauf une version neuve à noter', () => {
  const same = { upVersion: '3.140.0', installed: '3.140.0' };
  assert.match(emptyPreview(same, { categories: [] }).phrase, /^Rien à faire/);
  assert.equal(emptyPreview(same, { categories: [{ id: 'agents' }] }), null);
  assert.equal(emptyPreview({ upVersion: '3.139.0', installed: '3.140.0' }, { categories: [] }), null);
  assert.equal(emptyPreview(same, { categories: [], assistants: ['.claude/agents/a.md'] }), null);
});

test('sans fichier à écrire, une mise à jour qui attend une réponse se reprend', () => {
  const view = emptyPreview({ upVersion: '3.140.0', installed: '3.140.0' }, { categories: [] }, true);
  assert.match(view.phrase, /attend ta réponse/);
  assert.equal(view.optional, false);
});

test('l’aperçu dit que rien n’est écrit, ou pourquoi il a échoué', () => {
  assert.match(previewPhrase({ ok: true }), /^Rien n’est encore écrit/);
  assert.equal(previewPhrase({ ok: false, error: 'disque plein' }), 'L’aperçu a échoué : disque plein.');
  assert.equal(previewPhrase({ ok: false, error: 'Disque plein.' }), 'L’aperçu a échoué : Disque plein.');
  assert.equal(previewPhrase({ ok: false }), 'L’aperçu a échoué.');
});

test('une mise à jour finie tient en une phrase', () => {
  assert.deepEqual(resultView({ ok: true, state: 'completed' }), { lines: ['C’est fait : Grimoire est à jour dans ce projet.'], toRemove: [] });
});

test('ce qui a été rangé et ce qui attend se compte au singulier et au pluriel', () => {
  const one = resultView({ ok: true, state: 'completed', moved: ['a'], proposals: [{ slug: 'p' }] }).lines;
  assert.deepEqual(one.slice(1), ['1 ancien fichier de Grimoire rangé avec la sauvegarde.', '1 proposition t’attend plus bas.']);
  const two = resultView({ ok: true, state: 'completed', moved: ['a', 'b'], proposals: [{}, {}] }).lines;
  assert.deepEqual(two.slice(1), ['2 anciens fichiers de Grimoire rangés avec la sauvegarde.', '2 propositions t’attendent plus bas.']);
});

test('des fichiers à retirer sont montrés, et rien n’est supprimé sans réponse', () => {
  const result = { ok: true, state: 'upgraded-checkpoint-pending', removals: ['orphan:_grimoire/kit/a.md', 'orphan:_grimoire/kit/b.md'] };
  assert.ok(waitsForAnswer(result));
  const { lines, toRemove } = resultView(result);
  assert.deepEqual(toRemove, ['_grimoire/kit/a.md', '_grimoire/kit/b.md']);
  assert.match(lines.at(-1), /Rien n’est supprimé sans ta réponse/);
});

test('une liste illisible se dit, avec quoi faire', () => {
  const { lines, toRemove } = resultView({ ok: true, state: 'upgraded-checkpoint-pending', removals: [], removalsError: 'accès refusé' });
  assert.deepEqual(toRemove, []);
  assert.match(lines.at(-1), /accès refusé.*relance/);
});

test('un échec dit sa raison et garde les propositions déjà écrites', () => {
  const { lines } = resultView({ ok: false, state: 'upgraded-but-failed', error: 'un agent manque', proposals: [{ slug: 'p' }] });
  assert.equal(lines[0], 'La mise à jour n’est pas allée au bout : un agent manque.');
  assert.equal(lines[1], '1 proposition t’attend plus bas.');
});

test('le message à l’assistant nomme ce qui attend et retient sa main', () => {
  const message = reviewRequest('WFI-project-upgrade-007');
  assert.match(message, /WFI-project-upgrade-007/);
  assert.match(message, /N’applique rien avant ma réponse/);
});
