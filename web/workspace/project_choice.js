// « Quel projet ? » : en vue « Tous les projets », une page qui n'en concerne qu'un le demande au lieu d'en deviner un.

import { el } from './assistant/dom.js';

const nameOf = ({ name, slug }) => name || slug;

/** Un bouton par projet, qui appelle `pick(slug)`. Deux projets du même nom se distinguent par leur dossier. */
export function projectButtons(projects, pick) {
  const twins = (name) => projects.filter((project) => nameOf(project) === name).length > 1;
  return projects.map((project) => el('button', {
    type: 'button', class: 'btn', on: { click: () => pick(project.slug) },
    text: twins(nameOf(project)) ? `${nameOf(project)} (${project.path || project.slug})` : nameOf(project),
  }));
}
