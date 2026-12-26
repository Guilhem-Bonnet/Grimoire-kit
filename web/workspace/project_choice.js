// « Quel projet ? » : en vue « Tous les projets », une page qui n'en concerne qu'un le demande au lieu d'en deviner un.

import { el } from './assistant/dom.js';

const nameOf = ({ name, slug }) => name || slug;

/** Les projets qu'on peut ouvrir : celui dont le dossier a disparu n'est jamais proposé. */
export const openable = (projects) => projects.filter((project) => project.exists !== false && !project.missing);

/** Le nom d'un projet dans une liste de choix. Deux projets du même nom se distinguent par leur dossier. */
export function choiceName(project, projects) {
  const twins = projects.filter((other) => nameOf(other) === nameOf(project)).length > 1;
  return twins ? `${nameOf(project)} (${project.path || project.slug})` : nameOf(project);
}

/** Un bouton par projet, qui appelle `pick(slug)`. */
export const projectButtons = (projects, pick) => projects.map((project) => el('button', {
  type: 'button', class: 'btn', text: choiceName(project, projects), on: { click: () => pick(project.slug) },
}));

/** Le bloc d'une page qui se règle projet par projet : `why` le dit, et choisir rouvre la même page pour ce projet. */
export async function projectQuestion(ctx, why) {
  const projects = openable((await ctx.api.projects()).projects || []);
  if (!projects.length) {
    return ctx.empty('Aucun projet pour l’instant.', 'Ajoute un projet pour commencer.', null, { label: 'Ajouter un projet', run: () => ctx.goto('projets') });
  }
  const block = ctx.empty('Quel projet ?', why);
  block.dataset.role = 'project-question';
  block.append(el('div', { class: 'empty-actions' }, ...projectButtons(projects, (slug) => ctx.scope.set(slug, location.hash))));
  return block;
}
