// Le haut de la fiche d'un projet : où en est-on, en mots simples. Une phrase d'état, les tâches, Grimoire.

import { kitPhrase, phraseEtat, phraseTaches, tasksOf } from './apercu-logic.js';

function el(tag, className, textContent) {
  const node = document.createElement(tag);
  node.className = className;
  if (textContent !== undefined) node.textContent = textContent;
  return node;
}

function button(label, run, className = 'btn') {
  const node = el('button', className, label);
  node.type = 'button';
  node.addEventListener('click', run);
  return node;
}

/**
 * `{ node, pilotage, tasks, kit }` : chaque méthode redit sa ligne. Tant que le pilotage n'est pas lu, la phrase
 * d'état attend : rien n'est deviné. `onUpdate` ouvre l'aperçu de la mise à jour.
 */
export function renderApercu(ctx, { slug, counts, kit, onUpdate }) {
  const node = el('div', 'pl-apercu');
  const state = el('p', 'pl-etat', 'Lecture de l’état du projet…');
  state.setAttribute('role', 'status');
  const work = el('div', 'pl-ligne');
  const grimoire = el('div', 'pl-ligne');
  node.append(state, work, grimoire);
  const openWork = () => (ctx.scope.all ? ctx.scope.set(slug, '#travail') : ctx.goto('travail'));
  let pilot;
  let tasks = tasksOf(counts);

  const paintState = () => { if (pilot !== undefined) state.textContent = phraseEtat(pilot, tasks); };
  const view = {
    node,
    pilotage(next) { pilot = next; paintState(); },
    tasks(next) {
      tasks = tasksOf(next);
      const said = phraseTaches(tasks);
      work.replaceChildren(...(said
        ? [button(said, openWork, 'btn pl-taches')]
        : [el('span', '', 'Aucune tâche pour l’instant.'), button('Parler à l’assistant', () => ctx.goto('assistant'))]));
      paintState();
      return tasks;
    },
    kit(info, options) {
      const { text, action } = kitPhrase(info, options);
      // « Tout va bien » n'a pas de sens là où Grimoire n'est pas installé.
      state.hidden = Boolean(info) && !info.scaffolded;
      work.hidden = state.hidden;
      grimoire.replaceChildren(el('span', '', text), ...(action ? [button('Mettre à jour', onUpdate, 'btn pri')] : []));
    },
  };
  view.tasks(counts);
  view.kit(kit);
  return view;
}
