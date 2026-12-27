// Mémoire : logique pure de la page (testée par `node --test`).

export const memoryCount = (n) => `${n} souvenir${n > 1 ? 's' : ''}`;

/** Le titre d'un souvenir. Celui d'une tâche commence par son nom, même coupé : l'identifiant se lit dans la source de la fiche. */
export function souvenirTitle({ title, text }) {
  return (title || text || '(entrée vide)').replace(
    /^(?:Tâche|Leçon de) \S+ \((.+?)\)( bloquée| échouée| abandonnée)? : /,
    (_whole, name, verb) => `« ${name} »${verb || ''} : `,
  ).replace(/^(?:Tâche|Leçon de) \S+ \((.+?)\)*…$/, '« $1… »');
}

/** Combien de groupes de filtres (type, source, projet, date, remplacées) s'écartent du réglage de départ. */
export function activeFilters({ types, defaultTypes, kinds, allKinds, projects, allProjects, period, superseded }) {
  const sameTypes = types.size === defaultTypes.length && defaultTypes.every((t) => types.has(t));
  return [!sameTypes, kinds !== allKinds, projects !== allProjects, period !== 'all', superseded].filter(Boolean).length;
}
