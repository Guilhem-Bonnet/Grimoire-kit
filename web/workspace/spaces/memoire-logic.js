// Mémoire : logique pure de la page (testée par `node --test`).

export const memoryCount = (n) => `${n} souvenir${n > 1 ? 's' : ''}`;

/** Combien de groupes de filtres (type, source, projet, date, remplacées) s'écartent du réglage de départ. */
export function activeFilters({ types, defaultTypes, kinds, allKinds, projects, allProjects, period, superseded }) {
  const sameTypes = types.size === defaultTypes.length && defaultTypes.every((t) => types.has(t));
  return [!sameTypes, kinds !== allKinds, projects !== allProjects, period !== 'all', superseded].filter(Boolean).length;
}
