// Espace Piloter — LOT 4.
//
// Remplace `portfolio.html` (cockpit) et `index.html` du cockpit.
// Cible : Flotte (cockpit) et Projet ; tableau sur bureau, cartes sur mobile ;
// KPI en une carte divisée ; « À traiter » toujours visible.
// Inspecteur : projet — kit, hôtes, standard, actions (initialiser, mettre à
// jour derrière aperçu + confirmation, ouvrir).
//
// Corrections dues par la revue §4.1 : la donnée réelle s'appelle
// `ci_status` et `commits_total` (jamais `p.ci` / `p.commits`, qui ne
// correspondaient à rien) ; `antifragile: null` se lit « pas encore mesurée »,
// jamais comme un score nul ; `unknown` se rend « inconnue » en gris, jamais
// une couleur inventée ; ce module n'ouvre aucun jeu de données de
// démonstration — `demo` reste toujours `false` ici.
//
// API consommées : api.sheet(project?) — remplace, depuis #548, les sept
// appels (api.health, api.memoryStatus, api.doctor, api.agents,
// api.proposals, api.setupRun, api.flowRuns) plus api.projects() pour le nom
// du projet, que le premier rendu de la fiche faisait un par un — puis
// api.updateProject(project, confirm), api.agentSkill(name, skill, action),
// api.agentFields(name, fields), api.doctor(project?) (onglet Problèmes,
// à la demande — jamais au premier rendu, voir `loadSheet` plus bas).
//
// Wizard de setup (#171) : api.archetypesCatalogue(), api.backendsCatalogue(),
// api.needsCatalogue(), api.setupPlan(payload) — exécute réellement (même
// mécanique que `grimoire up`) sauf `payload.planOnly`, qui garde le repli
// « copier-coller la commande ». Refusé côté serveur (readOnly) hors projet
// d'accueil, comme le reste des écritures de cette fiche.
//
// Agents (#374) : section de la fiche projet, pas un septième espace. La
// gestion d'agents est une facette du même objet que « kit, hôtes, standard,
// actions » — un réglage du projet, pas un artefact qu'on façonne (ça, c'est
// Concevoir) ni une trace d'exécution (Observer). Écritures désactivées
// (`ctx.host.readOnly`) hors projet d'accueil, comme le reste de la fiche.

import { FOURTH_SPACE } from '../glossary.js';
import { renderApercu } from './apercu.js';
import { kitStatus, projectToolLine } from './apercu-logic.js';
import { renderCapacityPanel } from './capacite.js';
import { fleetPage, viewSeg, withViewSeg } from './flotte.js';
import { relativeAge } from './flotte-logic.js';
import { reviewHelp, updateScreen } from './mise-a-jour.js';
import { waitsForAnswer } from './mise-a-jour-logic.js';
import { fieldRow, newProject, setupFields } from './nouveau-projet.js';
import { renderFleetPilotage, renderPilotagePanel } from './pilotage.js';
import { proposalsSection as renderProposals } from './propositions.js';
import { runInline } from './sur-place.js';
import { actionStatus, badge, failureText, icon, kpiRow, listNav, spaceHead, STATE_ICON, toType } from '../shell.js';



const fmtInt = (n) => (typeof n === 'number' ? n.toLocaleString('fr-FR') : '—');

function ciWord(status) {
  return { success: 'réussie', passed: 'réussie', failure: 'échouée', failed: 'échouée' }[status] || 'inconnue';
}

function ciDotClass(status) {
  return { success: 'ok', passed: 'ok', failure: 'bad', failed: 'bad' }[status] || '';
}

function dot(cls) {
  const span = document.createElement('span');
  span.className = 'dot' + (cls ? ' ' + cls : '');
  return span;
}

// Pastille pleine (seconde marche) : remplace le point + mot pour kit/CI/
// doctor/mémoire (Inspecteur et Flotte), le type de proposition et le nœud
// du déroulé — `.chip.pill.<cls>` (shell.css) porte un fond saturé et
// `--onfill` comme texte ; un `cls` vide garde l'apparence neutre de `.chip`.
function pill(cls, word) {
  const span = document.createElement('span');
  span.className = 'chip pill' + (cls ? ' ' + cls : '');
  span.append(icon(STATE_ICON[cls] ?? 'info'), word);
  return span;
}

function row(...children) {
  const div = document.createElement('div');
  div.className = 'row';
  div.append(...children);
  return div;
}

function text(tag, className, value) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.textContent = value;
  return node;
}

// La fiche ne calcule jamais `doctor` au premier rendu (~350 ms, issue #548) :
// « diagnostic indisponible » y était donc affiché à chaque fois, sans cause.
// Le bloc dit ce qu'il en est et porte le geste qui le calcule, à la demande.
function doctorOnDemand(ctx, slug) {
  const box = document.createElement('div');
  box.className = 'pl-doctor';
  const note = text('div', 'lbl', "Diagnostic non lancé : il n'est pas calculé à l'ouverture de la fiche.");
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn';
  button.textContent = 'Lancer le diagnostic';
  button.addEventListener('click', async () => {
    button.disabled = true;
    button.textContent = 'Diagnostic en cours…';
    try {
      const report = await ctx.api.doctor(slug || undefined);
      box.replaceChildren(
        pill(report.ok ? 'ok' : 'bad', report.ok ? 'doctor conforme' : 'doctor en écart'),
        ...(report.ok ? [] : [text('div', 'lbl', 'Détail : grimoire doctor, ou l\'onglet Problèmes du dock.')]),
      );
    } catch (error) {
      note.textContent = 'Diagnostic impossible : ' + error.message;
      button.disabled = false;
      button.textContent = 'Réessayer';
    }
  });
  box.append(note, button);
  return box;
}

// ── Niveau Flotte (cockpit) ──────────────────────────────────────────────────
//
// Un seul appel `GET /api/fleet` (#541, backend #542) — chaque affichage
// relançait avant ça `projects()` PUIS `health()` + `memoryStatus()` pour
// TOUS les projets du registre (34 requêtes pour 17 projets, 20 pour 10,
// constaté en pilotant neuf projets réels l'un après l'autre depuis le
// cockpit — issue #510 point 5). Le serveur (`project_health.py::
// fleet_status`) calcule désormais ces N entrées en parallèle (threads) et
// les rend en une seule réponse, `name` compris (sinon la Flotte perdrait
// l'affichage du nom humain — voir `_fleet_entry`). Le cache 60 s subsiste
// pour absorber les allers-retours Flotte/Projet dans la même session ;
// `force` (bouton « Rafraîchir la flotte ») et `invalidateFleetCache()`
// (appelé depuis `renderSheet` après une mise à jour) restent les deux
// seules façons de le court-circuiter — il ne porte plus qu'un seul blob
// (toute la flotte), pas une entrée par slug, puisqu'un seul appel réseau
// les ramène toutes ensemble de toute façon.
const FLEET_CACHE_TTL_MS = 60_000;
let fleetCache = null; // { at, rows }

function invalidateFleetCache() {
  fleetCache = null;
}

async function loadFleet(ctx, { force = false } = {}) {
  const now = Date.now();
  if (!force && fleetCache && now - fleetCache.at < FLEET_CACHE_TTL_MS) {
    return fleetCache.rows;
  }
  const payload = await ctx.api.fleet();
  // Un projet dont la lecture a échoué arrive avec `{ error }` : la page n'attend que des données complètes, ou rien.
  const rows = (payload.projects || []).map((p) => ({
    entry: { slug: p.slug, path: p.path, name: p.name, managed: p.managed, exists: p.exists !== false },
    health: p.health && !p.health.error ? p.health : null,
    memory: p.memory && !p.memory.error ? p.memory : null,
  }));
  fleetCache = { at: now, rows };
  return rows;
}

// ── Niveau Projet (fiche) ────────────────────────────────────────────────────

async function loadSheet(ctx, slug) {
  // #548 : un seul aller-retour (`GET /api/workspace/sheet`) là où sept
  // appels partaient un par un — health, memoryStatus, doctor, agents,
  // proposals, setupRun, flowRuns('project-upgrade') — chacun payant
  // individuellement un tour réseau, même une fois servi par le cache
  // serveur de #542. Les sept sous-vues sont désormais calculées en
  // parallèle côté serveur (`workspace_api.sheet_view`, même principe que
  // `fleet_status`) ; `doctor` en est volontairement absent (mesuré comme
  // le vrai coût des sept, ~350ms contre ~120ms pour `health` une fois
  // décaché) — l'onglet Problèmes (`ctx.api.doctor`) le rend séparément, à
  // la demande, jamais au premier rendu. `slug` explicite (jamais
  // `host.project` implicite) : cette fiche peut être celle d'un AUTRE
  // projet que celui déjà résolu par l'hôte (navigation Flotte → Projet).
  //
  // #1243 : la fiche entière attendait sa sous-vue la plus lente (agents et
  // propositions lisent le journal des traces, capacité le registre de
  // fournisseurs : ~4 s à froid sur un vrai poste). Les requêtes partent donc
  // TOUTES ensemble, mais la fiche se peint dès que les sous-vues rapides sont
  // là ; agents et propositions suivent, chacune à son arrivée (`slow`), et la
  // capacité se charge par son propre panneau (`GET /api/workspace/capacity`).
  const section = (name) => ctx.api.sheet(slug, [name]).then((part) => part[name] ?? null).catch(() => null);
  const slow = { agents: section('agents'), proposals: section('proposals') };
  const fast = await ctx.api.sheet(slug, FAST_SHEET_SECTIONS).catch(() => null);
  return {
    sheet: fast || {
      health: null, memory: null, setupRun: null, upgradeRuns: null, flowRuns: null, name: null,
    },
    slow,
  };
}

// Les sous-vues de la fiche qui ne lisent ni le journal des traces ni le registre de fournisseurs.
const FAST_SHEET_SECTIONS = ['health', 'memory', 'setupRun', 'upgradeRuns', 'flowRuns', 'name', 'taskCounts'];

// État de chargement d'une section lente : le titre, puis une ligne sobre (même encre que les états vides).
function loadingSection(title, label) {
  const section = document.createElement('div');
  section.className = 'pl-section tech-only';
  section.setAttribute('aria-busy', 'true');
  section.append(text('h3', null, title), text('p', 'soft', label));
  return section;
}

// ── Agents (#374) : liste + inspecteur d'édition ────────────────────────────

const TOOL_VERBS = ['read', 'search', 'edit', 'execute', 'web'];

// Fraîcheur (#396) : verdict calculé sur le tag `agent.dispatch` du journal,
// le même que `grimoire doctor` — distinct du compteur `usage` ci-dessous
// (tout sous-agent tracé, #374). `judged` vaut faux quand le journal est trop
// jeune pour le seuil configuré : dans ce cas on ne dit rien plutôt que de
// confondre absence de données et absence d'usage.
function freshnessWord(freshness) {
  if (!freshness || !freshness.judged) return null;
  // Plancher par agent : un fichier plus jeune que le seuil n'a pas eu le
  // temps d'être choisi — ce n'est pas la même chose que « personne n'en
  // veut ». Le dire explicitement plutôt que de laisser lire « jamais
  // invoqué » comme un signal de dette.
  if (freshness.too_recent) return 'trop récent pour juger';
  if (freshness.last_seen == null) return 'jamais invoqué';
  return `invoqué il y a ${fmtInt(freshness.days_since)} j`;
}

function freshnessBadge(freshness) {
  if (!freshness || !freshness.judged) return null;
  if (freshness.too_recent) {
    return badge('trop récent', 'acc', "Le fichier de définition de cet agent est plus jeune que le seuil de fraîcheur configuré — pas encore eu le temps d'être choisi.");
  }
  if (!freshness.stale) return null;
  return badge('périmé', 'warn', 'Aucun agent.dispatch journalisé depuis le seuil de fraîcheur configuré (project-context.yaml: agents.freshness_threshold_days).');
}

/** La couche d'un agent : `overrides` se signale (accent), le reste est neutre. */
function layerBadgeFor(agent) {
  return badge(agent.layer, agent.layer === 'overrides' ? 'acc' : '');
}

function usageWord(agent) {
  const usage = agent.usage;
  const fresh = freshnessWord(agent.freshness);
  const countPart = usage && usage.choices ? `${fmtInt(usage.choices)} choix` : null;
  if (countPart && fresh) return `${countPart} · ${fresh}`;
  if (fresh) return fresh;
  if (countPart) {
    const ago = relativeAge((Date.now() - new Date(usage.last_chosen_at).getTime()) / 60000);
    return `${countPart} · dernier ${ago}`;
  }
  return 'jamais choisi';
}

function renderAgentsTable(ctx, agentsPayload, selectedName, onSelect) {
  const section = document.createElement('div');
  section.className = 'pl-section tech-only';
  const heading = text('h3', null, 'Agents');
  heading.dataset.term = 'agent';
  section.append(heading);

  const agents = agentsPayload?.agents || [];
  if (!agents.length) {
    section.append(text('p', 'lbl', "Aucun agent lisible sur ce projet — l'API des agents a répondu vide ou n'a pas répondu."));
    return section;
  }

  const tableWrap = document.createElement('div');
  tableWrap.className = 'tbl-wrap pl-desktop';
  const table = document.createElement('table');
  table.className = 'tbl tbl-pick';
  const thead = document.createElement('thead');
  const headRow = document.createElement('tr');
  for (const label of ['Agent', 'Couche', 'Outils', 'Skills', 'Usage']) {
    headRow.append(text('th', null, label));
  }
  thead.append(headRow);
  table.append(thead);

  const tbody = document.createElement('tbody');
  for (const agent of agents) {
    const tr = document.createElement('tr');
    tr.tabIndex = 0;
    tr.setAttribute('aria-current', String(agent.name === selectedName));
    tr.addEventListener('click', () => onSelect(agent.name));
    tr.addEventListener('keydown', (e) => { if (e.key === 'Enter') onSelect(agent.name); });

    const nameCell = document.createElement('td');
    const nameRow = row(text('span', null, agent.name));
    if (agent.entry_point) nameRow.append(text('span', 'lbl', '· entrée'));
    nameCell.append(nameRow);
    tr.append(nameCell);

    const layerCell = document.createElement('td');
    const layerBadge = layerBadgeFor(agent);
    if (agent.layer === 'overrides') layerBadge.dataset.term = 'override';
    layerCell.append(layerBadge);
    tr.append(layerCell);

    tr.append(text('td', 'lbl', agent.tools.join(', ') || '—'));
    tr.append(text('td', 'lbl', agent.skills.length ? String(agent.skills.length) : '—'));
    const usageCell = document.createElement('td');
    usageCell.append(text('span', 'lbl', usageWord(agent)));
    const freshBadge = freshnessBadge(agent.freshness);
    if (freshBadge) usageCell.append(document.createTextNode(' '), freshBadge);
    tr.append(usageCell);
    tbody.append(tr);
  }
  table.append(tbody);
  tableWrap.append(table);
  section.append(tableWrap);
  return section;
}

function renderAgentInspector(ctx, agentsPayload, agent, callbacks) {
  const block = document.createElement('div');
  block.className = 'pl-insp-block';
  block.dataset.agentInspector = 'true';
  block.append(row(text('h4', null, agent.name), layerBadgeFor(agent)));
  const usageRow = row(text('span', 'lbl', usageWord(agent)));
  const inspBadge = freshnessBadge(agent.freshness);
  if (inspBadge) usageRow.append(inspBadge);
  block.append(usageRow);

  const readOnly = ctx.host.readOnly;
  const saveLabel = (verb) => (readOnly ? 'Écriture désactivée (cockpit)' : verb);

  // ── Clause d'emploi ──────────────────────────────────────────────────
  const useWhen = document.createElement('textarea');
  useWhen.rows = 2;
  useWhen.value = agent.use_when || '';
  useWhen.disabled = readOnly;
  const dontUseWhen = document.createElement('textarea');
  dontUseWhen.rows = 2;
  dontUseWhen.value = agent.dont_use_when || '';
  dontUseWhen.disabled = readOnly;

  const saveClauseBtn = document.createElement('button');
  saveClauseBtn.type = 'button';
  saveClauseBtn.className = 'btn';
  saveClauseBtn.textContent = saveLabel('Enregistrer la clause');
  saveClauseBtn.disabled = readOnly;
  const clauseStatus = actionStatus();
  saveClauseBtn.addEventListener('click', async () => {
    ctx.dock.echo(`# clause d'emploi — ${agent.name}`);
    const ok = await runInline(saveClauseBtn, 'Enregistrement…', clauseStatus, () =>
      ctx.api.agentFields(agent.name, { use_when: useWhen.value, dont_use_when: dontUseWhen.value }));
    if (ok) callbacks.refresh(agent.name);
  });

  block.append(
    fieldRow('use_when', useWhen),
    fieldRow('dont_use_when', dontUseWhen),
    saveClauseBtn,
    clauseStatus,
  );
  if (agent.tool_boundary) block.append(text('div', 'lbl', 'Frontière : ' + agent.tool_boundary));

  // ── Outils ───────────────────────────────────────────────────────────
  const toolOpts = document.createElement('div');
  toolOpts.className = 'pl-tool-opts';
  const toolChecks = {};
  for (const verb of TOOL_VERBS) {
    const label = document.createElement('label');
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = agent.tools.includes(verb);
    cb.disabled = readOnly;
    toolChecks[verb] = cb;
    label.append(cb, document.createTextNode(verb));
    toolOpts.append(label);
  }
  const saveToolsBtn = document.createElement('button');
  saveToolsBtn.type = 'button';
  saveToolsBtn.className = 'btn';
  saveToolsBtn.textContent = saveLabel('Enregistrer les outils');
  saveToolsBtn.disabled = readOnly;
  const toolsStatus = actionStatus();
  saveToolsBtn.addEventListener('click', async () => {
    const chosen = TOOL_VERBS.filter((v) => toolChecks[v].checked);
    ctx.dock.echo(`# outils — ${agent.name} → ${chosen.join(', ')}`);
    const ok = await runInline(saveToolsBtn, 'Enregistrement…', toolsStatus, () =>
      ctx.api.agentFields(agent.name, { tools: chosen }));
    if (ok) callbacks.refresh(agent.name);
  });
  block.append(fieldRow('tools', toolOpts), saveToolsBtn, toolsStatus);

  // ── Contexte ─────────────────────────────────────────────────────────
  const contextArea = document.createElement('textarea');
  contextArea.rows = 3;
  contextArea.value = (agent.context || []).join('\n');
  contextArea.disabled = readOnly;
  contextArea.placeholder = 'un chemin de projet par ligne';
  const saveContextBtn = document.createElement('button');
  saveContextBtn.type = 'button';
  saveContextBtn.className = 'btn';
  saveContextBtn.textContent = saveLabel('Enregistrer le contexte');
  saveContextBtn.disabled = readOnly;
  const contextStatus = actionStatus();
  saveContextBtn.addEventListener('click', async () => {
    const paths = contextArea.value.split('\n').map((s) => s.trim()).filter(Boolean);
    ctx.dock.echo(`# contexte — ${agent.name}`);
    const ok = await runInline(saveContextBtn, 'Enregistrement…', contextStatus, () =>
      ctx.api.agentFields(agent.name, { context: paths }));
    if (ok) callbacks.refresh(agent.name);
  });
  block.append(fieldRow('context', contextArea), saveContextBtn, contextStatus);

  // ── Skills ───────────────────────────────────────────────────────────
  const skillsWrap = document.createElement('div');
  skillsWrap.className = 'pl-chips';
  const skillsStatus = actionStatus();
  for (const slug of agent.skills) {
    const chip = document.createElement('span');
    chip.className = 'pl-chip';
    chip.append(document.createTextNode(slug));
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.textContent = '×';
    remove.disabled = readOnly;
    remove.setAttribute('aria-label', `Retirer ${slug}`);
    remove.addEventListener('click', async () => {
      ctx.dock.echo(`# retirer skill — ${agent.name} : ${slug}`);
      const ok = await runInline(remove, '…', skillsStatus, () => ctx.api.agentSkill(agent.name, slug, 'remove'));
      if (ok) callbacks.refresh(agent.name);
    });
    chip.append(remove);
    skillsWrap.append(chip);
  }
  if (!agent.skills.length) skillsWrap.append(text('span', 'lbl', 'aucun skill attaché'));

  const assignRow = document.createElement('div');
  assignRow.className = 'row';
  assignRow.style.marginTop = '6px';
  const select = document.createElement('select');
  const available = (agentsPayload.skills || []).filter((s) => !agent.skills.includes(s.slug));
  for (const skill of available) {
    const option = document.createElement('option');
    option.value = skill.slug;
    option.textContent = skill.name || skill.slug;
    select.append(option);
  }
  select.disabled = readOnly || !available.length;
  const assignBtn = document.createElement('button');
  assignBtn.type = 'button';
  assignBtn.className = 'btn';
  assignBtn.textContent = saveLabel('Assigner');
  assignBtn.disabled = readOnly || !available.length;
  assignBtn.addEventListener('click', async () => {
    const slug = select.value;
    if (!slug) return;
    ctx.dock.echo(`# assigner skill — ${agent.name} : ${slug}`);
    const ok = await runInline(assignBtn, 'Assignation…', skillsStatus, () => ctx.api.agentSkill(agent.name, slug, 'assign'), [select]);
    if (ok) callbacks.refresh(agent.name);
  });
  assignRow.append(select, assignBtn);

  block.append(fieldRow('skills', skillsWrap), assignRow, skillsStatus);
  return block;
}

// ── Wizard de setup — le wizard exécute (#171) ──────────────────────────────
//
// Remplace le repli « copier-coller la commande » sur le projet d'accueil
// (écritures actives, `!ctx.host.readOnly`) : exécution réelle par la même
// mécanique que `grimoire up` (`project_setup.execute_setup_plan`, jamais un
// sous-processus), needs pré-cochés depuis `needs_suggest.py` (B3 rebranché
// sur B2), état final vérifiable (doctor). Le mode copier-coller reste un
// repli explicite, toujours accessible en dessous. Naviguer vers un AUTRE
// projet du registre (cockpit, lecture seule) garde l'ancien message : la
// Console ne lance jamais `grimoire init` à distance sur ce cas-là.

function stepStatusWord(status) {
  return { done: 'fait', skipped: 'sans effet', failed: 'échec', planned: 'prévu' }[status] || status;
}

function renderRunReport(run) {
  const wrap = document.createElement('div');
  wrap.className = 'pl-preview';
  wrap.append(row(
    dot(run.ok ? 'ok' : 'bad'),
    text('span', null, run.ok ? 'Projet initialisé.' : 'Initialisation en échec.'),
    text('span', 'lbl', run.doctorOk ? 'doctor conforme ✓' : 'doctor à revoir'),
  ));
  const list = document.createElement('div');
  list.className = 'pl-watch';
  list.style.marginTop = '8px';
  for (const step of run.steps || []) {
    const line = document.createElement('div');
    line.className = 'pl-watch-row';
    line.append(
      dot(step.status === 'failed' ? 'bad' : (step.status === 'done' ? 'ok' : '')),
      row(
        text('span', 'pl-watch-name', step.step),
        text('span', 'pl-watch-reason lbl', `${stepStatusWord(step.status)} — ${step.detail}`),
      ),
    );
    list.append(line);
  }
  wrap.append(list);
  if ((run.extensionErrors || []).length) {
    wrap.append(text('div', 'lbl', 'Extensions en échec : ' + run.extensionErrors.join(' · ')));
  }
  return wrap;
}

async function renderSetupWizard(ctx, options) {
  const wrap = document.createElement('div');
  wrap.append(text('p', 'lbl', "Ce projet n'est pas initialisé — l'exécuter écrit réellement le projet."));

  const fields = await setupFields(ctx, wrap);

  const runBtn = document.createElement('button');
  runBtn.type = 'button';
  runBtn.className = 'btn pri';
  runBtn.textContent = 'Initialiser le projet';

  const preview = document.createElement('div');
  preview.hidden = true;

  const fallbackBtn = document.createElement('button');
  fallbackBtn.type = 'button';
  fallbackBtn.className = 'btn';
  fallbackBtn.textContent = 'ou : obtenir la commande à copier-coller';

  runBtn.addEventListener('click', async () => {
    runBtn.disabled = true;
    runBtn.textContent = 'Initialisation…';
    preview.hidden = false;
    preview.replaceChildren(text('p', 'lbl', 'grimoire up — en cours…'));
    ctx.dock.echo(`grimoire up . ${fields.summary()}`);
    try {
      await ctx.api.setupPlan(fields.payload({ planOnly: false }));
      // Le rapport (doctor compris) est désormais un bloc persistant de la
      // fiche — lu depuis `_grimoire/setup-run.json`, pas ce `preview` que le
      // refresh qui suit va de toute façon effacer avec le reste de la fiche.
      options.refresh();
      return;
    } catch (error) {
      preview.replaceChildren(text('div', 'lbl', 'refusé : ' + error.message));
    } finally {
      runBtn.disabled = false;
      runBtn.textContent = 'Initialiser le projet';
    }
  });

  fallbackBtn.addEventListener('click', async () => {
    fallbackBtn.disabled = true;
    try {
      const plan = await ctx.api.setupPlan(fields.payload({ planOnly: true }));
      preview.hidden = false;
      preview.replaceChildren(text('p', 'lbl', 'Plan écrit dans _grimoire/setup-plan.json — termine :'));
      const code = document.createElement('code');
      code.className = 'mono';
      code.textContent = plan.initCommand;
      preview.append(code);
    } catch (error) {
      preview.hidden = false;
      preview.replaceChildren(text('div', 'lbl', 'refusé : ' + error.message));
    } finally {
      fallbackBtn.disabled = false;
    }
  });

  wrap.append(runBtn, fallbackBtn, preview);
  return wrap;
}

function renderSheet(root, ctx, slug, name, sheet, options) {
  const wrap = document.createElement('div');
  wrap.className = 'pl-sheet';
  const { health, memory } = sheet;

  wrap.append(spaceHead(name || (ctx.scope && ctx.scope.name) || 'Projet servi'));
  // `updateBtn` naît avec l'inspecteur, plus bas : le clic vient toujours après.
  const apercu = renderApercu(ctx, { slug, counts: sheet.taskCounts, kit: health?.kit, onUpdate: () => updateBtn.click() });
  wrap.append(apercu.node);

  const kpi = kpiRow([
    { value: health?.kit?.scaffolded ? kitStatus(health.kit).word : 'absent', label: 'kit', icon: 'seal', tone: health?.kit?.scaffolded ? kitStatus(health.kit).dot : 'warn' },
    { value: ciWord(health?.ci_status), label: 'CI', icon: 'check', tone: ciDotClass(health?.ci_status) },
    { value: fmtInt(health?.commits_total), label: 'commits', icon: 'branch' },
    // Les runs de flow — même lecture que la liste d'Observer (`sheet.flowRuns`
    // et `GET /api/workspace/flows/runs` passent par `flow_runs_view`), jamais
    // le nombre de blueprints présents (`health.flows`), qui disait « 0 flows »
    // à côté des runs qu'Observer listait.
    { value: Number.isFinite(sheet.flowRuns?.total) ? fmtInt(sheet.flowRuns.total) : 'inconnu', label: 'runs de flow', icon: 'workflow' },
  ]);
  kpi.classList.add('tech-only');
  wrap.append(kpi);

  // ── Capacité (P71) : la file d'admission et ses goulots ─────────────────
  // Composant partagé (spaces/capacite.js, pensé pour une future vue « Plan »
  // de Travail) : la fiche l'héberge et branche son `refresh` sur le pouls de
  // la coque via `options.onCapacity` — jamais de boucle de sondage dédiée.
  const capacity = renderCapacityPanel(ctx, { project: slug, initial: sheet.capacity });
  capacity.node.classList.add('tech-only');
  wrap.append(capacity.node);
  // Pilotage (pause, reprise, disjoncteur) : même pouls que la capacité.
  const pilotage = renderPilotagePanel(ctx, {
    slug, name: name || slug, running: (sheet.taskCounts?.in_progress || 0) > 0, onState: apercu.pilotage,
  });
  wrap.insertBefore(pilotage.node, kpi);
  const recount = () => ctx.api.sheet(slug, ['taskCounts'])
    .then((part) => pilotage.setRunning(apercu.tasks(part.taskCounts).inProgress > 0)).catch(() => {});
  if (options.onCapacity) options.onCapacity(() => { capacity.refresh(); pilotage.refresh(); recount(); });

  root.append(wrap);

  // ── Inspecteur : kit, hôtes, standard, actions ─────────────────────────
  ctx.inspector.replaceChildren();

  const kitBlock = document.createElement('div');
  kitBlock.className = 'pl-insp-block tech-only';
  kitBlock.dataset.focus = 'kit';
  kitBlock.append(text('h4', null, 'Kit'));
  const kit = kitStatus(health?.kit);
  const kitRow = pill(kit.dot, kit.word);
  kitBlock.append(kitRow);
  // Issue #519 : `health.kit.aligned` nomme la version où un contenu encore
  // présent a été introduit pour la PREMIÈRE fois au catalogue, pas le
  // dernier passage réel de l'outil — un projet à jour en 3.51.1 dont
  // l'essentiel n'avait pas changé depuis 3.46.0 affichait ici « aligné sur
  // 3.46.0, installé 3.51.1 », lu comme un retard. Quand `upToDate` est vrai
  // ET que le serveur connaît la version qui a fait le dernier `up`
  // (`upVersion`, marqueur écrit par `grimoire up`/`init`), c'est ELLE la
  // référence à afficher ; `aligned` redevient un détail secondaire, réservé
  // au cas où il diffère (contenu inchangé depuis plus longtemps).
  if (health?.kit?.upToDate && health?.kit?.upVersion) {
    kitBlock.append(text('div', 'lbl', `à jour (kit ${health.kit.upVersion})`));
    if (health.kit.aligned && health.kit.aligned !== health.kit.upVersion) {
      kitBlock.append(text('div', 'lbl', `contenu inchangé depuis ${health.kit.aligned}`));
    }
  } else if (health?.kit?.aligned) {
    kitBlock.append(text('div', 'lbl', `aligné sur ${health.kit.aligned}, installé ${health.kit.installed}`));
  }
  const toolLine = projectToolLine(health?.kit);
  if (toolLine) kitBlock.append(text('div', 'lbl', toolLine));
  // Le badge « en retard (N) » nommait N sans jamais dire lesquels
  // (`kit.behindFiles`, déjà rendu par le serveur, jusqu'ici jamais lu ici).
  let behindBlock = null;
  const behindFiles = health?.kit?.behindFiles || [];
  if (behindFiles.length) {
    behindBlock = text('div', 'lbl', `En retard : ${behindFiles.join(', ')}`);
    kitBlock.append(behindBlock);
  }
  ctx.inspector.append(kitBlock);

  // Après une mise à jour, la fiche dit ce qui vient de se passer sans être relue.
  const repaintKit = ({ tone, word, cell, title = '' }) => {
    kitRow.className = `chip pill ${tone}`;
    kitRow.textContent = word;
    kitRow.title = title;
    const value = kpi.querySelector('.kpi-item .kpi-val');
    if (value) {
      value.textContent = cell;
      value.title = cell;
      Object.assign(value.closest('.kpi-item').dataset, { kind: 'word', tone });
    }
    if (behindBlock) { behindBlock.remove(); behindBlock = null; }
  };
  const markKitUpToDate = () => {
    apercu.kit({ ...health?.kit, scaffolded: true, upToDate: true });
    repaintKit({ tone: 'ok', word: 'à jour', cell: 'à jour' });
  };
  // Lu à chaque rendu depuis les runs du projet (plus bas), pas seulement après un clic : le signal survit à un rechargement.
  const markKitCheckpointPending = (runId) => {
    apercu.kit(health?.kit, { pending: true });
    repaintKit({ tone: 'warn', word: 'à jour, une décision t’attend', cell: 'décision en attente', title: `grimoire flow status ${runId}` });
  };

  // Les runs `project-upgrade` de CE projet (route `flows/runs`, #513) :
  // `status`/`currentNode` viennent du kernel réel (issue #510/#513,
  // `flow_runs.list_flow_runs`), jamais d'un état client posé après un clic
  // — c'est ce qui permet au badge de survivre à un rechargement de la fiche.
  // Le checkpoint se cherche sur TOUS les runs rendus, pas seulement le
  // dernier : un run plus récent (une mise à jour en échec, par exemple) ne
  // décide pas à votre place celui qui attend toujours au checkpoint.
  const upgradeRuns = Array.isArray(sheet.upgradeRuns?.runs) ? sheet.upgradeRuns.runs : [];
  const pendingRun = upgradeRuns.find((r) => r.status === 'checkpointed' && r.currentNode === 'destructive');
  let checkpointPendingRunId = pendingRun ? pendingRun.runId : null;
  if (checkpointPendingRunId) markKitCheckpointPending(checkpointPendingRunId);

  const standardBlock = document.createElement('div');
  standardBlock.className = 'pl-insp-block tech-only';
  standardBlock.append(text('h4', null, 'Standard'));
  if (sheet.doctor) {
    standardBlock.append(pill(sheet.doctor.ok ? 'ok' : 'bad', sheet.doctor.ok ? 'doctor conforme' : 'doctor en écart'));
  } else {
    standardBlock.append(doctorOnDemand(ctx, slug));
  }
  ctx.inspector.append(standardBlock);

  const memBlock = document.createElement('div');
  memBlock.className = 'pl-insp-block tech-only';
  memBlock.dataset.focus = 'memory';
  memBlock.append(text('h4', null, FOURTH_SPACE.label));
  let memoryPayload = memory;
  let memPill = pill(memoryPayload?.state === 'ok' ? 'ok' : (memoryPayload?.state === 'unavailable' ? 'warn' : ''), memoryPayload?.configuredBackend ? `${memoryPayload.configuredBackend} · ${fmtInt(memoryPayload.entries)} entrée(s)` : 'non initialisée');
  memBlock.append(memPill);
  // Premier rendu toujours en mode rapide (jamais de sonde réseau — c'est le
  // même appel que la Flotte, `ctx.api.memoryStatus` sans `probe`). Une
  // sonde fraîche reste un geste explicite (#541 point 5), jamais un
  // `setInterval` : ce bouton est la seule façon de forcer `probe=1`, et il
  // ne redessine que ce bloc, jamais toute la fiche.
  const probeBtn = document.createElement('button');
  probeBtn.type = 'button';
  probeBtn.className = 'btn';
  probeBtn.textContent = 'Sonder la mémoire';
  probeBtn.title = 'Force une sonde réseau fraîche (probe=1) — coûteuse, jamais automatique.';
  probeBtn.addEventListener('click', async () => {
    probeBtn.disabled = true;
    probeBtn.textContent = 'Sonde en cours…';
    try {
      memoryPayload = await ctx.api.memoryStatus(slug, { probe: true });
      const fresh = pill(memoryPayload?.state === 'ok' ? 'ok' : (memoryPayload?.state === 'unavailable' ? 'warn' : ''), memoryPayload?.configuredBackend ? `${memoryPayload.configuredBackend} · ${fmtInt(memoryPayload.entries)} entrée(s)` : 'non initialisée');
      memPill.replaceWith(fresh);
      memPill = fresh;
    } finally {
      probeBtn.disabled = false;
      probeBtn.textContent = 'Sonder la mémoire';
    }
  });
  memBlock.append(probeBtn);
  ctx.inspector.append(memBlock);

  // ── Dernière exécution du wizard (#171) ─────────────────────────────────
  //
  // Lue depuis le journal persistant (`_grimoire/setup-run.json`), pas
  // seulement le temps d'un toast : `options.refresh()` recharge la fiche
  // après une exécution, et ce bloc doit encore montrer le rapport (doctor
  // compris) une fois la fiche redessinée.
  if (sheet.setupRun && sheet.setupRun.available) {
    const runBlock = document.createElement('div');
    runBlock.className = 'pl-insp-block tech-only';
    runBlock.append(text('h4', null, 'Dernière initialisation (wizard)'));
    runBlock.append(renderRunReport(sheet.setupRun));
    ctx.inspector.append(runBlock);
  }

  const actionsBlock = document.createElement('div');
  // Initialiser ou trancher un checkpoint est le seul moyen d'avancer ; le reste se fait depuis le haut de la page.
  actionsBlock.className = 'pl-insp-block pl-actions';
  actionsBlock.classList.toggle('tech-only', Boolean(health?.kit?.scaffolded) && !checkpointPendingRunId);
  actionsBlock.dataset.focus = 'checkpoint';
  actionsBlock.append(text('h4', null, 'Actions'));

  if (!health?.kit?.scaffolded) {
    if (ctx.host.readOnly) {
      // Naviguer vers un AUTRE projet du registre depuis le cockpit reste en
      // lecture seule : la Console ne lance jamais `grimoire init` à distance
      // sur un projet qu'on ne fait que regarder (#356).
      const initRow = document.createElement('div');
      initRow.append(text('p', 'lbl', "Ce projet n'est pas initialisé. Il s'initialise depuis son dossier."));
      const code = document.createElement('code');
      code.className = 'mono';
      code.textContent = `grimoire init ${slug ? '(dans le dossier du projet)' : '.'}`;
      initRow.append(toType(code));
      actionsBlock.append(initRow);
    } else {
      const wizardHost = document.createElement('div');
      wizardHost.append(text('p', 'lbl', 'Chargement du wizard…'));
      actionsBlock.append(wizardHost);
      renderSetupWizard(ctx, options).then((node) => wizardHost.replaceWith(node));
    }
  }

  const updateBtn = document.createElement('button');
  updateBtn.type = 'button';
  updateBtn.className = 'btn';
  updateBtn.textContent = 'Voir la mise à jour';
  const update = updateScreen(ctx, {
    slug,
    projectName: name || (ctx.scope && ctx.scope.name) || 'Projet servi',
    kit: health?.kit,
    waiting: Boolean(checkpointPendingRunId),
    onOpen: () => { wrap.hidden = true; },
    onClose: () => { wrap.hidden = false; },
    onResult(result) {
      // La fiche revient sous le résultat : ses propositions y sont. Elle n'est pas relue en entier, ce qui effacerait
      // le résultat à l'instant où il s'affiche (#506).
      wrap.hidden = false;
      if (waitsForAnswer(result)) {
        checkpointPendingRunId = result.runId;
        markKitCheckpointPending(result.runId);
        updateReview();
        actionsBlock.classList.remove('tech-only');
      } else if (result.ok) {
        markKitUpToDate();
      }
      // `proposals` arrive aussi quand la mise à jour a échoué après avoir écrit (#538).
      if (result.ok || Array.isArray(result.proposals)) {
        invalidateFleetCache();
        refreshProposals();
      }
    },
  });
  wrap.before(update.node);
  updateBtn.addEventListener('click', async () => {
    updateBtn.disabled = true;
    try { await update.open(); } finally { updateBtn.disabled = false; }
  });
  const review = document.createElement('div');
  actionsBlock.append(updateBtn, review);
  const updateReview = () => review.replaceChildren(checkpointPendingRunId ? reviewHelp(ctx, checkpointPendingRunId) : '');
  updateReview();

  ctx.inspector.append(actionsBlock);

  // ── Agents (#374) : table dans la fiche, détail éditable dans l'inspecteur ─
  //
  // Le clic sélectionne un agent et rend son détail dans l'inspecteur, sans
  // redessiner la fiche entière ni la refaire au serveur — seule une écriture
  // réussie re-fetch `agents()` pour tenir la table et l'inspecteur à jour
  // avec l'état réel du disque, jamais avec un optimisme local.
  let agentsPayload = sheet.agents;
  let selectedAgent = null;
  let agentsSection = null;

  const renderAgentBlock = () => {
    const previous = ctx.inspector.querySelector('[data-agent-inspector]');
    if (previous) previous.remove();
    if (!selectedAgent || !agentsPayload) return;
    const agent = agentsPayload.agents.find((a) => a.name === selectedAgent);
    if (!agent) { selectedAgent = null; return; }
    ctx.inspector.append(
      renderAgentInspector(ctx, agentsPayload, agent, {
        refresh: async (keepSelected) => {
          agentsPayload = await ctx.api.agents(slug).catch(() => agentsPayload);
          selectedAgent = keepSelected;
          const fresh = renderAgentsTable(ctx, agentsPayload, selectedAgent, selectAgent);
          agentsSection.replaceWith(fresh);
          agentsSection = fresh;
          renderAgentBlock();
        },
      }),
    );
  };

  const selectAgent = (agentName) => {
    selectedAgent = agentName === selectedAgent ? null : agentName;
    const fresh = renderAgentsTable(ctx, agentsPayload, selectedAgent, selectAgent);
    agentsSection.replaceWith(fresh);
    agentsSection = fresh;
    renderAgentBlock();
  };

  // #1243 : tant que `options.slow` n'a pas livré les agents, un état de chargement tient leur place.
  const slow = options.slow || null;
  agentsSection = slow
    ? loadingSection('Agents', 'Chargement des agents…')
    : renderAgentsTable(ctx, agentsPayload, selectedAgent, selectAgent);
  wrap.append(agentsSection);

  // ── Propositions (#395), sous les agents ────────────────────────────────
  //
  // Décider marche pour n'importe quel projet du registre (#490), pas seulement celui que le cockpit sert. Accepter peut créer
  // un agent : la table juste au-dessus est relue en même temps que les propositions.
  let proposalsPayload = sheet.proposals;
  let proposalsSection = null;

  const refreshProposals = async () => {
    const [freshProposals, freshAgents] = await Promise.all([
      ctx.api.proposals(slug).catch(() => proposalsPayload),
      ctx.api.agents(slug).catch(() => agentsPayload),
    ]);
    proposalsPayload = freshProposals;
    agentsPayload = freshAgents;
    const freshProposalsSection = renderProposals(ctx, proposalsPayload, { slug, onChanged: refreshProposals });
    proposalsSection.replaceWith(freshProposalsSection);
    proposalsSection = freshProposalsSection;
    const freshAgentsSection = renderAgentsTable(ctx, agentsPayload, selectedAgent, selectAgent);
    agentsSection.replaceWith(freshAgentsSection);
    agentsSection = freshAgentsSection;
  };

  proposalsSection = slow
    ? loadingSection('Propositions', 'Chargement des propositions…')
    : renderProposals(ctx, proposalsPayload, { slug, onChanged: refreshProposals });
  wrap.append(proposalsSection);

  // Chaque section lente se pose à son arrivée, sans redessiner le reste de la fiche. Une fiche déjà remplacée
  // (rafraîchissement, changement de portée) n'est plus touchée : `signal` annulé, ou section détachée.
  if (slow) {
    slow.agents.then((payload) => {
      if (ctx.signal.aborted) return;
      agentsPayload = payload;
      const fresh = renderAgentsTable(ctx, agentsPayload, selectedAgent, selectAgent);
      agentsSection.replaceWith(fresh);
      agentsSection = fresh;
    });
    slow.proposals.then((payload) => {
      if (ctx.signal.aborted) return;
      proposalsPayload = payload;
      const fresh = renderProposals(ctx, proposalsPayload, { slug, onChanged: refreshProposals });
      proposalsSection.replaceWith(fresh);
      proposalsSection = fresh;
      if (options.onProposals) options.onProposals();
    });
  }
}

// À traiter (P32) ouvre la fiche sur ce qui attend : `#flotte?focus=kit`,
// `memory`, `checkpoint`, ou `proposal&proposal=<slug>`. Le bloc visé est
// marqué, amené à l'écran, et l'inspecteur s'ouvre s'il le porte.
function revealFocus(root, ctx) {
  const { focus, proposal } = ctx.params || {};
  if (!focus) return;
  const selector = focus === 'proposal' && proposal
    ? `[data-proposal="${CSS.escape(proposal)}"]`
    : `[data-focus="${CSS.escape(focus)}"]`;
  const target = root.querySelector(selector) || ctx.inspector.querySelector(selector);
  if (!target) return;
  target.dataset.focused = 'true';
  if (ctx.inspector.contains(target)) ctx.openPanel('inspector');
  target.scrollIntoView({ block: 'center' });
}

export async function mount(root, ctx) {
  const cockpit = ctx.host.kind === 'cockpit';
  // La portée de la coque décide seule (P31) : « Tous les projets » montre la
  // table de la Flotte, un projet montre sa fiche. Plus de zoom Flotte/Projet
  // propre à cet espace, plus de projet « prévisualisé » distinct du projet
  // servi : choisir une ligne de la Flotte change la portée (`ctx.scope.set`).
  const level = cockpit && ctx.scope && ctx.scope.all ? 'flotte' : 'projet';
  // P58 : j / k parcourent les projets de la Flotte (table au bureau, cartes en
  // mobile) ; la ligne active porte `aria-current`, Entrée ouvre sa fiche.
  if (level === 'flotte') {
    listNav(root, { rows: '.pl-fleet tbody tr[data-project], .pl-fleet .pl-card[data-project]', mark: 'aria-current', key: 'project' });
  }
  const selected = ctx.host.project || null;
  // Vue de la Flotte (`#flotte?vue=donnees`) : Projets par défaut.
  let view = ctx.params && ctx.params.vue === 'donnees' ? 'donnees' : 'projets';

  // Un seul tour réseau en vol à la fois (#541 point 4) : un double-clic sur
  // « Rafraîchir », ou une action qui appelle `options.refresh()` pendant
  // qu'un tour précédent tourne encore, rejoint la MÊME promesse plutôt que
  // de relancer un second lot d'appels en concurrence. Une fois ce tour
  // résolu, l'appel suivant en relance un frais — ça ne dédoublonne jamais
  // deux rafraîchissements légitimes mais séquentiels, seulement un vrai
  // chevauchement.
  //
  // Piège trouvé par le harnais générique de segments (#541 côté zoom) :
  // un simple `return inFlight` ici avale silencieusement un clic de zoom
  // survenu pendant que le tour précédent tourne encore — `level` change
  // bien (muté par le callback avant l'appel à `draw()`), mais aucun rendu
  // ne le reflète tant que ce tour précédent n'a pas déjà consommé
  // l'ancienne valeur. `queued` mémorise qu'un rendu frais reste dû ; à la
  // fin du tour en cours, on ne l'enchaîne QUE si la cible a vraiment changé
  // (`stateKey()` avant/après) — un double « Rafraîchir la flotte » pendant
  // le même tour (`test_refresh_de_la_flotte_ne_double_jamais_les_appels_en_
  // vol`) ne doit toujours produire qu'UN seul appel `/api/fleet`, jamais
  // un second relancé après coup pour une cible identique.
  let inFlight = null;
  let queued = false;
  let queuedOpts;

  // Capacité (P71) : le panneau de la fiche projet s'actualise au pouls de la
  // coque (UI-3), jamais par une boucle dédiée. Un seul handler pour tout le
  // montage ; la fiche courante y branche son `refresh`, la Flotte le défait.
  const capacityLive = { refresh: null };
  ctx.live.on(() => { if (capacityLive.refresh) capacityLive.refresh(); }, { scope: 'portfolio' });

  const stateKey = () => level + '|' + (level === 'projet' ? selected : view);

  const runDraw = (opts) => {
    const startedKey = stateKey();
    inFlight = drawOnce(opts).finally(() => {
      inFlight = null;
      if (queued) {
        queued = false;
        const next = queuedOpts;
        queuedOpts = undefined;
        if (stateKey() !== startedKey) runDraw(next);
      }
    });
    return inFlight;
  };

  const drawOnce = async ({ forceFleet = false } = {}) => {
    ctx.docbar.setBreadcrumb([]);
    capacityLive.refresh = null; // la fiche qui vient (si c'en est une) rebranchera le sien

    // Coquille immédiate (#541 point 3) : jamais d'écran vide le temps que
    // les appels réseau reviennent — un état « chargement… » se peint tout
    // de suite, avec le titre déjà connu côté projet (slug/host.status),
    // puis remplacé par le rendu réel une fois les données résolues.
    const shell = document.createElement('div');
    shell.className = 'pl-wrap';
    if (level === 'projet') {
      // Le nom du projet (accents compris), jamais son slug (P31).
      shell.append(spaceHead(ctx.scope ? ctx.scope.name : 'Projet servi'));
    }
    // P60 : la forme de ce qui vient — la table des projets, ou la fiche d'un projet.
    shell.append(...ctx.loading('Chargement…', level === 'flotte' ? 6 : 3, level === 'flotte' ? 'table' : 'kpi'));
    root.replaceChildren(shell);

    if (level === 'flotte' && view === 'donnees') {
      ctx.inspector.replaceChildren();
      const { renderMachine } = await import('./donnees.js');
      if (ctx.signal.aborted) return;
      await renderMachine(root, ctx, { seg: viewSeg(view, onView), decorate: withViewSeg });
    } else if (level === 'flotte') {
      ctx.inspector.replaceChildren(); // pas de détail : pas de colonne (P62)
      // `forceFleet` ne vient que du bouton « Rafraîchir les projets » : un simple retour ici sert le cache de `loadFleet`.
      const rows = await loadFleet(ctx, { force: forceFleet });
      if (ctx.signal.aborted) return;
      const fleet = fleetPage(ctx, rows, {
        viewSwitch: viewSeg(view, onView),
        create,
        onSelect: (slug) => ctx.scope.set(slug),
        onRefresh: () => draw({ forceFleet: true }),
        onRemove: cockpit ? removeFromFleet : null,
      });
      root.replaceChildren(fleet.node); // retire la coquille « Chargement… » ou le rendu précédent
      ctx.dock.echo('grimoire cockpit list');
      // Ce qui attend la personne lit tout le registre : après la liste, qu'il ne retient jamais.
      const attention = await ctx.api.attention(true).catch(() => null);
      if (ctx.signal.aborted || !fleet.node.isConnected) return; // un autre rendu a pris la main
      fleet.show(attention);
      if (cockpit) { // relu au pouls, et seulement quand l'hôte le sert
        const pilotage = renderFleetPilotage(ctx);
        fleet.node.append(pilotage.node);
        capacityLive.refresh = pilotage.refresh;
      }
    } else {
      // #548 : `loadSheet()` porte désormais le nom du projet aussi (fiche
      // `sheet.name`, résolue côté serveur depuis le registre) — plus de
      // second tour réseau via `projects()` pour l'obtenir côté cockpit
      // (restes #541 point 2, où les deux appels partaient déjà au moins en
      // parallèle plutôt qu'en série ; ici il n'y en a plus qu'un).
      const { sheet, slow } = await loadSheet(ctx, selected);
      const name = cockpit ? sheet.name || null : ctx.host.status?.slug || null;
      if (ctx.signal.aborted) return;
      root.replaceChildren(); // retire la coquille « Chargement… » avant le vrai rendu
      renderSheet(root, ctx, selected, name, sheet, {
        refresh: draw,
        slow,
        // Une proposition visée (`focus=proposal`) n'existe qu'une fois la section arrivée : on la révèle alors.
        onProposals: () => { if (ctx.params?.focus === 'proposal') revealFocus(root, ctx); },
        onCapacity: (fn) => { capacityLive.refresh = fn; },
      });
      revealFocus(root, ctx);
      ctx.dock.echo('grimoire doctor');
    }
  };

  const create = newProject(ctx, { onCreated: (slug) => ctx.scope.set(slug, '#assistant') }); // on lui parle tout de suite

  // Retirer une ligne : le geste de Configuration › Projets, chargé au premier clic seulement — jamais au premier rendu.
  const removeFromFleet = async (r, button) => {
    button.disabled = true;
    const { askRemoval, restorableEntry, removeWithUndo } = await import('./registre.js');
    const registry = await ctx.api.projects().catch(() => null);
    const entry = registry && (registry.projects || []).find((p) => p.slug === r.entry.slug);
    const repaint = async () => {
      invalidateFleetCache();
      if (!ctx.signal.aborted) await draw({ forceFleet: true });
    };
    if (registry && !entry) { await repaint(); return; } // déjà retiré ailleurs
    if (!entry || !restorableEntry(entry)) {
      invalidateFleetCache(); // au retour, la ligne retirée n'est plus là
      askRemoval(r.entry.slug);
      ctx.goto('projets');
      return;
    }
    await removeWithUndo(ctx, entry, {
      onChange: repaint,
      onError: (error) => { button.disabled = false; button.title = failureText(error); },
    });
  };

  const onView = (next) => {
    if (next === view) return;
    view = next;
    ctx.setItem(next === 'donnees' ? { vue: 'donnees' } : {});
    draw();
  };

  const draw = (opts) => {
    if (inFlight) {
      queued = true;
      queuedOpts = opts;
      return inFlight;
    }
    return runDraw(opts);
  };

  await draw();
}
