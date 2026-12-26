// Les propositions d'un projet : ce que la page tire de chacune.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { citedFile, proposalFacts, proposalRequest } from '../../web/workspace/spaces/propositions-logic.js';

test('un lien cassé ouvre son fichier à la bonne ligne, même sous Windows', () => {
  const repair = (ref) => citedFile({ artifact_type: 'repair', artifact_ref: ref });
  assert.deepEqual(repair('docs/a.md:12 → b.md'), { file: 'docs/a.md', line: 12 });
  assert.deepEqual(repair('C:\\p\\a.md:3 → b.md'), { file: 'C:\\p\\a.md', line: 3 });
  assert.equal(repair('hooks: cassés'), null);
  assert.equal(repair(undefined), null);
  assert.equal(citedFile({ artifact_type: 'agent', artifact_ref: 'docs/a.md:12 → b.md' }), null);
});

test('le détail technique tait ce qui manque', () => {
  assert.equal(proposalFacts({ slug: 'agent-seo', count: 2, carrier_reason: 'aucun porteur' }), 'agent-seo · vue 2 fois · aucun porteur');
  assert.equal(proposalFacts({ slug: 'agent-seo', count: 1 }), 'agent-seo · vue 1 fois');
});

test('la demande à l’assistant dit de quoi il s’agit et retient sa main', () => {
  const request = proposalRequest({ slug: 'repair-a', title: 'Un lien cassé dans docs/a.md:12', what: 'Il mène à b.md, qui n’existe plus.' });
  assert.match(request, /^Un lien cassé dans docs\/a\.md:12\. Il mène à b\.md, qui n’existe plus\. /);
  assert.match(request, /Ne change rien avant ma réponse\. \(Proposition repair-a\)$/);
});
