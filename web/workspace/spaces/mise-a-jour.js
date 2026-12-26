// L'écran « Mettre à jour Grimoire » d'un projet : ce qui va changer, un bouton, le résultat.
//
// Rien n'est écrit dans le projet avant « Mettre à jour maintenant » ; ouvrir l'écran ne fait qu'une sauvegarde. Les étapes,
// les tableaux et les commandes sont des détails techniques (`tech-only`).
//
// API : `updateProject(project, confirm)`, puis `upgradeChanges()` et `upgradeDiff(path)`, en lecture.

import { el } from '../assistant/dom.js';
import { sessionOf } from '../assistant/session.js';
import { renderMarkdown, truncateMarkdown } from '../markdown.js';
import { badge, toType } from '../shell.js';
import {
  emptyPreview, previewPhrase, resultView, reviewRequest, stepView, versionChange, waitsForAnswer,
} from './mise-a-jour-logic.js';

/** Un rapport complet peut être très long ; le reste est sur le disque. */
const REPORT_LIMIT = 4000;

const lbl = (text) => el('div', { class: 'lbl', text });
const command = (words, slug) => `grimoire upgrade-flow run ${words}${slug ? ` # ${slug}` : ''}`;

function button(label, run, attributes = {}) {
  return el('button', { type: 'button', class: 'btn', text: label, on: { click: run }, ...attributes });
}

function card(title, className, ...content) {
  return el('section', { class: `pl-upcard ${className}` }, el('div', { class: 'pl-upcard-h' }, el('h3', { text: title })), ...content);
}

/** Une barre compacte : un trait par étape, son nom dessous ; l'état se lit aussi sans la couleur. */
function stepBar(nodes, options) {
  return el('ol', { class: 'pl-steps pl-nodes tech-only', 'aria-label': 'Étapes' }, ...nodes.map((node) => {
    const { label, word, tone } = stepView(node, options);
    return el('li', { title: `${label} : ${word}` },
      el('span', { class: 'pl-step-bar', 'data-tone': tone || null }),
      el('span', { class: 'pl-step-name', text: label }, el('span', { class: 'sr-only', text: ` : ${word}` })));
  }));
}

function table(headers, rows) {
  return el('div', { class: 'tbl-wrap' }, el('table', { class: 'tbl' },
    el('thead', {}, el('tr', {}, ...headers.map((text) => el('th', { text })))),
    el('tbody', {}, ...rows.map((cells) => el('tr', {}, ...cells.map((cell) => el('td', {}, cell)))))));
}

/** Ce que `grimoire up --dry-run` a répondu, étape par étape. */
function stepsCard(report) {
  const { previewTable } = report;
  if (!previewTable) {
    const { text, truncated } = truncateMarkdown(report.preview || report.output || '', REPORT_LIMIT);
    const body = el('div', { class: 'pl-markdown' });
    body.innerHTML = renderMarkdown(text);
    return card('Rapport', 'pl-report tech-only', body, truncated ? lbl('La suite est dans `_grimoire-output/upgrade/`.') : null);
  }
  const { steps, hosts } = previewTable;
  return card('Étape par étape', 'pl-preview-tables tech-only',
    table(['Étape', 'État', 'Détail'], steps.map((step) => [step.label, badge(step.statusLabel, step.tone), step.detail])),
    ...(hosts?.length ? [
      el('h4', { text: 'Fichiers des assistants' }),
      table(['Assistant', 'À écrire', 'Inchangés'], hosts.map((host) => [host.host, String(host.wouldWrite), String(host.unchanged)])),
    ] : []));
}

function diffView(unified) {
  const kind = (line) => (/^(\+\+\+|---|@@)/.test(line) ? 'hunk' : { '+': 'add', '-': 'del' }[line[0]] || null);
  return el('div', { class: 'pl-diff' }, ...unified.split('\n').filter(Boolean).map((line) => el('span', { class: kind(line), text: line })));
}

/** Un bouton qui déplie `body` ; `load` le remplit à la première ouverture. */
function unfold(head, body, load) {
  let loaded = !load;
  body.hidden = true;
  head.setAttribute('aria-expanded', 'false');
  head.addEventListener('click', async () => {
    body.hidden = !body.hidden;
    head.setAttribute('aria-expanded', String(!body.hidden));
    if (body.hidden || loaded) return;
    loaded = true;
    body.replaceChildren(lbl('Lecture…'));
    try {
      body.replaceChildren(...await load());
    } catch (error) {
      loaded = false;
      body.replaceChildren(lbl(`Impossible de lire ce fichier : ${error.message}`));
    }
  });
}

function fileEntry(ctx, file) {
  const head = el('button', { type: 'button', class: 'pl-file-head', 'data-path': file.path },
    el('span', { class: 'mono', title: file.path, text: file.path }),
    badge(file.label, file.status === 'nouveau' ? 'ok' : 'warn'),
    el('span', { class: 'lbl', text: `+${file.added} −${file.removed}` }));
  const body = el('div');
  unfold(head, body, async () => {
    const diff = await ctx.api.upgradeDiff(file.path);
    return [diffView(diff.unified), ...(diff.truncated ? [lbl('La suite est trop longue pour s’afficher ici.')] : [])];
  });
  return el('div', { class: 'pl-file' }, head, body);
}

function categoryBlock({ id, label, note }, entries) {
  const list = el('div', { class: 'pl-cat-files' }, ...entries);
  const see = el('button', { type: 'button', class: 'btn pl-cat-diff', 'data-category': id, 'aria-label': `Voir les fichiers : ${label}`, text: 'Voir' });
  unfold(see, list);
  return el('div', { class: 'pl-cat' },
    el('div', { class: 'pl-cat-row' },
      el('span', { class: 'pl-cat-title' }, el('b', { text: label }), el('span', { text: note })),
      badge(`${entries.length} fichier${entries.length > 1 ? 's' : ''}`, 'ok'), see),
    list);
}

const ASSISTANT_FILES = { id: 'assistants', label: 'Fichiers pour tes assistants', note: 'refaits à partir de tes agents' };

/** Une ligne par famille de fichiers ; ceux des assistants se recalculent, ils n'ont pas de différences à montrer. */
const changeBlocks = (ctx, { categories, assistants = [] }) => [
  ...categories.map((category) => categoryBlock(category, category.files.map((file) => fileEntry(ctx, file)))),
  ...(assistants.length ? [categoryBlock(ASSISTANT_FILES, assistants.map((path) => el('div', { class: 'pl-file mono', text: path })))] : []),
];

/** Les fichiers que la mise à jour écrirait, par famille ; le contenu d'un fichier ne se lit qu'au clic. */
function changesCard(ctx, onChanges) {
  const body = el('div', { class: 'pl-cats' }, el('div', { class: 'pl-cat-row' }, lbl('Je compare tes fichiers à la nouvelle version…')));
  ctx.api.upgradeChanges().then((view) => {
    const blocks = changeBlocks(ctx, view);
    body.replaceChildren(...(blocks.length
      ? blocks
      : [el('div', { class: 'pl-cat-row' }, el('span', { class: 'pl-cat-title', text: `Rien : tes ${view.unchanged} fichiers de Grimoire sont déjà à jour.` }))]));
    onChanges(view);
  }).catch((error) => {
    body.replaceChildren(el('div', { class: 'pl-cat-row' }, lbl(`Impossible de lister ce qui va changer : ${error.message}`)));
  });
  return card('Ce qui va changer', 'pl-changes', body);
}

/** Pose `request` dans la conversation du projet ; la personne la relit, puis l'envoie. */
export const askAssistant = (ctx, request) => button('Demander à l’assistant', () => {
  sessionOf(ctx.host.project).prepare(request);
  ctx.goto('assistant');
}, { 'data-role': 'ask-review' });

/** Une mise à jour attend une réponse : l'assistant l'explique, la personne décide. Là où on ne peut pas lui écrire, la commande. */
export function reviewHelp(ctx, runId) {
  const typed = toType(el('code', { class: 'mono', text: 'grimoire upgrade-flow review' }));
  if (ctx.host.readOnly) return typed;
  typed.classList.add('tech-only');
  return el('div', { class: 'pl-review' }, askAssistant(ctx, reviewRequest(runId)), typed);
}

/**
 * `{ node, open }`. `waiting` : une mise à jour précédente attend une réponse. `onOpen` et `onClose` cachent puis rendent la
 * fiche du projet ; `onResult(result)` la remet à jour après un vrai passage.
 */
export function updateScreen(ctx, { slug, projectName, kit, waiting, onOpen, onClose, onResult }) {
  const run = el('div', { class: 'pl-up-sub tech-only' });
  const flow = el('div', { class: 'pl-preview', role: 'status', hidden: true });
  const foot = el('footer', { class: 'pl-up-foot tech-only', hidden: true });
  const node = el('div', { class: 'pl-wrap pl-update', hidden: true });

  const close = () => {
    node.hidden = true;
    onClose();
  };

  // Refait à chaque ouverture : la version et l'attente changent après un passage. La fiche n'a qu'un titre avant la première.
  const build = () => {
    const change = versionChange(kit);
    const title = el('h2', { class: 'space-title', tabindex: '-1' }, 'Mettre à jour Grimoire', change ? ' ' : null,
      change ? el('span', { class: 'pl-up-delta', text: change }) : null);
    node.replaceChildren(
      el('div', { class: 'pl-up-head' },
        el('div', {}, el('span', { class: 'pl-up-crumb', text: `Projets › ${projectName}` }), title, run),
        el('div', { class: 'pl-up-aside' }, waiting ? badge('Une décision t’attend', 'warn') : null, button('Retour', close))),
      flow, foot);
  };

  const show = () => {
    build();
    onOpen();
    node.classList.remove('pl-up-done');
    node.hidden = false;
    flow.hidden = false;
    foot.hidden = true;
    node.querySelector('.space-title').focus({ preventScroll: true });
  };

  const confirm = async (go, columns) => {
    ctx.dock.echo(command('--executor interactive', slug));
    go.replaceChildren(el('p', { text: 'Mise à jour en cours, une minute au plus. Garde cette page ouverte.' }));
    const result = await ctx.api.updateProject(slug, true).catch((error) => ({ ok: false, error: error.message }));
    waiting = waitsForAnswer(result);
    if (result.ok) kit = { ...kit, upVersion: kit?.installed };
    const { lines, toRemove } = resultView(result);
    // La fiche revient dessous : le résultat devient sa première carte, sans l'en-tête de l'écran.
    node.classList.add('pl-up-done');
    foot.hidden = true;
    go.replaceChildren(...lines.map((text) => el('p', { text })), ...[
      toRemove.length && el('ul', {}, ...toRemove.map((path) => el('li', { class: 'mono', text: path }))),
      waiting && reviewHelp(ctx, result.runId),
      result.nodes?.length && stepBar(result.nodes),
      result.undoable && el('p', { class: 'lbl' }, 'Pour revenir en arrière, tape ', el('code', { class: 'mono', text: 'grimoire update --undo' }), ' dans le dossier du projet.'),
      el('div', {}, button('Fermer', close)),
    ].filter(Boolean));
    columns.remove();
    onResult(result);
  };

  const open = async () => {
    ctx.dock.echo(command('--dry-run', slug));
    show();
    flow.replaceChildren(lbl('Je regarde ce qui va changer, une minute au plus…'));
    let report;
    try {
      report = await ctx.api.updateProject(slug, false);
    } catch (error) {
      flow.replaceChildren(el('p', { text: previewPhrase({ ok: false, error: error.message }) }));
      return;
    }
    const nodes = report.nodes || [];
    const played = nodes.filter((step) => stepView(step).tone === 'ok').length;
    run.textContent = `${report.runId || 'Aperçu'} : ${played} étapes jouées sur ${nodes.length}.`;
    const phrase = el('p', { text: previewPhrase(report) });
    const now = button('Mettre à jour maintenant', () => confirm(go, columns), { class: 'btn pri' });
    const later = button('Plus tard', close);
    const untouched = el('p', { class: 'lbl', text: 'Tes agents, ta mémoire et tes tâches ne changent pas.' });
    const changes = report.ok && changesCard(ctx, (view) => {
      const empty = emptyPreview(kit, view, waiting);
      if (!empty) return;
      phrase.textContent = empty.phrase;
      now.textContent = empty.again;
      if (empty.optional) now.className = 'btn tech-only';
      later.textContent = 'Fermer';
      untouched.remove();
    });
    const columns = el('div', { class: 'pl-up-cols' }, changes, stepsCard(report));
    const go = el('div', { class: 'pl-up-go' }, phrase,
      ...(report.ok ? [el('div', { class: 'pl-up-do' }, now, later), untouched] : []));
    flow.replaceChildren(go, nodes.length ? stepBar(nodes, { dryRun: true }) : '', columns);
    foot.replaceChildren(
      report.backupPath ? el('span', {}, 'Sauvegarde ', el('span', { class: 'mono', text: report.backupPath })) : '',
      el('span', { class: 'pl-up-formula' }, el('b', { text: '›' }), ` ${command('--dry-run', slug)}`));
    foot.hidden = false;
  };

  return { node, open };
}
