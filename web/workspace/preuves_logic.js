// Ce que dit la ligne d'une tâche dans le panneau « Preuves » : le verdict de son contrôle, en deux ou trois mots.

const OVER = new Set(['accepted', 'released', 'archived']);

// Le contrôle accepte des tests verts plus anciens que les derniers fichiers, et en avertit : la ligne le dit aussi.
const TESTS = {
  'acceptance.test_run_stale': 'tests à relancer',
  'acceptance.test_run_unchecked': 'tests non datés',
};

/** `{ cls, text, why }` : la couleur, le mot, et la phrase du contrôle quand il y en a une à lire. */
export function evidenceState({ status, gates: { ok, missing, checks = [] } }) {
  if (ok) {
    const tests = OVER.has(status) ? null : checks.find((check) => TESTS[check.id]);
    return tests ? { cls: 'warn', text: TESTS[tests.id], why: tests.message } : { cls: 'ok', text: 'validé', why: '' };
  }
  const n = missing.length;
  return n ? { cls: 'bad', text: `${n} manquant${n > 1 ? 's' : ''}`, why: '' } : { cls: 'warn', text: 'avertissement', why: '' };
}
