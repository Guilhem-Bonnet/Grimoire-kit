import assert from 'node:assert/strict';
import test from 'node:test';

import { evidenceState } from '../../web/workspace/preuves_logic.js';

const task = (gates, status = 'review') => ({ status, gates: { ok: true, missing: [], ...gates } });
const check = (id) => ({ id, severity: 'warning', message: 'pourquoi' });

test('le verdict se dit en un mot', () => {
  assert.deepEqual(evidenceState(task({})), { cls: 'ok', text: 'validé', why: '' });
  assert.equal(evidenceState(task({ ok: false, missing: ['evidence_pack'] })).text, '1 manquant');
  assert.equal(evidenceState(task({ ok: false, missing: ['evidence_pack', 'claim_ledger'] })).text, '2 manquants');
  assert.deepEqual(evidenceState(task({ ok: false })), { cls: 'warn', text: 'avertissement', why: '' });
});

test('des tests verts mais anciens, ou pas datés, ne passent pas pour un « validé »', () => {
  const stale = evidenceState(task({ checks: [check('autre'), check('acceptance.test_run_stale')] }));
  assert.deepEqual(stale, { cls: 'warn', text: 'tests à relancer', why: 'pourquoi' });
  assert.equal(evidenceState(task({ checks: [check('acceptance.test_run_unchecked')] })).text, 'tests non datés');
});

test('une tâche finie n’a plus rien à relancer', () => {
  for (const status of ['accepted', 'released', 'archived']) {
    assert.equal(evidenceState(task({ checks: [check('acceptance.test_run_stale')] }, status)).text, 'validé');
  }
});
