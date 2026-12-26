// Projets › « Nouveau projet » : un nom, un dossier, et c'est tout. Les autres choix ont une valeur par défaut, et ne se
// montrent qu'avec les détails techniques. La création est celle de `grimoire up` (`POST /api/projects/create`, #172).

import { el } from '../assistant/dom.js';
import { openable } from '../project_choice.js';
import { actionStatus, failureText, icon, setActionStatus } from '../shell.js';
import { folderName, folderSentence, usualFolder } from './nouveau-projet-logic.js';

const text = (tag, className, value) => el(tag, { class: className, text: value });

let nextField = 0;

/** Un champ et son étiquette ; un clic sur l'étiquette va au champ. */
export function fieldRow(labelText, node) {
  const wrap = document.createElement('div');
  wrap.className = 'pl-field';
  const label = document.createElement('label');
  label.textContent = labelText;
  if (node.matches('input, select, textarea')) label.htmlFor = node.id = node.id || `pl-field-${nextField += 1}`;
  wrap.append(label, node);
  return wrap;
}

// Champs partagés par les deux formulaires de setup — celui qui initialise le
// projet déjà servi (`renderSetupWizard`, piloter.js) et celui qui en crée un nouveau
// depuis le portefeuille (`newProject`, #172). Un seul endroit
// qui sait construire les questions, le sélecteur de backend et les needs, et
// lire leur valeur : les deux formulaires ne diffèrent que par leur cible (le
// projet servi, ou un chemin choisi) et leur appel API final.
//
// #888 : l'archétype n'est plus demandé — trois questions (pile, qui
// travaille, domaine) le déduisent, par le même module que `grimoire init`
// (`GET /api/setup/questions`). `options.prefill === false` (nouveau projet,
// autre dossier) ne lit pas la détection du projet servi ; `options.askName ===
// false` : le nom est déjà demandé ailleurs, `payload({ name })` le donne. Sans
// réponse du serveur (ancien hôte), le sélecteur d'archétype historique reste le repli.
export async function setupFields(ctx, wrap, options = {}) {
  const prefill = options.prefill !== false;
  const [archetypes, backendsPayload, needsPayload, questionsPayload] = await Promise.all([
    ctx.api.archetypesCatalogue().catch(() => []),
    ctx.api.backendsCatalogue().catch(() => ({ backends: [] })),
    ctx.api.needsCatalogue().catch(() => ({ needs: [], suggested: [] })),
    ctx.api.setupQuestions(null, prefill).catch(() => null),
  ]);

  const nameInput = document.createElement('input');
  nameInput.type = 'text';
  nameInput.placeholder = ctx.host.project || 'nom du projet';
  const userInput = document.createElement('input');
  userInput.type = 'text';
  userInput.placeholder = 'ton nom';

  // Repli historique (hôte sans `/api/setup/questions`) : un sélecteur d'archétype.
  const archSelect = document.createElement('select');
  for (const a of (archetypes || [])) {
    const opt = document.createElement('option');
    opt.value = a.id;
    opt.textContent = a.name || a.id;
    archSelect.append(opt);
  }
  if (!archSelect.options.length) {
    const opt = document.createElement('option');
    opt.value = 'minimal';
    opt.textContent = 'minimal';
    archSelect.append(opt);
  }

  // Les trois questions (#888). `deduced` suit la dernière réponse du serveur.
  const questions = questionsPayload && Array.isArray(questionsPayload.questions) ? questionsPayload : null;
  let deduced = questions ? questions.deduction : null;
  const stackChecks = {};
  const whoSelect = document.createElement('select');
  const domainSelect = document.createElement('select');
  const deducedLine = text('p', 'lbl', '');
  const questionRows = [];
  if (questions) {
    const byId = Object.fromEntries(questions.questions.map((q) => [q.id, q]));
    const answers = questions.answers || {};
    const stackWrap = document.createElement('div');
    stackWrap.className = 'pl-tool-opts';
    for (const o of (byId.stack ? byId.stack.options : [])) {
      const label = document.createElement('label');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = (answers.stack || []).includes(o.id);
      if (o.hint) label.title = o.hint;
      stackChecks[o.id] = cb;
      label.append(cb, document.createTextNode(o.label));
      stackWrap.append(label);
    }
    const fillSelect = (select, q, current) => {
      for (const o of (q ? q.options : [])) {
        const opt = document.createElement('option');
        opt.value = o.id;
        opt.textContent = o.hint ? `${o.label} — ${o.hint}` : o.label;
        opt.selected = o.id === current;
        select.append(opt);
      }
    };
    fillSelect(whoSelect, byId.who, answers.who);
    fillSelect(domainSelect, byId.domain, answers.domain);
    questionRows.push(
      fieldRow(byId.stack ? byId.stack.prompt : 'stack', stackWrap),
      fieldRow(byId.who ? byId.who.prompt : 'who', whoSelect),
      fieldRow(byId.domain ? byId.domain.prompt : 'domain', domainSelect),
      deducedLine,
    );
  }
  const currentAnswers = () => ({
    stack: Object.keys(stackChecks).filter((id) => stackChecks[id].checked).join(','),
    who: whoSelect.value,
    domain: domainSelect.value,
  });
  const renderDeduced = () => {
    if (!deduced) return;
    const parts = [`archétype déduit : ${deduced.archetypes.join(' + ')}`, `profil du standard : ${deduced.standard_profile}`];
    if ((deduced.stack_skills || []).length) parts.push(`skills : ${deduced.stack_skills.join(', ')}`);
    if ((deduced.expertises || []).length) parts.push(`expertises à attacher : ${deduced.expertises.join(', ')}`);
    deducedLine.textContent = parts.join(' · ');
  };
  const refreshDeduction = async () => {
    try {
      const payload = await ctx.api.setupQuestions(currentAnswers(), prefill);
      if (payload && payload.deduction) {
        deduced = payload.deduction;
        renderDeduced();
      }
    } catch (_error) {
      // la dernière déduction connue reste affichée
    }
  };
  if (questions) {
    renderDeduced();
    for (const cb of Object.values(stackChecks)) cb.addEventListener('change', refreshDeduction);
    whoSelect.addEventListener('change', refreshDeduction);
    domainSelect.addEventListener('change', refreshDeduction);
  }
  const archetypeValue = () => (deduced ? deduced.archetype : archSelect.value);

  const backendSelect = document.createElement('select');
  const autoOpt = document.createElement('option');
  autoOpt.value = 'auto';
  autoOpt.textContent = 'auto (recommandé)';
  backendSelect.append(autoOpt);
  for (const b of (backendsPayload.backends || [])) {
    if (b.id === 'auto') continue;
    const opt = document.createElement('option');
    opt.value = b.id;
    opt.textContent = b.label || b.id;
    backendSelect.append(opt);
  }

  // Les suggestions lisent le projet ouvert : sans objet pour un projet qui n'existe pas encore.
  const suggested = prefill ? needsPayload.suggested || [] : [];
  const suggestedIds = new Set(suggested.map((s) => s.id));
  const needsWrap = document.createElement('div');
  needsWrap.className = 'pl-tool-opts';
  const needChecks = {};
  // Précochés : suggestions du scan (B3) et besoins déduits de « qui travaille » (#888).
  const deducedNeeds = new Set(deduced ? (deduced.needs || []) : []);
  for (const n of (needsPayload.needs || [])) {
    const label = document.createElement('label');
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = suggestedIds.has(n.id) || deducedNeeds.has(n.id);
    if (n.rationale) label.title = n.rationale;
    needChecks[n.id] = cb;
    label.append(cb, document.createTextNode(n.label || n.id));
    needsWrap.append(label);
  }
  if (suggested.length) {
    const hint = suggested.map((s) => s.reason).join(' · ');
    wrap.append(text('p', 'lbl', 'Suggéré pour ce projet : ' + hint));
  }

  wrap.append(
    ...(options.askName === false ? [] : [fieldRow('nom', nameInput)]),
    fieldRow('ton nom', userInput),
    ...(questions ? questionRows : [fieldRow('archétype', archSelect)]),
    fieldRow('mémoire', backendSelect),
    fieldRow('besoins (standard agentique)', needsWrap),
  );

  return {
    summary: () => `--archetype ${archetypeValue()} --backend ${backendSelect.value}`,
    payload: (extra) => ({
      name: nameInput.value.trim(),
      user: userInput.value.trim(),
      archetype: archetypeValue(),
      backend: backendSelect.value,
      needs: Object.keys(needChecks).filter((id) => needChecks[id].checked),
      ...extra,
    }),
  };
}

/** Pourquoi le projet n'a pas été créé, et quoi faire. */
function whyNot(error) {
  if (error.code === 409) return 'Il y a déjà un projet dans ce dossier : ouvre-le, ou choisis un autre dossier.';
  if (error.code === 403) return 'Grimoire ne peut pas écrire à cet endroit : choisis un dossier dans ton dossier personnel, ou à côté d’un de tes projets.';
  return failureText(error);
}

function projectForm(ctx, { onCreated, onCancel }) {
  const name = el('input', { type: 'text', 'data-role': 'new-project-name', autocomplete: 'off', placeholder: 'Exemple : Site de la boulangerie' });
  const folder = el('input', {
    type: 'text', 'data-role': 'new-project-folder', autocomplete: 'off', spellcheck: 'false', placeholder: 'Exemple : /home/moi/Projets/boulangerie',
  });
  const choices = el('div', { class: 'tech-only' });
  const status = actionStatus();
  const submit = el('button', { type: 'submit', class: 'btn pri', text: 'Créer le projet' });
  // Un dossier déjà pris s'ouvre ; s'il manquait à la liste, il y entre.
  const existing = el('button', { type: 'button', class: 'btn', hidden: true, text: 'Ouvrir ce projet', on: { click: () => {
    ctx.api.registryAdd(folder.value.trim()).then(({ slug }) => onCreated(slug), (error) => setActionStatus(status, failureText(error), 'bad'));
  } } });

  const home = el('span', { hidden: true, text: ' « ~ » est ton dossier personnel.' });

  // Une phrase à la place du chemin ; le champ ne vient que si on veut le changer, ou s'il faut le corriger.
  const said = el('span');
  const fullPath = el('span', { class: 'tech-only' });
  const change = el('button', { type: 'button', class: 'as-link', text: 'Changer', on: { click: () => { showFolder(); folder.focus(); } } });
  const sentence = el('p', { class: 'lbl', 'data-role': 'new-project-where' }, said, ' ', change, ' ', fullPath);
  const where = el('div', { hidden: true },
    fieldRow('Où le ranger sur cet ordinateur ?', folder),
    el('p', { class: 'lbl' }, 'Tu peux garder ce dossier. S’il n’existe pas, il est créé ; s’il existe, rien n’y est supprimé.', home));
  const showFolder = () => { where.hidden = false; sentence.hidden = true; };

  let usual = usualFolder([]);
  let chosen = false; // la personne a écrit son dossier : le nom ne le change plus
  const explainHome = () => { home.hidden = !folder.value.startsWith('~'); };
  const proposeFolder = () => {
    if (!chosen) folder.value = folderName(name.value) && usual + folderName(name.value);
    explainHome();
    said.textContent = folderSentence(folder.value || usual);
    fullPath.textContent = folder.value || usual;
  };
  proposeFolder();
  name.addEventListener('input', proposeFolder);
  folder.addEventListener('input', () => { chosen = folder.value !== ''; existing.hidden = true; explainHome(); });
  ctx.api.projects().then(({ projects = [] }) => { usual = usualFolder(openable(projects)); proposeFolder(); }, () => { /* elle l'écrit */ });
  const details = setupFields(ctx, choices, { prefill: false, askName: false });

  const ask = (field, message) => {
    if (field === folder) showFolder();
    setActionStatus(status, message, 'bad');
    field.focus();
  };
  async function create(event) {
    event.preventDefault();
    const path = folder.value.trim();
    if (!path && !name.value.trim()) { ask(name, 'Donne-lui d’abord un nom.'); return; }
    if (!path) { ask(folder, 'Dis aussi où le ranger.'); return; }
    submit.disabled = true;
    setActionStatus(status, 'Création du projet… Cela prend quelques secondes.');
    try {
      const fields = await details;
      ctx.dock.echo(`grimoire up ${path} ${fields.summary()}`);
      const { slug, run } = await ctx.api.createProject(fields.payload({ path, name: name.value.trim() }));
      // `doctor` ne crée rien : ce qu'il signale se lit dans le projet.
      const failed = (run?.steps || []).find((done) => done.status === 'failed' && done.step !== 'doctor');
      if (!failed) { onCreated(slug); return; }
      setActionStatus(status, `Le projet est créé, mais une étape a échoué : ${failed.detail || failed.step}.`, 'bad');
      submit.replaceWith(el('button', { type: 'button', class: 'btn pri', text: 'Ouvrir le projet', on: { click: () => onCreated(slug) } }));
    } catch (error) {
      submit.disabled = false;
      existing.hidden = error.code !== 409;
      if ([400, 403, 409].includes(error.code)) showFolder(); // on ne corrige pas ce qu'on ne voit pas
      setActionStatus(status, `Le projet n’a pas été créé. ${whyNot(error)}`, 'bad');
    }
  }

  return el('form', { class: 'pl-new', novalidate: true, 'aria-label': 'Nouveau projet', on: { submit: create } },
    fieldRow('Comment s’appelle ton projet ?', name),
    sentence,
    where,
    choices,
    el('div', { class: 'pl-new-actions' }, submit, existing, el('button', { type: 'button', class: 'btn', text: 'Annuler', on: { click: onCancel } })),
    status);
}

/**
 * Le bouton « Nouveau projet » et le formulaire qu'il déplie : `{ button, panel }`. À créer une fois par visite : la page
 * se redessine quand ses lectures arrivent, et ce qui est écrit doit y survivre.
 */
export function newProject(ctx, { onCreated }) {
  const panel = el('div', { hidden: true, 'data-role': 'new-project' });
  const show = (open) => {
    button.setAttribute('aria-expanded', String(open));
    panel.hidden = !open;
    panel.replaceChildren(...(open ? [projectForm(ctx, { onCreated: (slug) => { show(false); onCreated(slug); }, onCancel: () => { show(false); button.focus(); } })] : []));
    if (open) panel.querySelector('input').focus();
  };
  const button = el('button', { type: 'button', class: 'btn pri', 'aria-expanded': 'false', on: { click: () => show(panel.hidden) } }, icon('plus'), 'Nouveau projet');
  return { button, panel };
}
