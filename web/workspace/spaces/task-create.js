// Travail › « Nouvelle tâche » (P35, maquette Travail : bouton primaire en tête).
//
// Le formulaire n'est dessiné par aucune maquette : il reprend la carte de la
// coque (style Douce — clair, arrondi, ombre douce, indigo seule couleur
// d'action) et les trois champs de `TaskService.add` que la CLI expose déjà :
// titre, critères d'acceptation (un par ligne), description. L'envoi passe par
// `api.taskAdd` → `POST /api/workspace/tasks/add` → `TaskService.add`, la même
// entrée que `grimoire task add` et l'outil MCP `task_add`.
//
// En portée « Tous les projets », le formulaire demande d'abord dans quel projet :
// il n'en devine jamais un. Le bouton n'est désactivé que quand le projet visé
// n'est plus résoluble (absent du registre, dossier disparu) — la raison est
// alors écrite à côté. Le retour est sur place : la tâche créée s'annonce avec
// un lien qui l'ouvre ; un refus garde le formulaire et dit pourquoi.
//
// L'état vit au niveau du module : un rafraîchissement du tableau redessine
// la carte sans perdre la saisie ni la confirmation.

import { actionStatus, failureText, icon, setActionStatus } from '../shell.js';
import { sessionOf } from '../assistant/session.js';
import { choiceName, openable } from '../project_choice.js';


const EMPTY = { open: false, project: '', preferred: '', title: '', acceptance: '', description: '' };
const state = { ...EMPTY, created: null, busy: false };


function el(tag, className, text, attrs) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
  return node;
}

/** Pourquoi le cockpit refuse ici d'ouvrir une tâche, ou `''` s'il le peut. */
export function newTaskBlockedReason(ctx) {
  if (ctx.host.readOnly) return 'Lecture seule : ce projet n’est pas ajouté à ce cockpit, ou son dossier a disparu.';
  return '';
}

/** Le bouton de tête « Nouvelle tâche », et la raison écrite quand il est désactivé. */
export function newTaskButton(ctx, { onToggle }) {
  const button = el('button', 'btn pri', null, { type: 'button', 'data-role': 'new-task' });
  button.append(icon('plus'), el('span', null, 'Nouvelle tâche'));
  const reason = newTaskBlockedReason(ctx);
  if (reason) {
    button.disabled = true;
    button.title = reason;
    const note = el('span', 'tc-reason', reason, { 'data-role': 'new-task-reason', id: 'tc-reason' });
    button.setAttribute('aria-describedby', 'tc-reason');
    return [button, note];
  }
  button.setAttribute('aria-expanded', String(state.open));
  button.addEventListener('click', () => {
    state.open = !state.open;
    onToggle();
  });
  return [button];
}

function confirmation(onOpen, onChange) {
  const { id, title, column, project, where } = state.created;
  const box = el('section', 'tc-card', null, { 'data-role': 'new-task-done', 'aria-label': 'Tâche créée' });
  const row = el('div', 'tc-done');
  const status = actionStatus(`Tâche créée${column ? ` dans « ${column} »` : ''}${where ? ` de ${where}` : ''} : ${title}`, 'ok');
  status.append(el('span', 'mono tech-only', ` ${id}`));
  const link = el('a', 'btn', null, {
    href: `#travail?task=${encodeURIComponent(id)}${project ? `&of=${encodeURIComponent(project)}` : ''}`, 'data-role': 'open-created',
  });
  link.append(icon('external'), el('span', null, 'Ouvrir la tâche'));
  link.addEventListener('click', (event) => { event.preventDefault(); onOpen(id, project); });
  const close = el('button', 'btn', 'Fermer', { type: 'button' });
  close.addEventListener('click', () => { state.created = null; onChange(); });
  row.append(status, link, close);
  box.append(row);
  return box;
}

/** Pour qui ne sait pas quoi écrire : l'assistant pose les questions et crée la tâche avec la personne. */
function talkInstead(ctx, askWhere) {
  const line = el('p', 'tc-sub', 'Tu ne sais pas quoi écrire ? ');
  const talk = el('button', 'tc-talk', 'Parles-en à l’assistant', { type: 'button', 'data-role': 'new-task-talk' });
  talk.addEventListener('click', () => {
    if (!askWhere()) return;
    const wish = state.title.trim();
    sessionOf(state.project || ctx.host.project).prepare(`Aide-moi à créer une tâche${wish ? ` : ${wish}` : ''}. Pose-moi une question à la fois.`);
    if (state.project) ctx.scope.set(state.project, '#assistant'); else ctx.goto('assistant');
  });
  line.append(talk);
  return line;
}

/** « Dans quel projet ? » : aucun choisi d'avance, sauf celui que le tableau filtre, ou s'il n'y en a qu'un. */
function projectField(projects, preferred) {
  const select = el('select', null, null, { name: 'project', 'data-role': 'new-task-project' });
  const known = (wanted) => projects.some(({ slug }) => slug === wanted);
  if (preferred !== state.preferred) { // le filtre vient de changer : il ne défait que son propre choix
    if (known(preferred)) state.project = preferred;
    else if (state.project === state.preferred) state.project = '';
    state.preferred = preferred;
  }
  if (!known(state.project)) state.project = projects.length === 1 ? projects[0].slug : '';
  if (!state.project) select.append(new Option(projects.length ? 'Choisis un projet' : 'Aucun projet à ouvrir', ''));
  for (const project of projects) select.append(new Option(choiceName(project, projects), project.slug, false, project.slug === state.project));
  return select;
}

/** `projects` : ceux de la vue « Tous les projets », `null` quand un seul est ouvert. */
function form(ctx, { projects, preferred, onCreated, onChange, columnLabel }) {
  const card = el('section', 'tc-card', null, { 'data-role': 'new-task-form', 'aria-label': 'Nouvelle tâche' });
  const status = actionStatus();
  const where = projects && projectField(projects, preferred());
  if (!projects) state.project = '';
  /** Vrai dès qu'un projet est connu ; sinon la page le demande et y met le curseur. */
  const askWhere = () => {
    if (!where || state.project) return true;
    setActionStatus(status, 'Choisis d’abord le projet.', 'bad');
    where.focus();
    return false;
  };
  card.append(
    el('h3', null, 'Nouvelle tâche'),
    el('p', 'tc-sub', projects ? 'Elle s’ajoute dans « À faire ».' : `Elle s’ajoute à ${ctx.scope.name}, dans « À faire ».`),
    talkInstead(ctx, askWhere),
    el('p', 'tc-sub tech-only', 'Même entrée que grimoire task add.'),
  );
  const body = el('form', 'tc-form', null, { novalidate: '' });
  const field = (label, hint, control) => {
    const wrap = el('label');
    const lbl = el('span', 'tc-lbl', label);
    if (hint) lbl.append(' ', el('small', null, hint));
    wrap.append(lbl, control);
    return wrap;
  };
  const title = el('input', null, null, {
    type: 'text', name: 'title', 'data-role': 'new-task-title', autocomplete: 'off', placeholder: 'Exemple : ajouter une page de contact',
  });
  title.value = state.title;
  const acceptance = el('textarea', null, null, {
    name: 'acceptance', 'data-role': 'new-task-acceptance', rows: '3', placeholder: 'Exemple : la page s’ouvre depuis le menu',
  });
  acceptance.value = state.acceptance;
  const description = el('textarea', null, null, {
    name: 'description', 'data-role': 'new-task-description', rows: '3', maxlength: '4000',
  });
  description.value = state.description;
  // Le filtre d'avant ce choix ne le défait plus, même si le tableau qu'il a demandé arrive après.
  where?.addEventListener('input', () => { state.preferred = preferred(); });
  for (const [node, key] of [[where, 'project'], [title, 'title'], [acceptance, 'acceptance'], [description, 'description']]) {
    if (!node) continue;
    node.dataset.focusKey = `new-task-${key}`; // une page qui se redessine rend la main au même champ
    node.addEventListener('input', () => {
      state[key] = node.value;
      // Un refus dit ce qui manque : dès qu'on corrige, il ne doit plus le prétendre.
      if (status.dataset.tone === 'bad') setActionStatus(status, '');
    });
  }
  const submit = el('button', 'btn pri', 'Créer la tâche', { type: 'submit', 'data-role': 'new-task-submit' });
  const cancel = el('button', 'btn', 'Annuler', { type: 'button' });
  submit.disabled = state.busy;
  cancel.addEventListener('click', () => {
    Object.assign(state, EMPTY);
    onChange();
  });
  body.addEventListener('submit', async (event) => {
    event.preventDefault();
    const criteria = acceptance.value.split('\n').map((line) => line.trim()).filter(Boolean);
    if (!askWhere()) return;
    if (!title.value.trim()) {
      setActionStatus(status, 'Dis d’abord ce que tu veux faire.', 'bad');
      title.focus();
      return;
    }
    if (!criteria.length) {
      setActionStatus(status, 'Écris au moins une chose qui montrera que c’est fait.', 'bad');
      acceptance.focus();
      return;
    }
    state.busy = true;
    submit.disabled = true;
    setActionStatus(status, 'Création…');
    ctx.dock.echo(`grimoire task add "${title.value.trim()}"` + criteria.map((c) => ` -a "${c}"`).join(''));
    try {
      const { project } = state;
      const task = await ctx.api.taskAdd({ title: title.value.trim(), acceptance: criteria, description: description.value, project });
      state.busy = false;
      if (ctx.signal.aborted) return;
      const chosen = (projects || []).find(({ slug }) => slug === project);
      Object.assign(state, EMPTY, {
        created: { id: task.id, title: task.title, column: columnLabel(task.board), project, where: chosen ? choiceName(chosen, projects) : '' },
      });
      onCreated(task, project);
    } catch (error) {
      state.busy = false;
      submit.disabled = false;
      setActionStatus(status, failureText(error), 'bad');
    }
  });
  const actions = el('div', 'tc-actions');
  actions.append(submit, cancel);
  if (where) body.append(field('Dans quel projet ?', null, where));
  body.append(
    field('Que veux-tu faire ?', null, title),
    field('Comment sauras-tu que c’est fait ?', 'une chose par ligne', acceptance),
    field('Autre chose à savoir ?', 'facultatif', description),
    actions,
    status,
  );
  card.append(body);
  // Le formulaire vient d'être ouvert : la première question sans réponse prend le focus.
  const first = where && !state.project ? where : title;
  if (!state.title) queueMicrotask(() => { if (first.isConnected && !card.contains(document.activeElement)) first.focus(); });
  return card;
}

/**
 * Ce que la tête du tableau pose sous elle : la confirmation de la dernière
 * création, puis le formulaire s'il est ouvert ; `null` s'il n'y a rien.
 * `projects` : ceux de la vue « Tous les projets » (le formulaire demande lequel), `null` quand un seul est ouvert ;
 * `preferred` : rend celui que la page filtre.
 */
export function newTaskBlock(ctx, { projects = null, preferred = () => '', onCreated, onOpen, onChange, columnLabel = (b) => b }) {
  const parts = [];
  if (state.created) parts.push(confirmation(onOpen, onChange));
  if (state.open && !newTaskBlockedReason(ctx)) {
    parts.push(form(ctx, { projects: projects && openable(projects), preferred, onCreated, onChange, columnLabel }));
  }
  if (!parts.length) return null;
  const wrap = el('div', null, null, { 'data-role': 'new-task-block' });
  wrap.style.display = 'flex';
  wrap.style.flexDirection = 'column';
  wrap.style.gap = 'var(--sp-3)';
  wrap.append(...parts);
  return wrap;
}
