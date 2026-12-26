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
import { renderMarkdown, truncateMarkdown } from '../markdown.js';
import { renderApercu } from './apercu.js';
import { kitStatus, projectToolLine } from './apercu-logic.js';
import { renderCapacityPanel } from './capacite.js';
import { fleetPage, viewSeg, withViewSeg } from './flotte.js';
import { relativeAge } from './flotte-logic.js';
import { fieldRow, newProject, setupFields } from './nouveau-projet.js';
import { renderFleetPilotage, renderPilotagePanel } from './pilotage.js';
import {
  actionStatus, badge, failureText, icon, kpiRow, listNav, setActionStatus, spaceHead, STATE_ICON, toType,
} from '../shell.js';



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

// ── Propositions d'artefact (#395) : à la répétition d'un non-choix ────────
//
// Toujours dans la fiche projet, section agents (#382) : une proposition
// n'est rien d'autre qu'une décision différée sur un agent, un skill, ou une
// réparation (`repair`, #502 — une référence morte que la mise à jour a
// trouvée mais n'a pas touchée d'elle-même). Décider — accepter ou refuser —
// fonctionne pour n'importe quel projet du registre depuis le cockpit
// (#490) : c'est la même porte que le bouton « Mettre à jour » juste
// au-dessus, jamais la garde `readOnly` générale de la vue de travail.
// Accepter écrit l'artefact réel (ou applique la substitution `repair`
// évidente) et re-fetch `agents()` pour que la table au-dessus le montre
// aussitôt ; refuser ne fait que marquer la proposition.

// ── Retour d'action sur place ───────────────────────────────────────────────
//
// Depuis la refonte (P62) la Console n'est plus dans la coque : un refus
// envoyé à `ctx.dock` n'était lu par personne. Chaque action porte donc son
// retour à côté d'elle : le bouton se désactive avec un libellé d'attente,
// le message du serveur s'affiche en clair dans `actionStatus` (shell.js),
// puis le bouton redevient utilisable.

/**
 * Exécute `action` derrière `button` : libellé d'attente, boutons voisins
 * gelés le temps de la requête, échec affiché dans `status`. Rend `true`
 * quand l'action a abouti.
 */
async function runInline(button, pendingLabel, status, action, siblings = []) {
  const label = button.textContent;
  const frozen = [button, ...siblings].map((b) => [b, b.disabled]);
  for (const [b] of frozen) b.disabled = true;
  button.textContent = pendingLabel;
  button.setAttribute('aria-busy', 'true');
  setActionStatus(status, '');
  try {
    await action();
    return true;
  } catch (error) {
    setActionStatus(status, failureText(error), 'bad');
    return false;
  } finally {
    button.textContent = label;
    button.removeAttribute('aria-busy');
    for (const [b, was] of frozen) b.disabled = was;
  }
}

/** `texte avec `code`` → nœuds, les segments entre accents graves en `<code>`. */
function withInlineCode(value) {
  const frag = document.createDocumentFragment();
  String(value || '').split('`').forEach((part, index) => {
    if (!part) return;
    frag.append(index % 2 ? Object.assign(document.createElement('code'), { textContent: part }) : document.createTextNode(part));
  });
  return frag;
}

// `artifact_ref` porte "<chemin>:<ligne> → <cible morte>" (même forme que
// `_dead_reference_strings`, core/integrity.py) — jamais autre chose pour un
// type `repair`. `indexOf` plutôt que `split(':')` : un chemin Windows aurait
// pu porter un deuxième ':' (lecteur), même si le kit ne cible que POSIX ici.
function parseArtifactRef(ref) {
  const raw = String(ref || '');
  const colon = raw.indexOf(':');
  if (colon < 0) return null;
  const rest = raw.slice(colon + 1);
  const arrow = rest.indexOf(' → ');
  if (arrow < 0) return null;
  const line = parseInt(rest.slice(0, arrow), 10);
  const file = raw.slice(0, colon);
  if (!file || Number.isNaN(line)) return null;
  return { file, line };
}

// `artifact_type` (grimoire.proposals) porte six valeurs — avant la revue
// 2026-09, seules trois avaient un libellé et toutes partageaient le même
// point orange (`dot('warn')`), sans distinction visuelle. `PROPOSAL_TYPE_DOT`
// répare ça sur le vocabulaire des séries et des états déjà en place —
// jamais la couleur seule, toujours doublée du libellé ci-dessous.
const PROPOSAL_TYPE_LABEL = {
  skill: 'skill',
  repair: 'réparation',
  agent: 'agent',
  'memory-link': 'lien mémoire',
  'override-migration': 'migration override',
  'needs-hosts': 'besoins / outils',
};
const PROPOSAL_TYPE_DOT = {
  skill: 's2',
  repair: 'warn',
  agent: 's1',
  'memory-link': 'ok',
  'override-migration': 'bad',
  'needs-hosts': 's3',
};

function proposalTypeLabel(p) {
  return PROPOSAL_TYPE_LABEL[p.artifact_type] || p.artifact_type || 'agent';
}

function proposalTypeDot(p) {
  return PROPOSAL_TYPE_DOT[p.artifact_type] || '';
}

function proposalFacts(p) {
  if (p.artifact_type === 'repair') {
    // Ni compte de non-choix ni agent de repli pour une réparation — c'est
    // un défaut de fichier, pas un manque de spécialiste. `carrier_reason`
    // porte déjà toute l'explication (substitution trouvée, ou son absence).
    const bits = [];
    if (p.category) bits.push(`catégorie « ${p.category} »`);
    if (p.carrier_reason) bits.push(p.carrier_reason);
    return bits.join(' · ');
  }
  const bits = [`${fmtInt(p.count)} non-choix`];
  if (p.category) bits.push(`catégorie « ${p.category} »`);
  if (p.artifact_type === 'skill' && p.target_agent) bits.push(`à attacher à ${p.target_agent}`);
  // Le porteur retenu peut différer du repli brut observé (`fallback_agent`)
  // quand ce dernier est la persona d'entrée — `carrier_reason` explique le
  // choix (issue #402) : « repli observé », « porteur par catégorie : X »,
  // ou « persona d'entrée exclue, aucun porteur : agent ».
  if (p.carrier_reason) bits.push(p.carrier_reason);
  return bits.join(' · ');
}

// `slug` cible le projet dont cette fiche parle — jamais celui, ambiant, que
// le cockpit sert par défaut : c'est ce que `ctx.api.proposalAction` envoie
// désormais explicitement (#490), pour que décider une proposition sur un
// projet de la Flotte ne touche jamais un autre projet par erreur de query
// string ambiante.
function renderProposalsSection(ctx, proposalsPayload, onChanged, slug) {
  const section = document.createElement('div');
  section.className = 'pl-section';
  section.append(text('h3', null, 'Propositions'));

  const all = proposalsPayload?.proposals || [];
  const pending = all.filter((p) => p.status === 'pending');
  if (!pending.length) {
    section.replaceChildren();
    section.hidden = true; // rien à décider : rien à montrer
    return section;
  }

  const list = document.createElement('div');
  list.className = 'pl-props';
  for (const proposal of pending) {
    const line = document.createElement('div');
    line.className = 'pl-prop-row';
    line.dataset.proposal = proposal.slug;

    // Ligne 1 : type et nom. Ligne 2 : les faits, en secondaire.
    const head = document.createElement('div');
    head.className = 'pl-prop-head';
    head.append(
      pill(proposalTypeDot(proposal), proposalTypeLabel(proposal)),
      text('span', 'pl-prop-name', proposal.specialty),
    );
    line.append(head);
    const facts = proposalFacts(proposal);
    if (facts) line.append(text('p', 'pl-prop-facts', facts));
    if (proposal.use_when) line.append(text('p', 'pl-prop-facts', proposal.use_when));

    // Ligne 3 : actions, puis leur retour sur place.
    const actions = document.createElement('div');
    actions.className = 'pl-prop-actions';
    const status = actionStatus();

    const isRepair = proposal.artifact_type === 'repair';
    // `accept_blocker` (grimoire.proposals) : le refus qu'« Accepter »
    // rencontrerait à coup sûr, calculé par le serveur avec le même texte
    // que le refus réel. Dans ce cas on ne montre pas un bouton qui échoue
    // toujours, mais ce qu'il reste à faire à la main.
    const blocker = proposal.accept_blocker || '';
    const decide = (button, action, pendingLabel, siblings) => runInline(button, pendingLabel, status, async () => {
      const result = await ctx.api.proposalAction(proposal.slug, action, slug);
      if (!result || !result.ok) throw Object.assign(new Error(result?.error || 'refus sans motif'), { status: 200 });
      onChanged();
    }, siblings);

    const acceptBtn = blocker ? null : document.createElement('button');
    const rejectBtn = document.createElement('button');
    if (acceptBtn) {
      acceptBtn.type = 'button';
      acceptBtn.className = 'btn pri';
      acceptBtn.textContent = 'Accepter';
      acceptBtn.addEventListener('click', () => decide(acceptBtn, 'accept', 'Acceptation…', [rejectBtn]));
      actions.append(acceptBtn);
    }

    rejectBtn.type = 'button';
    rejectBtn.className = 'btn';
    rejectBtn.textContent = 'Refuser';
    rejectBtn.addEventListener('click', () => decide(rejectBtn, 'reject', 'Refus…', acceptBtn ? [acceptBtn] : []));
    actions.append(rejectBtn);

    if (isRepair) {
      const ref = parseArtifactRef(proposal.artifact_ref);
      if (ref) {
        const openBtn = document.createElement('button');
        openBtn.type = 'button';
        openBtn.className = 'btn';
        openBtn.textContent = 'Ouvrir le fichier';
        openBtn.title = `${ref.file}:${ref.line}`;
        openBtn.addEventListener('click', () => ctx.goto('source', { file: ref.file, line: ref.line }));
        actions.append(openBtn);
      }
    }

    // Ce qu'« Accepter » ne fera jamais : dit avant les actions, en clair.
    if (blocker) {
      const manual = document.createElement('p');
      manual.className = 'pl-prop-manual';
      manual.dataset.manual = 'true';
      const lead = document.createElement('b');
      lead.textContent = 'À faire à la main';
      const body = document.createElement('span');
      body.append(lead, document.createTextNode(' — '), withInlineCode(blocker));
      manual.append(icon('info'), body);
      line.append(manual);
    }

    line.append(actions, status);
    list.append(line);
  }
  section.append(list);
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

// ── Déroulé du flow de mise à jour, nœud par nœud (issue #506) ─────────────
//
// `report.nodes`/`result.nodes` (project_update.py::_node_statuses) porte un
// statut par nœud du blueprint `project-upgrade`, dans l'ordre fixe — jamais
// déduit du texte libre `output`. Les libellés ici sont d'affichage
// seulement ; l'identité (`node.id`) reste celle du blueprint.

const NODE_LABELS = {
  backup: 'Sauvegarde', preview: 'Aperçu', orphans: 'Orphelins', apply: 'Application',
  overrides: 'Overrides', memory: FOURTH_SPACE.label, 'needs-hosts': 'Besoins / outils',
  verify: 'Vérification', destructive: 'Destructif (checkpoint)',
};

const NODE_STATUS_WORD = {
  fait: 'fait',
  proposition: 'proposition écrite — à décider dans Propositions',
  sauté: 'jamais atteint',
  erreur: 'en erreur',
  'checkpoint en attente': 'arrêté ici, jamais décidé à ta place',
};

const NODE_STATUS_DOT = {
  fait: 'ok', proposition: 'acc', sauté: '', erreur: 'bad', 'checkpoint en attente': 'warn',
};

// Un aperçu ne joue que `backup` et `preview` : les autres étapes n'ont pas
// « manqué », elles n'ont pas été exécutées en aperçu (P44). « Jamais atteint »
// reste réservé à un vrai run arrêté avant elles.
const NODE_SKIPPED_IN_PREVIEW = 'non exécutée en aperçu';

function renderNodeList(nodes, { dryRun = false } = {}) {
  // Une barre compacte (P44, maquette Mise à jour) : neuf traits de 4 px sur
  // une seule rangée, le nom de l'étape dessous. L'état est dit en toutes
  // lettres à qui ne voit pas la couleur (`sr-only`) et à l'infobulle.
  const list = document.createElement('ol');
  list.className = 'pl-steps pl-nodes';
  list.setAttribute('aria-label', 'Étapes');
  for (const node of nodes) {
    const word = dryRun && node.status === 'sauté' ? NODE_SKIPPED_IN_PREVIEW : (NODE_STATUS_WORD[node.status] || node.status);
    const item = document.createElement('li');
    item.title = `${NODE_LABELS[node.id] || node.id} — ${word}`;
    const bar = document.createElement('span');
    bar.className = 'pl-step-bar';
    bar.dataset.tone = NODE_STATUS_DOT[node.status] || '';
    const name = text('span', 'pl-step-name', NODE_LABELS[node.id] || node.id);
    name.append(text('span', 'sr-only', ` — ${word}`));
    item.append(bar, name);
    list.append(item);
  }
  return list;
}

//: Un rapport CLI/Rich complet peut dépasser largement cette taille ; le
//: cockpit n'a pas besoin du journal entier pour montrer ce qui a tourné, et
//: une UI qui charge tout gèlerait sur un gros projet. `truncateMarkdown`
//: coupe sur une frontière de ligne et referme un bloc de code resté ouvert.
const PREVIEW_MARKDOWN_LIMIT = 4000;

// Rend `preview.md`/`report.md` (ou, à défaut, la sortie brute) en Markdown
// structuré — titres et blocs de code, jamais un `<pre>` unique où les
// caractères de mise en forme de la commande sous-jacente s'affichent tels
// quels. `preview-wrap` cassait l'alignement d'un bloc de code multi-lignes
// à chaque redimensionnement ; un bloc de code garde son défilement
// horizontal propre (voir `.pl-markdown pre` dans les styles du module).
function appendPreviewMarkdown(container, previewText) {
  if (!previewText) return;
  const { text: shown, truncated } = truncateMarkdown(previewText, PREVIEW_MARKDOWN_LIMIT);
  const rendered = document.createElement('div');
  rendered.className = 'pl-markdown';
  rendered.innerHTML = renderMarkdown(shown);
  container.append(rendered);
  if (truncated) {
    container.append(text('div', 'lbl', 'Aperçu tronqué — le rapport complet reste sur disque sous `_grimoire-output/upgrade/<date>/`.'));
  }
}

// ── Écran « Mise à jour » plein canevas (P44) : lecture seule ──────────────
//
// Tout ce qui suit lit : le tableau de `grimoire up --dry-run` (déjà dans la
// réponse de l'aperçu), puis `GET upgrade/changes` et `GET upgrade/diff` au
// clic. Aucune écriture ici — la seule écriture reste le bouton de
// confirmation existant.

function htmlTable(headers, rows) {
  const wrapper = document.createElement('div');
  wrapper.className = 'tbl-wrap';
  const table = document.createElement('table');
  table.className = 'tbl';
  const head = document.createElement('thead');
  const headRow = document.createElement('tr');
  for (const label of headers) headRow.append(text('th', null, label));
  head.append(headRow);
  const body = document.createElement('tbody');
  for (const cells of rows) {
    const tr = document.createElement('tr');
    for (const cell of cells) {
      const td = document.createElement('td');
      td.append(cell);
      tr.append(td);
    }
    body.append(tr);
  }
  table.append(head, body);
  wrapper.append(table);
  return wrapper;
}

function upCard(title, note) {
  const card = document.createElement('section');
  card.className = 'pl-upcard';
  const head = document.createElement('div');
  head.className = 'pl-upcard-h';
  head.append(text('h3', null, title));
  if (note) head.append(text('span', 'lbl', note));
  card.append(head);
  return card;
}

// Colonne de droite (P44, sans décision de checkpoint) : la lecture de
// `up --dry-run` et des surfaces d'hôtes, en vrais tableaux.
function renderPreviewTables(table) {
  const card = upCard('Étapes de la mise à jour', 'grimoire up --dry-run');
  card.classList.add('pl-preview-tables');
  card.append(htmlTable(
    ['Étape', 'Statut', 'Détail'],
    table.steps.map((step) => [
      document.createTextNode(step.label),
      badge(step.statusLabel, step.tone),
      document.createTextNode(step.detail),
    ]),
  ));
  if (table.hosts && table.hosts.length) {
    card.append(text('h4', null, 'Surfaces des outils'));
    card.append(htmlTable(
      ['Outil', 'Écrirait', 'Inchangé'],
      table.hosts.map((h) => [
        document.createTextNode(h.host),
        document.createTextNode(String(h.wouldWrite)),
        document.createTextNode(String(h.unchanged)),
      ]),
    ));
  }
  return card;
}

function renderDiff(unified) {
  const pre = document.createElement('div');
  pre.className = 'pl-diff';
  for (const line of unified.split('\n')) {
    if (!line) continue;
    let kind = '';
    if (line.startsWith('+++') || line.startsWith('---') || line.startsWith('@@')) kind = 'hunk';
    else if (line.startsWith('+')) kind = 'add';
    else if (line.startsWith('-')) kind = 'del';
    pre.append(text('span', kind, line));
  }
  return pre;
}

const CATEGORY_NOTE = {
  agents: 'agents fournis par le kit',
  kit: 'fichiers du kit sous _grimoire/',
  copilot: 'instructions et prompts Copilot',
  hotes: 'surfaces des outils et configuration MCP',
  autres: 'autres fichiers du projet',
};

// Colonne de gauche : une ligne par catégorie (titre, sous-titre, compte,
// « Diff » qui déplie les fichiers ; un clic sur un fichier charge son diff).
function renderChangesSection(ctx) {
  const card = upCard('Ce que la mise à jour écrirait', "rien n'est écrit en aperçu");
  card.classList.add('pl-changes');
  const body = document.createElement('div');
  body.className = 'pl-cats';
  body.append(text('div', 'lbl', 'Chargement des changements…'));
  body.firstChild.style.padding = '12px 16px';
  card.append(body);

  ctx.api.upgradeChanges().then((view) => {
    body.replaceChildren();
    if (!view.categories.length) {
      const empty = document.createElement('div');
      empty.className = 'pl-cat-row';
      empty.append(
        text('span', 'pl-cat-title', `Rien à écrire (${view.unchanged} fichiers déjà à jour).`),
        badge('inchangé', ''),
      );
      body.append(empty);
      return;
    }
    for (const category of view.categories) {
      const block = document.createElement('div');
      block.className = 'pl-cat';
      const rowEl = document.createElement('div');
      rowEl.className = 'pl-cat-row';
      const title = document.createElement('span');
      title.className = 'pl-cat-title';
      title.append(text('b', null, category.label), text('span', null, CATEGORY_NOTE[category.id] || ''));
      const count = category.files.length;
      const diffBtn = document.createElement('button');
      diffBtn.type = 'button';
      diffBtn.className = 'btn pl-cat-diff';
      diffBtn.dataset.category = category.id;
      diffBtn.setAttribute('aria-expanded', 'false');
      diffBtn.textContent = 'Diff';
      const files = document.createElement('div');
      files.className = 'pl-cat-files';
      files.hidden = true;
      diffBtn.addEventListener('click', () => {
        const open = files.hidden;
        files.hidden = !open;
        diffBtn.setAttribute('aria-expanded', String(open));
      });
      for (const file of category.files) files.append(renderFileEntry(ctx, file));
      rowEl.append(title, badge(`${count} fichier${count > 1 ? 's' : ''}`, 'ok'), diffBtn);
      block.append(rowEl, files);
      body.append(block);
    }
  }).catch((error) => {
    body.replaceChildren(text('div', 'lbl', `Changements indisponibles : ${error.message}`));
  });
  return card;
}

function renderFileEntry(ctx, file) {
  const entry = document.createElement('div');
  entry.className = 'pl-file';
  const head = document.createElement('button');
  head.type = 'button';
  head.className = 'pl-file-head';
  head.dataset.path = file.path;
  head.setAttribute('aria-expanded', 'false');
  const path = text('span', 'mono', file.path);
  path.title = file.path;
  head.append(
    path,
    badge(file.label, file.status === 'nouveau' ? 'ok' : 'warn'),
    text('span', 'lbl', `+${file.added} −${file.removed}`),
  );
  const detail = document.createElement('div');
  detail.hidden = true;
  let loaded = false;
  head.addEventListener('click', async () => {
    const open = detail.hidden;
    detail.hidden = !open;
    head.setAttribute('aria-expanded', String(open));
    if (!open || loaded) return;
    loaded = true;
    detail.replaceChildren(text('div', 'lbl', 'Chargement du diff…'));
    try {
      const diff = await ctx.api.upgradeDiff(file.path);
      detail.replaceChildren(renderDiff(diff.unified));
      if (diff.truncated) detail.append(text('div', 'lbl', 'Diff tronqué — le fichier complet reste sur disque.'));
    } catch (error) {
      loaded = false;
      detail.replaceChildren(text('div', 'lbl', `Diff indisponible : ${error.message}`));
    }
  });
  entry.append(head, detail);
  return entry;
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

  // Après un run confirmé arrêté au checkpoint `destructive` (le seul point
  // d'arrêt d'un flow complet, #490), le badge doit dire ce qui vient de se
  // passer plutôt que garder le même libellé qu'avant toute action.
  //
  // Restes #510/#513 (validation finale de la boucle de mise à jour) :
  // jusqu'ici purement client, ce badge ne survivait pas à une navigation
  // Flotte → Projet — un rechargement de la fiche perdait l'information
  // que le run précédent avait tourné jusqu'au bout sans qu'on décide du
  // checkpoint. Il dérive donc maintenant aussi du backend, à CHAQUE rendu
  // (voir `checkpointPendingRunId` plus bas, depuis `GET /api/workspace/
  // flows/runs`, #513), pas seulement juste après un clic « Confirmer ».
  function markKitCheckpointPending(runId) {
    apercu.kit(health?.kit, { pending: true });
    kitRow.className = 'chip pill warn';
    kitRow.textContent = 'mis à niveau, checkpoint destructif en attente';
    if (runId) kitRow.title = `grimoire flow status ${runId}`;
    const kitCell = kpi.querySelector('.kpi-item .kpi-val');
    if (kitCell) {
      // Seul le texte changeait : la tuile gardait le titre, la nature (mot ou
      // chiffre) et le ton de son état d'avant (#883).
      kitCell.textContent = 'checkpoint en attente';
      kitCell.title = 'checkpoint en attente';
      const tile = kitCell.closest('.kpi-item');
      if (tile) { tile.dataset.kind = 'word'; tile.dataset.tone = 'warn'; }
    }
    if (behindBlock) { behindBlock.remove(); behindBlock = null; }
  }

  // Les runs `project-upgrade` de CE projet (route `flows/runs`, #513) :
  // `status`/`currentNode` viennent du kernel réel (issue #510/#513,
  // `flow_runs.list_flow_runs`), jamais d'un état client posé après un clic
  // — c'est ce qui permet au badge de survivre à un rechargement de la fiche.
  // Le checkpoint se cherche sur TOUS les runs rendus, pas seulement le
  // dernier : un run plus récent (une mise à jour en échec, par exemple) ne
  // décide pas à votre place celui qui attend toujours au checkpoint.
  const upgradeRuns = Array.isArray(sheet.upgradeRuns?.runs) ? sheet.upgradeRuns.runs : [];
  const latestUpgradeRun = upgradeRuns[0] || null;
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
  updateBtn.textContent = 'Mettre à jour — aperçu';
  // P44 : l'aperçu s'ouvre en plein canevas (écran `.pl-update`), pas dans
  // l'inspecteur. `.pl-preview` reste le conteneur unique du déroulé : les
  // parcours existants (aperçu, confirmation) le retrouvent sous ce nom.
  const displayName = name || (ctx.scope && ctx.scope.name) || 'Projet servi';
  const screen = document.createElement('div');
  screen.className = 'pl-wrap pl-update';
  screen.hidden = true;
  const preview = document.createElement('div');
  preview.className = 'pl-preview';
  preview.hidden = true;
  const backBtn = document.createElement('button');
  backBtn.type = 'button';
  backBtn.className = 'btn';
  backBtn.textContent = 'Retour à la fiche';
  // Le titre n'existe qu'à l'ouverture : une fiche qui n'a pas lancé d'aperçu
  // ne porte aucun second `h2` au nom du projet (les parcours qui attendent
  // « le titre du projet » n'en trouvent qu'un).
  let screenBuilt = false;
  // Avant la fiche : après une confirmation, la fiche (et ses Propositions) revient
  // SOUS le déroulé, qui peut donc dire « ci-dessous » sans mentir.
  wrap.before(screen);
  backBtn.addEventListener('click', () => {
    screen.hidden = true;
    wrap.hidden = false;
  });
  // En-tête de la maquette : fil, titre + delta de version, sous-ligne du run,
  // badge d'attente à droite.
  const kitInfo = health?.kit || {};
  const versionDelta = kitInfo.upVersion && kitInfo.installed && kitInfo.upVersion !== kitInfo.installed
    ? `${kitInfo.upVersion} → ${kitInfo.installed}`
    : (kitInfo.installed || '');
  const headSub = text('div', 'pl-up-sub', 'Aperçu en cours…');
  const foot = document.createElement('footer');
  foot.className = 'pl-up-foot';
  foot.hidden = true;
  const buildScreenHead = () => {
    const title = document.createElement('h2');
    title.className = 'space-title';
    title.append('Mise à jour du kit');
    if (versionDelta) title.append(' ', text('span', 'pl-up-delta', versionDelta));
    const left = document.createElement('div');
    left.append(text('span', 'pl-up-crumb', `Projets › ${displayName}`), title, headSub);
    const aside = document.createElement('div');
    aside.className = 'pl-up-aside';
    if (checkpointPendingRunId || pendingRun) aside.append(badge('Décision en attente', 'warn'));
    aside.append(backBtn);
    const head = document.createElement('div');
    head.className = 'pl-up-head';
    head.append(left, aside);
    return head;
  };
  const openScreen = () => {
    if (!screenBuilt) {
      screenBuilt = true;
      screen.append(buildScreenHead(), preview, foot);
    }
    wrap.hidden = true;
    screen.hidden = false;
    const title = screen.querySelector('.space-title');
    if (title) { title.tabIndex = -1; title.focus({ preventScroll: true }); }
  };
  updateBtn.addEventListener('click', async () => {
    ctx.dock.echo(`grimoire upgrade-flow run --dry-run${slug ? ' # ' + slug : ''}`);
    // État « en cours » (issue #506) : le flow peut prendre jusqu'à une
    // minute (backup + `up --dry-run` + `host sync --dry-run`) — sans ceci,
    // l'écran passait de « cliqué » à « terminé » sans rien entre.
    updateBtn.disabled = true;
    updateBtn.textContent = 'Aperçu en cours…';
    openScreen();
    preview.hidden = false;
    preview.replaceChildren(row(dot('acc'), text('span', 'lbl', "Aperçu en cours — jusqu'à une minute…")));
    try {
      const report = await ctx.api.updateProject(slug, false);
      preview.replaceChildren();
      // L'aperçu écrit bien une sauvegarde (et son rapport `preview.md`) : le
      // message le dit, plutôt qu'un « rien d'autre écrit » démenti par le
      // disque. Son run est marqué aperçu et n'est compté nulle part.
      preview.append(text('div', null, report.ok ? 'Aperçu : sauvegarde créée, aucun fichier du projet modifié.' : (report.error || 'Aperçu en échec.')));
      const played = (report.nodes || []).filter((n) => n.status === 'fait' || n.status === 'proposition').length;
      const when = new Date().toLocaleDateString('fr-FR', { day: 'numeric', month: 'long' });
      headSub.replaceChildren(
        'Run ', text('span', 'mono', report.runId || 'aperçu'),
        ` · lancé le ${when} · ${played} étape${played > 1 ? 's' : ''} jouée${played > 1 ? 's' : ''} sur ${(report.nodes || []).length || 9} (aperçu).`,
      );
      if (report.nodes) preview.append(renderNodeList(report.nodes, { dryRun: true }));
      const cols = document.createElement('div');
      cols.className = 'pl-up-cols';
      if (report.ok) cols.append(renderChangesSection(ctx));
      if (report.previewTable) {
        cols.append(renderPreviewTables(report.previewTable));
      } else {
        const fallback = upCard('Rapport de la mise à jour');
        const inner = document.createElement('div');
        inner.style.padding = '12px 16px';
        appendPreviewMarkdown(inner, report.preview || report.output);
        fallback.append(inner);
        cols.append(fallback);
      }
      preview.append(cols);
      // Pied : sauvegarde et commande équivalente — jamais de « Restaurer », qui écrit.
      foot.replaceChildren();
      if (report.backupPath) {
        const backup = document.createElement('span');
        backup.append('Sauvegarde ', text('span', 'mono', report.backupPath));
        foot.append(backup);
      }
      const formula = document.createElement('span');
      formula.className = 'pl-up-formula';
      formula.append(text('b', null, '›'), ` grimoire upgrade-flow run --dry-run${slug ? ' # ' + slug : ''}`);
      foot.append(formula);
      foot.hidden = false;
      const confirmBtn = document.createElement('button');
      confirmBtn.type = 'button';
      confirmBtn.className = 'btn pri';
      confirmBtn.textContent = 'Confirmer la mise à jour';
      confirmBtn.style.marginTop = '8px';
      confirmBtn.addEventListener('click', async () => {
        ctx.dock.echo(`grimoire upgrade-flow run --executor interactive${slug ? ' # ' + slug : ''}`);
        confirmBtn.disabled = true;
        confirmBtn.textContent = 'Mise à jour en cours…';
        const progress = row(dot('acc'), text('span', 'lbl', "Mise à jour en cours — jusqu'à une minute, ne ferme pas cet onglet."));
        preview.append(progress);
        const result = await ctx.api.updateProject(slug, true).catch((error) => ({ ok: false, error: error.message }));
        progress.remove();
        // Sans rien à retirer, le flow se termine seul : aucun checkpoint à signaler.
        const awaiting = result.state === 'upgraded-checkpoint-pending';
        preview.append(text('div', 'lbl', !result.ok
          ? ('Échec de la mise à jour' + (result.error ? ` : ${result.error}` : '.'))
          : awaiting
            ? "Mis à jour — le flow s'est arrêté au checkpoint final, jamais décidé à ta place."
            : 'Mise à jour terminée.'));
        if (awaiting && result.removals?.length) {
          const list = document.createElement('ul');
          for (const item of result.removals) list.append(text('li', 'mono', item.replace(/^orphan:/, '')));
          preview.append(text('div', 'lbl', "Serait supprimé (rien ne l'est sans toi) :"), list);
        }
        if (awaiting && result.removalsError) {
          preview.append(text('div', 'lbl', `Impossible de lister ce qui serait supprimé (${result.removalsError}). Corrige, puis relance.`));
        }
        if (result.nodes) preview.append(renderNodeList(result.nodes));
        if (result.backupPath) preview.append(text('div', 'lbl', `Sauvegarde : ${result.backupPath}`));
        if (result.moved?.length) {
          const old = result.moved.length > 1 ? `${result.moved.length} anciens fichiers du kit rangés` : '1 ancien fichier du kit rangé';
          preview.append(text('div', 'lbl', `${old} dans le dossier orphans/ de la sauvegarde.`));
        }
        // `proposals` est joint par le backend dès que le run les connaît —
        // `completed`, `upgraded-checkpoint-pending` ET `upgraded-but-failed`
        // (`project_update.py::_run_upgrade_flow`) — jamais seulement sur
        // succès. Garder cette condition sur `result.ok` (issue #538) faisait
        // disparaître la section Propositions ET son rafraîchissement dès
        // qu'`apply` refusait après écriture, alors que des propositions
        // pouvaient déjà être en attente (ou tout juste écrites par ce run
        // avant l'échec) : `state: "upgraded-but-failed"` implique toujours
        // `ok: false` (`_derive_state`), les deux blocs ci-dessous restaient
        // donc systématiquement morts sur cet état précis.
        const hasProposals = Array.isArray(result.proposals);
        if (hasProposals && result.proposals.length) {
          preview.append(text('div', 'lbl', `${result.proposals.length} proposition(s) en attente — voir la section Propositions ci-dessous.`));
        }
        confirmBtn.remove();
        // La fiche réapparaît sous le déroulé : c'est là que vivent les Propositions.
        wrap.hidden = false;
        if (result.ok && !awaiting) {
          apercu.kit({ ...health?.kit, scaffolded: true, upToDate: true });
          kitRow.className = 'chip pill ok';
          kitRow.textContent = 'à jour';
          const kitCell = kpi.querySelector('.kpi-item .kpi-val');
          if (kitCell) {
            kitCell.textContent = 'à jour';
            kitCell.title = 'à jour';
            const tile = kitCell.closest('.kpi-item');
            if (tile) { tile.dataset.kind = 'word'; tile.dataset.tone = 'ok'; }
          }
          if (behindBlock) { behindBlock.remove(); behindBlock = null; }
        }
        if (awaiting) {
          markKitCheckpointPending(result.runId);
          // Un run qui a quelque chose à retirer s'arrête, non décidé, au
          // checkpoint `destructive` — le bouton « Revoir dans l'IDE » doit le
          // refléter tout de suite, sans attendre un rechargement complet
          // de la fiche. N'a de sens que sur un run qui a réellement atteint
          // ce checkpoint : jamais sur `upgraded-but-failed`, dont le nœud en
          // échec (`apply`) précède `destructive` dans le déroulé.
          checkpointPendingRunId = result.runId;
          actionsBlock.classList.remove('tech-only');
        }
        if (result.ok || hasProposals) {
          // Le prochain retour sur la Flotte servirait sinon le blob mis
          // en cache d'avant la mise à jour jusqu'à 60 s (issue #510 point
          // 5). Le cache ne porte plus qu'un seul appel `/api/fleet` pour
          // tout le registre (#541) : on l'invalide en entier, ce qui reste
          // moins cher qu'avant (un seul appel réseau au prochain retour,
          // pas 2×N).
          invalidateFleetCache();
          // Jamais `options.refresh()` ici : il redessine toute la fiche et
          // effacerait ce déroulé à l'instant même où on vient de le montrer
          // (constat terrain, issue #506 — « l'Inspecteur revient
          // silencieusement à l'état initial »). Seules les propositions (et
          // la table d'agents qu'elles peuvent alimenter) ont besoin d'une
          // lecture fraîche ; `refreshProposals` — définie plus bas dans
          // cette même fiche — s'en charge sans toucher au reste du DOM.
          refreshProposals();
        }
      });
      preview.append(confirmBtn);
    } catch (error) {
      preview.replaceChildren(text('div', 'lbl', 'refusé : ' + error.message));
    } finally {
      updateBtn.disabled = false;
      updateBtn.textContent = 'Mettre à jour — aperçu';
    }
  });
  actionsBlock.append(updateBtn);

  // ── Revoir dans l'IDE (issue #520, lot 2) ───────────────────────────────
  //
  // `grimoire upgrade-flow run` s'arrête volontairement, non décidé, au
  // checkpoint `destructive` ou sur une proposition V1 — rien depuis le
  // cockpit n'aidait jusqu'ici à ouvrir la revue de ces décisions ailleurs
  // que par la CLI à la main. Ce bouton n'écrit jamais rien lui-même : il
  // ne fait que préparer le texte que `/grimoire-upgrade-review` (le
  // prompt mission pack, issue #520 lot 1) attend, et le mettre à
  // disposition — presse-papiers si possible, affiché sinon. Aucun lien
  // d'ouverture d'IDE : rien dans ce projet ne déclare d'éditeur ouvrable
  // (aucun schéma `vscode://`, aucun champ de config) — inventer ce lien
  // promettrait une action que le cockpit ne peut pas tenir.
  //
  // Présent dans la page seulement s'il y a un travail réel à revoir —
  // jamais un bouton greyé sans objet, ni un bouton toujours là qui
  // inviterait à « revoir » un projet sans rien en attente.
  function pendingProposalSlugs(payload) {
    return (payload?.proposals || []).filter((p) => p.status === 'pending').map((p) => p.slug);
  }

  const reviewBtn = document.createElement('button');
  reviewBtn.type = 'button';
  reviewBtn.className = 'btn';
  reviewBtn.textContent = "Revoir dans l'IDE";
  const reviewPreview = document.createElement('div');
  // Classe distincte de `.pl-preview` (même style, voir piloter.css) :
  // le bouton « Mettre à jour » a déjà son propre `.pl-preview` dans le même
  // bloc d'actions — un sélecteur `.pl-preview` unique doit continuer à n'en
  // trouver qu'un (tests e2e existants, `test_workspace_cockpit_upgrade_
  // flow.py`).
  reviewPreview.className = 'pl-review-preview';
  reviewPreview.hidden = true;

  let pendingSlugs = [];
  function updateReviewButton(payload) {
    pendingSlugs = pendingProposalSlugs(payload);
    const hasWork = pendingSlugs.length > 0 || Boolean(checkpointPendingRunId);
    if (hasWork) {
      if (!reviewBtn.isConnected) actionsBlock.append(reviewBtn, reviewPreview);
    } else {
      reviewBtn.remove();
      reviewPreview.remove();
      reviewPreview.hidden = true;
    }
  }
  updateReviewButton(sheet.proposals);

  reviewBtn.addEventListener('click', async () => {
    const runId = checkpointPendingRunId || latestUpgradeRun?.runId || '';
    const toPaste = ['/grimoire-upgrade-review', runId, ...pendingSlugs].filter(Boolean).join(' ');
    const reviewCmd = `grimoire upgrade-flow review${slug ? ' # ' + slug : ''}`;
    ctx.dock.echo(reviewCmd);

    let copied = false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(toPaste);
        copied = true;
      }
    } catch (_error) {
      copied = false;
    }

    reviewPreview.hidden = false;
    reviewPreview.replaceChildren();
    reviewPreview.append(text('div', null, copied
      ? 'Copié dans le presse-papiers :'
      : 'Presse-papiers indisponible — copie ce texte à la main :'));
    const pasteCode = document.createElement('code');
    pasteCode.className = 'mono';
    pasteCode.textContent = toPaste;
    reviewPreview.append(pasteCode);
    reviewPreview.append(text('div', 'lbl', "Aucun IDE ouvrable déclaré pour ce projet — colle ce texte dans l'outil de ton choix, ou lance directement dans le projet :"));
    const cliCode = document.createElement('code');
    cliCode.className = 'mono';
    cliCode.textContent = 'grimoire upgrade-flow review';
    reviewPreview.append(cliCode);
  });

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

  // ── Propositions (#395) : section agents, sous la table ────────────────
  //
  // Accepter en crée un — l'agent nouvellement écrit doit apparaître dans la
  // table juste au-dessus sans recharger toute la fiche, donc son callback
  // re-fetch `agents()` en plus de `proposals()`.
  let proposalsPayload = sheet.proposals;
  let proposalsSection = null;

  const refreshProposals = async () => {
    const [freshProposals, freshAgents] = await Promise.all([
      ctx.api.proposals(slug).catch(() => proposalsPayload),
      ctx.api.agents(slug).catch(() => agentsPayload),
    ]);
    proposalsPayload = freshProposals;
    agentsPayload = freshAgents;
    updateReviewButton(proposalsPayload);
    const freshProposalsSection = renderProposalsSection(ctx, proposalsPayload, refreshProposals, slug);
    proposalsSection.replaceWith(freshProposalsSection);
    proposalsSection = freshProposalsSection;
    const freshAgentsSection = renderAgentsTable(ctx, agentsPayload, selectedAgent, selectAgent);
    agentsSection.replaceWith(freshAgentsSection);
    agentsSection = freshAgentsSection;
  };

  proposalsSection = slow
    ? loadingSection('Propositions', 'Chargement des propositions…')
    : renderProposalsSection(ctx, proposalsPayload, refreshProposals, slug);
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
      updateReviewButton(proposalsPayload);
      const fresh = renderProposalsSection(ctx, proposalsPayload, refreshProposals, slug);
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
