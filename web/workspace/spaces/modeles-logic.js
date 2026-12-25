// Réglages, Modèles : logique pure de la partie simple (testée par `node --test`).

/** Ce qui est déjà sur l'ordinateur, gratuit, et dont rien ne sort. */
export const localModels = (models) => models.filter((m) => m.egress === 'rien' && m.cost === 'gratuit-local');

// Le serveur ne signale pas les modèles de vectorisation : leur nom est le seul indice.
export const searchOnly = (name) => /embed|minilm|\bbge\b/i.test(name);

export const isAuthorized = (usages, key) => usages.some((u) => u.authorized.some((a) => a.key === key));

/** Jusque-là, les modèles se montrent sans rien déplier. */
export const FEW = 3;

/** Ceux qui servent, les autres, et combien de ces derniers savent discuter. */
export function splitLocals(models, usages) {
  const allowed = models.filter((m) => isAuthorized(usages, m.key));
  const others = models.filter((m) => !allowed.includes(m));
  return { allowed, others, count: others.filter((m) => !searchOnly(m.label)).length };
}

/** Les écritures qui autorisent (`on`) ou retirent *key* de chaque usage : une par usage qui change. */
export function autorisations(usages, key, on) {
  return usages.flatMap((usage) => {
    const kept = usage.authorized.filter((a) => a.detected).map((a) => ({ key: a.key, daily_cap_tokens: a.daily_cap_tokens }));
    const has = kept.some((a) => a.key === key);
    if (has === on) return [];
    const models = on ? [...kept, { key, daily_cap_tokens: null }] : kept.filter((a) => a.key !== key);
    return [{ usage: usage.id, models }];
  });
}
