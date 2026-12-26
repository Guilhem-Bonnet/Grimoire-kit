// Page Projets, en vue « Tous les projets » : un projet par ligne, ce qui t'y attend, où en est Grimoire. Les versions, les
// sessions et les chemins viennent avec les détails techniques.

import { el } from '../assistant/dom.js';
import { badge, copyText, icon, rowActions, spaceHead } from '../shell.js';
import { fleetSentence, grimoireWords, nameOf, relativeAge, waitingBySlug, waitingWords } from './flotte-logic.js';

const BADGES_MAX = 3;
/** Au-delà, chercher dans la liste devient utile à tout le monde. */
const FILTER_FROM = 7;

/** Le filtre, gardé d'une visite à l'autre. */
const filter = { query: '', segment: 'all' };

const sessionsWord = (health) => {
  const live = (health?.activity?.runs || []).filter((run) => !run.silent).length;
  return live ? `${live} en cours` : '—';
};

/** Projets, ou Données (`donnees.js`) : la machine, et ce que les projets partagent. */
export function viewSeg(current, onView) {
  return el('div', { class: `seg pl-viewseg${current === 'projets' ? ' tech-only' : ''}`, role: 'group', 'aria-label': 'Vue' },
    ...[['projets', 'Projets'], ['donnees', 'Données']].map(([id, label]) => el('button', {
      type: 'button', 'data-view': id, 'aria-pressed': String(id === current), text: label, on: { click: () => onView(id) },
    })));
}

/** Pose le choix de vue à côté du titre. */
export function withViewSeg(head, seg) {
  const title = head.querySelector('.space-title');
  const line = el('div', { class: 'pl-titlerow' });
  title.replaceWith(line);
  line.append(title, seg);
}

function badgeList(words) {
  const shown = words.slice(0, BADGES_MAX).map(({ label, tone }) => badge(label, tone));
  const rest = words.slice(BADGES_MAX).map(({ label }) => label);
  if (rest.length) shown.push(badge(`+${rest.length}`, '', rest.join(' · ')));
  return el('div', { class: 'pl-badges' }, ...shown);
}

/**
 * La page : `{ node, show }`. `show(attention)` y pose ce qui attend la personne, lu après la liste ; `null` si la lecture a
 * échoué. `create` : le bouton et le formulaire de « Nouveau projet ».
 */
export function fleetPage(ctx, rows, { viewSwitch, create, onSelect, onRefresh, onRemove }) {
  const names = rows.map(({ entry }) => nameOf(entry));
  const isTwin = (entry) => names.indexOf(nameOf(entry)) !== names.lastIndexOf(nameOf(entry));
  const home = ctx.host.status?.home;

  let waiting = null; // nul tant que la lecture n'a pas répondu
  let failed = false;
  const itemsOf = ({ entry }) => waiting?.get(entry.slug) || [];

  const refresh = el('button', { type: 'button', class: 'btn pl-refresh tech-only', on: { click: () => { refresh.disabled = true; onRefresh(); } } },
    icon('refresh'), 'Rafraîchir les projets');
  const formula = el('span', { class: 'pl-formula' }, el('b', { text: '›' }), 'grimoire cockpit list');
  const head = spaceHead('Projets', rows.length ? fleetSentence(rows.length) : '', formula, refresh, create.button);
  withViewSeg(head, viewSwitch);
  const node = el('div', { class: 'pl-wrap pl-fleet' }, head, create.panel);
  if (!rows.length) {
    node.append(ctx.empty(
      'Aucun projet pour l’instant.', 'Crée un projet, ou ajoute un dossier que tu as déjà. Rien n’est cherché sur ton disque sans que tu le demandes.',
      'grimoire cockpit add <chemin>', { label: 'Ajouter un dossier', run: () => ctx.goto('projets') },
    ));
    return { node, show() {} };
  }
  const sentence = head.querySelector('.space-sub');
  const upToDate = rows.filter(({ health }) => health?.kit?.upToDate).length;

  const segments = [
    ['all', 'Tous', () => true],
    ['asking', 'À faire de ton côté', (row) => itemsOf(row).length > 0],
    ['behind', 'Mise à jour disponible', (row) => grimoireWords(row).behind],
  ];
  const search = el('input', {
    type: 'search', class: 'input pl-search', placeholder: 'Chercher un projet', 'aria-label': 'Chercher un projet', value: filter.query,
    on: { input: () => { filter.query = search.value; paint(); } },
  });
  const seg = el('div', { class: 'seg', role: 'group', 'aria-label': 'Filtre' });
  const bar = el('div', { class: 'pl-filterbar' }, search, seg);
  const columns = [['Projet'], ['À faire de ton côté', 'pl-c-waiting'], ['Grimoire', 'pl-c-grimoire'], ['Sessions', 'pl-c-sessions tech-only'],
    ['Dernier signe', 'pl-c-sign tech-only'], ['', 'pl-c-open']];
  const tbody = el('tbody');
  const table = el('div', { class: 'tbl-wrap pl-desktop' }, el('table', { class: 'tbl tbl-pick' },
    el('thead', {}, el('tr', {}, ...columns.map(([text, name]) => el('th', { class: name, text, 'aria-label': text ? null : 'Ouvrir' })))), tbody));
  const cards = el('div', { class: 'pl-cards' });
  const none = el('p', { class: 'lbl pl-none', text: 'Aucun projet ne correspond à ta recherche.' });
  node.append(bar, table, cards, none);

  const removal = (row) => el('button', { type: 'button', class: 'btn', text: 'Retirer de la liste', on: { click: (event) => onRemove(row, event.currentTarget) } });
  const moreActions = (row) => {
    const { slug, path } = row.entry;
    const name = nameOf(row.entry);
    const actions = rowActions([
      { id: 'copy-path', label: `Copier le chemin de ${name}`, icon: 'copy', run: (button) => copyText(path, button) },
      { id: 'open-work', label: `Voir le Travail de ${name}`, icon: 'board', run: () => ctx.scope.set(slug, '#travail') },
      onRemove && slug !== home && { id: 'remove', label: `Retirer ${name} de la liste`, icon: 'cross', run: (button) => onRemove(row, button) },
    ].filter(Boolean), { label: `Plus d’actions pour ${name}` });
    // Le menu « … » nomme les mêmes actions en toutes lettres : les raccourcis en icône vont avec les détails techniques.
    for (const button of actions.querySelectorAll('.row-act')) button.classList.add('tech-only');
    return actions;
  };
  // La ligne entière ouvre le projet, au clic comme à Entrée (`listNav`) ; un dossier disparu n'a rien à ouvrir.
  const opens = ({ entry }) => (entry.exists ? { tabindex: '0', 'data-project': entry.slug, on: { click: () => onSelect(entry.slug) } } : {});
  const nameCell = ({ entry }) => [
    el('div', { class: 'pl-name', text: nameOf(entry) }),
    el('div', { class: `lbl mono pl-path${isTwin(entry) || !entry.exists ? '' : ' tech-only'}`, title: entry.path, text: entry.path }),
  ];
  const waitingCell = (row) => {
    if (!row.entry.exists) {
      return el('div', {}, badge('dossier introuvable', 'bad'),
        el('div', { class: 'lbl', text: 'Déplacé ou supprimé. Le retirer de la liste n’efface rien.' }));
    }
    const items = itemsOf(row);
    if (items.length) return badgeList(waitingWords(items));
    if (failed) return el('span', { class: 'lbl', text: 'non lu' });
    return el('span', { class: 'lbl', text: waiting ? 'rien' : '…' });
  };

  function tableRow(row) {
    const { entry, health } = row;
    const { main, detail } = grimoireWords(row);
    return el('tr', opens(row),
      el('td', {}, ...nameCell(row)),
      el('td', {}, waitingCell(row)),
      el('td', {}, el('div', { text: main }), detail && el('div', { class: 'lbl tech-only', text: detail })),
      el('td', { class: 'tech-only', text: sessionsWord(health) }),
      el('td', { class: 'lbl tech-only', text: relativeAge(health?.activity?.ageMinutes) }),
      el('td', { class: 'pl-open-cell' }, ...(entry.exists
        ? [moreActions(row), el('button', { type: 'button', class: 'btn ghost pl-open', 'aria-label': `Ouvrir ${nameOf(entry)}` }, icon('chevron'))]
        : [onRemove && removal(row)])));
  }

  function card(row) {
    const { main, detail } = grimoireWords(row);
    return el('div', { class: 'pl-card', ...opens(row) },
      el('div', { class: 'pl-card-row' }, el('div', {}, ...nameCell(row)), row.entry.exists && moreActions(row)),
      waitingCell(row),
      row.entry.exists && el('div', { class: 'lbl' }, `Grimoire : ${main}`,
        el('span', { class: 'tech-only', text: [detail && ` · ${detail}`, ` · ${relativeAge(row.health?.activity?.ageMinutes)}`].filter(Boolean).join('') })),
      !row.entry.exists && onRemove && removal(row));
  }

  function paint() {
    const asking = waiting && rows.filter((row) => itemsOf(row).length).map(({ entry }) => nameOf(entry));
    sentence.replaceChildren(fleetSentence(rows.length, asking, { failed }), el('span', { class: 'tech-only', text: ` ${upToDate} à jour sur ${rows.length}.` }));
    if (filter.segment === 'asking' && !waiting) filter.segment = 'all';
    const active = segments.find(([id]) => id === filter.segment);
    seg.replaceChildren(...segments.map(([id, label, keeps]) => el('button', {
      type: 'button', 'data-segment': id, 'aria-pressed': String(id === filter.segment), disabled: id === 'asking' && !waiting,
      on: { click: () => { filter.segment = id; paint(); } },
    }, label, id !== 'all' && el('span', { class: 'pl-seg-n', text: rows.filter(keeps).length }))));
    const query = filter.query.trim().toLowerCase();
    const shown = rows.filter((row) => active[2](row) && `${nameOf(row.entry)} ${row.entry.slug} ${row.entry.path}`.toLowerCase().includes(query));
    // Un filtre en service reste visible : une liste raccourcie doit pouvoir s'expliquer.
    bar.classList.toggle('tech-only', rows.length < FILTER_FROM && !query && filter.segment === 'all');
    tbody.replaceChildren(...shown.map(tableRow));
    cards.replaceChildren(...shown.map(card));
    table.hidden = !shown.length;
    none.hidden = shown.length > 0;
  }

  paint();
  return {
    node,
    show(attention) {
      failed = !attention;
      waiting = attention && waitingBySlug(attention);
      paint();
    },
  };
}
