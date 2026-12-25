// Travail › « Nouvelle tâche » (P35, maquette Travail : bouton primaire en tête).
//
// Le formulaire n'est dessiné par aucune maquette : il reprend la carte de la
// coque (style Douce — clair, arrondi, ombre douce, indigo seule couleur
// d'action) et les trois champs de `TaskService.add` que la CLI expose déjà :
// titre, critères d'acceptation (un par ligne), description. L'envoi passe par
// `api.taskAdd` → `POST /api/workspace/tasks/add` → `TaskService.add`, la même
// entrée que `grimoire task add` et l'outil MCP `task_add`.
//
// Depuis le lot 1 de l'écriture multi-projets, le cockpit ouvre une tâche dans
// tout projet ENRÔLÉ, y compris un projet consulté depuis la Flotte. Le bouton
// n'est donc désactivé qu'en portée « Tous les projets » (il faut choisir une
// cible) ou quand le projet visé n'est plus résoluble (absent du registre,
// dossier disparu) — la raison est alors écrite à côté. Le retour est sur
// place : la tâche créée s'annonce avec un lien qui l'ouvre ; un refus garde
// le formulaire et dit pourquoi.
//
// L'état vit au niveau du module : un rafraîchissement du tableau redessine
// la carte sans perdre la saisie ni la confirmation.

import { actionStatus, failureText, icon, setActionStatus } from '../shell.js';
import { sessionOf } from '../assistant/session.js';


const state = { open: false, title: '', acceptance: '', description: '', created: null, busy: false };


function el(tag, className, text, attrs) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
  return node;
}

/** Pourquoi le cockpit refuse ici d'ouvrir une tâche, ou `''` s'il le peut. */
export function newTaskBlockedReason(ctx, portfolio) {
  if (portfolio) return 'Choisis un projet (en haut) : une tâche s’ouvre dans un projet, pas dans tous.';
  if (ctx.host.readOnly) return 'Lecture seule : ce projet n’est pas ajouté à ce cockpit, ou son dossier a disparu.';
  return '';
}

/** Le bouton de tête « Nouvelle tâche », et la raison écrite quand il est désactivé. */
export function newTaskButton(ctx, { portfolio, onToggle }) {
  const button = el('button', 'btn pri', null, { type: 'button', 'data-role': 'new-task' });
  button.append(icon('plus'), el('span', null, 'Nouvelle tâche'));
  const reason = newTaskBlockedReason(ctx, portfolio);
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
  const { id, title, column } = state.created;
  const box = el('section', 'tc-card', null, { 'data-role': 'new-task-done', 'aria-label': 'Tâche créée' });
  const row = el('div', 'tc-done');
  const status = actionStatus(`Tâche créée${column ? ` dans « ${column} »` : ''} : ${title}`, 'ok');
  status.append(el('span', 'mono tech-only', ` ${id}`));
  const link = el('a', 'btn', null, { href: `#travail?task=${encodeURIComponent(id)}`, 'data-role': 'open-created' });
  link.append(icon('external'), el('span', null, 'Ouvrir la tâche'));
  link.addEventListener('click', (event) => { event.preventDefault(); onOpen(id); });
  const close = el('button', 'btn', 'Fermer', { type: 'button' });
  close.addEventListener('click', () => { state.created = null; onChange(); });
  row.append(status, link, close);
  box.append(row);
  return box;
}

/** Pour qui ne sait pas quoi écrire : l'assistant pose les questions et crée la tâche avec la personne. */
function talkInstead(ctx) {
  const line = el('p', 'tc-sub', 'Tu ne sais pas quoi écrire ? ');
  const talk = el('button', 'tc-talk', 'Parles-en à l’assistant', { type: 'button', 'data-role': 'new-task-talk' });
  talk.addEventListener('click', () => {
    const wish = state.title.trim();
    sessionOf(ctx.host.project).prepare(`Aide-moi à créer une tâche${wish ? ` : ${wish}` : ''}. Pose-moi une question à la fois.`);
    ctx.goto('assistant');
  });
  line.append(talk);
  return line;
}

function form(ctx, onCreated, onChange, columnLabel) {
  const card = el('section', 'tc-card', null, { 'data-role': 'new-task-form', 'aria-label': 'Nouvelle tâche' });
  card.append(
    el('h3', null, 'Nouvelle tâche'),
    el('p', 'tc-sub', `Elle s’ajoute à ${ctx.scope.name}, dans « À faire ».`),
    talkInstead(ctx),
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
  const status = actionStatus();
  for (const [node, key] of [[title, 'title'], [acceptance, 'acceptance'], [description, 'description']]) {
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
    Object.assign(state, { open: false, title: '', acceptance: '', description: '' });
    onChange();
  });
  body.addEventListener('submit', async (event) => {
    event.preventDefault();
    const criteria = acceptance.value.split('\n').map((line) => line.trim()).filter(Boolean);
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
      const task = await ctx.api.taskAdd({ title: title.value.trim(), acceptance: criteria, description: description.value });
      state.busy = false;
      if (ctx.signal.aborted) return;
      Object.assign(state, {
        open: false, title: '', acceptance: '', description: '',
        created: { id: task.id, title: task.title, column: columnLabel(task.board) },
      });
      onCreated(task);
    } catch (error) {
      state.busy = false;
      submit.disabled = false;
      setActionStatus(status, failureText(error), 'bad');
    }
  });
  const actions = el('div', 'tc-actions');
  actions.append(submit, cancel);
  body.append(
    field('Que veux-tu faire ?', null, title),
    field('Comment sauras-tu que c’est fait ?', 'une chose par ligne', acceptance),
    field('Autre chose à savoir ?', 'facultatif', description),
    actions,
    status,
  );
  card.append(body);
  // Le formulaire vient d'être ouvert : le titre prend le focus.
  if (!state.title) queueMicrotask(() => { if (title.isConnected) title.focus(); });
  return card;
}

/**
 * Ce que la tête du tableau pose sous elle : la confirmation de la dernière
 * création, puis le formulaire s'il est ouvert ; `null` s'il n'y a rien.
 * `portfolio` ferme le formulaire (P02) sans perdre la saisie.
 */
export function newTaskBlock(ctx, { portfolio, onCreated, onOpen, onChange, columnLabel = (b) => b }) {
  const parts = [];
  if (state.created) parts.push(confirmation(onOpen, onChange));
  if (state.open && !newTaskBlockedReason(ctx, portfolio)) parts.push(form(ctx, onCreated, onChange, columnLabel));
  if (!parts.length) return null;
  const wrap = el('div', null, null, { 'data-role': 'new-task-block' });
  wrap.style.display = 'flex';
  wrap.style.flexDirection = 'column';
  wrap.style.gap = 'var(--sp-3)';
  wrap.append(...parts);
  return wrap;
}
