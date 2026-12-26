// La logique pure de la navigation (lot « Cockpit simple ») : sans DOM, testée par `node --test`.
//
// Trois choses : résoudre un lien (ancien ou nouveau) vers sa rubrique, dire quelles rubriques d'un espace se
// montrent quand « Avancé » est replié, et lire les deux préférences gardées par NAVIGATEUR (clés sans projet).

export const TECHNICAL_KEY = 'grimoire.workspace.technical-details';
export const ADVANCED_KEY = 'grimoire.workspace.advanced-open';

/** Espace, rubrique ou ancien identifiant → la rubrique à monter. La rubrique d'abord : « Projets » et « Mémoire »
 *  portent le nom de leur espace, et leur onglet doit y ramener. Un espace rouvre sinon la dernière rubrique vue dans
 *  cette session, puis sa rubrique d'arrivée, puis la première. */
export function resolveSection(spaces, target, lastSection = {}, legacy = {}) {
  const sections = new Map();
  for (const space of spaces) for (const section of space.sections) sections.set(section.id, section);
  if (sections.has(target)) return sections.get(target);
  const space = spaces.find((s) => s.id === target);
  if (space) return sections.get(lastSection[space.id]) || sections.get(space.landing) || space.sections[0];
  return sections.get(legacy[target]) || spaces[0].sections[0];
}

/** Replié, le groupe « Avancé » ne montre que la rubrique ouverte : un lien direct garde son onglet. */
export function visibleSections(sections, open, current) {
  return sections.filter((section) => !section.advanced || open || section.id === current);
}

function readPref(storage, key) {
  try { return storage.getItem(key) === 'on'; } catch { return false; }
}

function writePref(storage, key, on) {
  try { storage.setItem(key, on ? 'on' : 'off'); } catch { /* navigation privée : le défaut tient */ }
}

export const technicalPref = (storage) => (readPref(storage, TECHNICAL_KEY) ? 'on' : 'off');
export const setTechnical = (storage, on) => writePref(storage, TECHNICAL_KEY, on);
export const advancedOpen = (storage) => readPref(storage, ADVANCED_KEY);
export const setAdvancedOpen = (storage, open) => writePref(storage, ADVANCED_KEY, open);

/** La barre du haut : le premier cran de repli (0 à 3) où `fits(cran)` dit que rien ne se chevauche. */
export function fitLevel(fits, max = 3) {
  for (let level = 0; level < max; level += 1) if (fits(level)) return level;
  return max;
}
