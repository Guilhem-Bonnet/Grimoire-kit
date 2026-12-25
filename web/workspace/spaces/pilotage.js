// Pilotage de l'orchestrateur — pause, reprise, disjoncteur (fiche Piloter et vue « Tous les projets »).
//
// Tout vient de `GET /api/workspace/pilotage` (grimoire/tools/workspace_pilotage.py) : l'état est relu, jamais celui du
// dernier clic. Les gestes (`POST pilotage/...`) sont des gestes d'humain : chacun passe par un dialogue qui dit CE QUI
// va se passer, demande la clé de contrôle (le jeton de session ne suffit pas, comme pour le pilote automatique ; la
// clé n'est gardée qu'en mémoire de page) et nomme le projet visé dans l'URL et dans le corps. Une pause posée par
// quelqu'un d'autre (règle d'usage, autre humain) s'affiche avec son auteur et son motif, et le dialogue de reprise le
// redit avant de la lever. Aucun réglage de rôle ni de cadence ici : ils ne sont que lus.

import { api } from '../api.js';
import { icon, keyHelp } from '../shell.js';
import {
  appliedPause, authorityLine, availableGestures, confirmLines, gestureNotice, isAsleep, machineStops, noteKeeper, pauseMeta,
  pilotConfirmLines, pilotToggle, rowSentence,
} from './pilotage-logic.js';

function el(tag, className, textContent) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (textContent !== undefined) node.textContent = textContent;
  return node;
}

// ── Dialogue unique : ce qui va se passer, la clé de contrôle, un motif ──────────

let controlKey = '';

function field(labelText, control) {
  const label = el('label', 'pi-field');
  label.append(el('span', null, labelText), control);
  return label;
}

/**
 * Demande confirmation, clé de contrôle et motif. Résout `{ key, reason, mode }` ou `null` (annulé).
 * `error` : le refus de la tentative précédente (clé fausse), affiché dans le dialogue.
 */
export function askGesture({ title, lines, reasonLabel = '', reasonRequired = false, modes = null, confirmLabel, error = '' }) {
  return new Promise((resolve) => {
    const dialog = el('dialog', 'kn-confirm-project pi-dialog');
    dialog.setAttribute('aria-label', title);
    const form = el('form', 'kn-confirm-project-box pi-form');
    form.method = 'dialog';
    form.append(el('h2', null, title));
    for (const line of lines) form.append(el('p', null, line));
    let mode = null;
    if (modes) {
      mode = el('div', 'pi-modes');
      mode.setAttribute('role', 'radiogroup');
      mode.setAttribute('aria-label', 'Mode');
      modes.forEach((m, index) => {
        const label = el('label', 'pi-mode');
        const radio = document.createElement('input');
        radio.type = 'radio';
        radio.name = 'pi-mode';
        radio.value = m.value;
        radio.checked = index === 0;
        label.append(radio, el('span', null, m.label));
        mode.append(label);
      });
      form.append(mode);
    }
    let reason = null;
    if (reasonLabel) {
      reason = document.createElement('input');
      reason.type = 'text';
      reason.maxLength = 200;
      reason.required = reasonRequired;
      reason.autocomplete = 'off';
      form.append(field(reasonLabel, reason));
    }
    const key = document.createElement('input');
    key.type = 'password';
    key.autocomplete = 'off';
    key.spellcheck = false;
    key.required = true;
    key.value = controlKey;
    form.append(field('Clé de contrôle', key), keyHelp());
    const note = el('p', 'pi-error', error);
    note.setAttribute('role', 'alert');
    note.hidden = !error;
    form.append(note);
    const actions = el('div', 'kn-confirm-project-actions');
    const cancel = el('button', 'btn ghost', 'Annuler');
    cancel.type = 'button';
    const ok = el('button', 'btn pri', confirmLabel);
    ok.type = 'submit';
    actions.append(cancel, ok);
    form.append(actions);
    dialog.append(form);
    document.body.append(dialog);

    let result = null;
    const done = () => { dialog.removeEventListener('close', done); dialog.remove(); resolve(result); };
    dialog.addEventListener('close', done);
    cancel.addEventListener('click', () => dialog.close());
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      controlKey = key.value.trim();
      const picked = mode ? mode.querySelector('input:checked') : null;
      result = { key: controlKey, reason: reason ? reason.value.trim() : '', mode: picked ? picked.value : null };
      dialog.close();
    });
    dialog.showModal();
    (reason || key).focus();
  });
}

/**
 * Joue un geste jusqu'au bout : dialogue, appel, et nouvelle demande de clé si elle est refusée (403).
 * Résout la réponse du serveur, ou `null` si l'humain a annulé.
 */
export async function runGesture(options, call) {
  let error = '';
  for (;;) {
    const answer = await askGesture({ ...options, error });
    if (!answer) return null;
    try {
      return await call(answer);
    } catch (failure) {
      if (failure && failure.code === 403) {
        controlKey = '';
        error = 'Clé refusée : relisez-la dans votre terminal.';
        continue;
      }
      throw failure;
    }
  }
}

const bodyOf = (answer, extra = {}) => ({ ...(answer.reason ? { reason: answer.reason } : {}), ...extra });

/** L'appel de l'API qui correspond à un geste du bloc. */
function callFor(gesture, slug, state) {
  return (answer) => {
    if (gesture === 'resume') return api.pilotageGesture('resume', slug, {}, answer.key);
    if (gesture === 'reset') return api.pilotageGesture('breaker/reset', slug, {}, answer.key);
    if (gesture === 'trip') return api.pilotageGesture('breaker/trip', slug, bodyOf(answer), answer.key);
    const replace = !!(state.pause && state.pause.project);
    return api.pilotageGesture('pause', slug, bodyOf(answer, { mode: gesture === 'hold' ? 'hold' : 'drain', ...(replace ? { replace: true } : {}) }), answer.key);
  };
}

function dialogOptions(gesture, state, name) {
  const titles = {
    drain: `Mettre « ${name} » en pause`, hold: `Tout arrêter dans « ${name} »`, resume: `Reprendre « ${name} »`,
    reset: 'Autoriser de nouveau les lancements', trip: 'Bloquer les lancements',
  };
  const labels = { drain: 'Mettre en pause', hold: 'Tout arrêter', resume: 'Reprendre', reset: 'Autoriser', trip: 'Bloquer' };
  const asksReason = gesture === 'drain' || gesture === 'hold' || gesture === 'trip';
  return {
    title: titles[gesture], lines: confirmLines(gesture, state, name), confirmLabel: labels[gesture],
    reasonLabel: asksReason ? (gesture === 'trip' ? 'Motif (obligatoire)' : 'Motif (facultatif)') : '',
    reasonRequired: gesture === 'trip',
  };
}

function button(g, onClick) {
  const node = el('button', `btn${g.quiet ? ' ghost' : ''}${g.tech ? ' tech-only' : ''}`);
  node.type = 'button';
  node.dataset.gesture = g.id;
  node.append(icon(g.icon), g.label);
  node.addEventListener('click', onClick);
  return node;
}

// ── La fiche d'un projet ────────────────────────────────────────────────────────

function rolesLine(roles) {
  if (!roles) return null;
  if (roles.error) return `Rôles : politique illisible (${roles.error})`;
  const parts = [];
  for (const [name, role] of Object.entries(roles.roles || {})) {
    const bits = [role.enabled ? 'activé' : 'désactivé'];
    if (role.enabled && role.wip) bits.push(`${role.wip} en même temps`);
    if (role.enabled && role.sessions_per_day) {
      bits.push(role.sessions_today === null || role.sessions_today === undefined
        ? `plafond ${role.sessions_per_day}/jour (consommation non lue)`
        : `${role.sessions_today}/${role.sessions_per_day} sessions aujourd’hui`);
    }
    parts.push(`${name} ${bits.join(', ')}`);
  }
  return parts.length ? `Rôles : ${parts.join(' · ')}` : null;
}

function timerLine(timer) {
  if (!timer) return null;
  if (!timer.installed) return 'Rien ne se lance tout seul.';
  const every = timer.interval_minutes ? `toutes les ${timer.interval_minutes} minutes` : 'période non lue';
  return `Des tâches se lancent toutes seules (${every}).`;
}

function renderInto(node, ctx, slug, name, state, onChange, keeper, running) {
  node.replaceChildren();
  const h = el('h3', 'tech-only');
  h.append(icon('bolt'), document.createTextNode('Pilotage'));
  node.append(h);
  if (!state) {
    node.append(el('p', 'pi-line', 'Pilotage illisible — la lecture a échoué, rien n’est deviné.'));
    return;
  }
  const line = el('p', 'pi-line tech-only', state.sentence);
  line.dataset.state = state.state;
  node.append(line);
  const flag = appliedPause(state.pause);
  if (flag) {
    const meta = el('p', 'pi-meta tech-only', pauseMeta(flag));
    meta.dataset.foreign = String(!!flag.foreign);
    node.append(meta);
  }
  if (state.pause && state.pause.machine && !(state.pause && state.pause.project)) {
    node.append(el('p', 'pi-meta', 'Pause de toute la machine : elle se lève depuis « Tous les projets ».'));
  }
  const note = el('p', 'pi-note', keeper.get());
  note.setAttribute('role', 'status');
  note.hidden = !keeper.get();
  const bar = el('div', 'pi-actions');
  const disabled = ctx.host.readOnly ? 'Cockpit en lecture seule : le pilotage se règle depuis le projet.' : '';
  for (const g of availableGestures(state, 'project', { running })) {
    const b = button(g, async () => {
      b.disabled = true;
      try {
        const answer = await runGesture(dialogOptions(g.id, state, name), callFor(g.id, slug, state));
        if (answer) { if (onChange) onChange(answer); }
      } catch (failure) {
        keeper.set(`Pilotage : ${failure && failure.message ? failure.message : 'geste refusé'}`);
        note.hidden = false;
        note.textContent = keeper.get();
      } finally {
        b.disabled = !!disabled;
      }
    });
    if (disabled) { b.disabled = true; b.title = disabled; }
    bar.append(b);
  }
  node.append(bar, note);
  if (bar.querySelector('[data-gesture="drain"]:not(.tech-only)')) {
    node.append(el('p', 'pi-meta', 'Rien n’est perdu : tu reprends quand tu veux.'));
  }
  const facts = el('ul', 'pi-facts tech-only');
  for (const text of [timerLine(state.timer), rolesLine(state.roles)]) if (text) facts.append(el('li', null, text));
  if (state.breaker && !state.breaker.open && state.breaker.failures) {
    facts.append(el('li', null, `Lancements autorisés : ${state.breaker.failures} échec(s) de suite sur ${state.breaker.threshold}.`));
  }
  node.append(facts);
}

/**
 * Le bloc « Pilotage » de la fiche d'un projet : `{ node, refresh }`. L'hôte insère `node` et branche `refresh` sur le
 * pouls de la coque (`ctx.live`) ; le bloc ne sonde jamais de lui-même. `onState` : chaque état lu, pour la phrase
 * du haut de la fiche ; `setRunning` : des tâches tournent, « Tout arrêter » se montre.
 */
export function renderPilotagePanel(ctx, { slug, name, initial = null, running = false, onState = () => {} }) {
  const node = el('section', 'pl-section pi-panel');
  node.dataset.panel = 'pilotage';
  let generation = 0;
  let current = initial;
  const keeper = noteKeeper();
  const paint = (state) => { current = state; renderInto(node, ctx, slug, name, state, apply, keeper, running); onState(state); };
  const setRunning = (next) => { running = next; if (current) paint(current); };
  const refresh = async () => {
    const mine = ++generation;
    const state = await api.pilotage(slug).catch(() => null);
    if (ctx.signal.aborted || mine !== generation) return;
    paint(state);
  };
  function apply(answer) {
    generation += 1;
    keeper.set(gestureNotice(answer)); // avant le rendu : tout repaint suivant (pouls) la remontre
    paint(answer.pilotage);
  }
  if (current) paint(current); else { node.append(el('p', 'pi-line tech-only', 'Chargement du pilotage…')); refresh(); }
  return { node, refresh, setRunning };
}

// ── La vue « Tous les projets » : une ligne par projet, et la machine ───────────

function projectRow(ctx, row, anchor, onChange) {
  const li = el('li', 'pi-row');
  li.dataset.project = row.slug;
  li.dataset.state = row.state;
  const head = el('div', 'pi-row-head');
  head.append(el('b', 'pi-row-name', row.name), el('span', 'pi-row-state', rowSentence(row)));
  li.append(head);
  const flag = row.pause && row.pause.project;
  if (flag) li.append(el('p', 'pi-meta', pauseMeta(flag)));
  const bar = el('div', 'pi-actions');
  for (const g of availableGestures(row, 'row')) {
    const b = button(g, async () => {
      b.disabled = true;
      try {
        const answer = await runGesture(dialogOptions(g.id, row, row.name), callFor(g.id, row.slug, row));
        if (answer) onChange(answer);
      } catch (failure) {
        li.append(el('p', 'pi-note', `Pilotage : ${failure && failure.message ? failure.message : 'geste refusé'}`));
      } finally {
        b.disabled = !!ctx.host.readOnly;
      }
    });
    bar.append(b);
  }
  li.append(bar);
  li.append(pilotBlock(ctx, row, onChange));
  return li;
}

// Le pilote automatique d'un projet NOMMÉ, depuis la vue globale : un interrupteur par ligne qui passe par la route
// d'écriture du projet visé (`?project=<slug>` et corps), derrière la clé de contrôle — rien de nouveau côté autorité.
// Le mandat n'est que lu : il ne s'accorde ni ne se révoque d'ici.
function pilotBlock(ctx, row, onChange) {
  const box = el('div', 'pi-pilot');
  box.dataset.pilot = row.slug;
  const line = el('p', 'pi-meta', authorityLine(row.authority));
  line.dataset.role = 'authority-line';
  box.append(line);
  const toggle = pilotToggle(row.authority, { readOnly: ctx.host.readOnly });
  if (!toggle.label) return box;
  const b = button({ id: 'pilot', label: toggle.label, icon: 'bolt', quiet: true }, async () => {
    b.disabled = true;
    try {
      const answer = await runGesture(
        {
          title: `${toggle.label} — ${row.name}`, lines: pilotConfirmLines(toggle.on, row.name),
          confirmLabel: toggle.on ? 'Allumer' : 'Éteindre',
        },
        (a) => api.autopilotSet(toggle.on, a.key, row.slug),
      );
      if (answer) onChange(answer);
    } catch (failure) {
      box.append(el('p', 'pi-note', `Pilote : ${failure && failure.message ? failure.message : 'geste refusé'}`));
    } finally {
      b.disabled = toggle.disabled;
    }
  });
  b.disabled = toggle.disabled;
  if (toggle.why) b.title = toggle.why;
  box.append(b);
  if (toggle.why) box.append(el('p', 'pi-meta', toggle.why));
  return box;
}

function machineRow(ctx, view, anchor, onChange) {
  const box = el('div', 'pi-machine');
  const flag = view.machine;
  box.dataset.state = flag ? 'pause' : 'actif';
  const text = flag
    ? `Toute la machine est en pause (${flag.mode === 'hold' ? 'tout est arrêté' : 'les sessions en cours finissent'}), ${pauseMeta(flag)}.`
    : 'La machine n’est pas en pause.';
  box.append(el('p', 'pi-line', text));
  if (!anchor) return box;
  const g = flag
    ? { id: 'machine-resume', label: 'Reprendre toute la machine', icon: 'play' }
    : { id: 'machine-pause', label: 'Mettre toute la machine en pause', icon: 'hourglass' };
  const b = button(g, async () => {
    b.disabled = true;
    try {
      const answer = flag
        ? await runGesture(
          {
            title: 'Reprendre toute la machine',
            lines: [`Cette pause est ${pauseMeta(flag)}. La lever permet de nouveau les lancements dans tous les projets.`], confirmLabel: 'Reprendre',
          },
          (a) => api.pilotageGesture('machine/resume', anchor, {}, a.key),
        )
        : await runGesture(
          {
            title: 'Mettre toute la machine en pause', lines: [machineStops(view.projects)], confirmLabel: 'Mettre en pause',
            reasonLabel: 'Motif (facultatif)',
            modes: [{ value: 'drain', label: 'Laisser finir les sessions en cours' }, { value: 'hold', label: 'Tout arrêter' }],
          },
          (a) => api.pilotageGesture('machine/pause', anchor, bodyOf(a, { mode: a.mode || 'drain', confirm: true }), a.key),
        );
      if (answer) onChange(answer);
    } catch (failure) {
      box.append(el('p', 'pi-note', `Pilotage : ${failure && failure.message ? failure.message : 'geste refusé'}`));
    } finally {
      b.disabled = !!ctx.host.readOnly;
    }
  });
  if (ctx.host.readOnly) b.disabled = true;
  box.append(b);
  return box;
}

/**
 * Ce que Grimoire lance tout seul, en vue globale : `{ node, refresh }`. Une ligne par projet (état, auteur et motif de la
 * pause, « Mettre en pause » / « Reprendre ») et le bouton de la machine. Quand rien ne se lance tout seul, une phrase le
 * dit et le reste vient avec les détails techniques. Les gestes de machine nomment un projet d'ancrage (le premier de la
 * liste) : l'hôte exige un projet cible explicite pour toute écriture.
 */
export function renderFleetPilotage(ctx) {
  const node = el('section', 'pl-section pi-panel pi-fleet-block');
  node.dataset.panel = 'pilotage-flotte';
  node.hidden = true; // tant que rien n'est lu
  let generation = 0;
  const paint = (view) => {
    node.hidden = false;
    node.replaceChildren();
    const h = el('h3');
    h.append(icon('bolt'), document.createTextNode('Ce que Grimoire lance tout seul'));
    node.append(h);
    if (!view) { node.append(el('p', 'pi-line', 'Impossible de savoir ce qui se lance tout seul : la lecture a échoué.')); return; }
    const anchor = view.projects.length ? view.projects[0].slug : '';
    const list = el('ul', 'pi-rows');
    for (const row of view.projects) list.append(projectRow(ctx, row, anchor, () => refresh()));
    const details = [machineRow(ctx, view, anchor, () => refresh()), list];
    if (!view.machine && view.projects.every(isAsleep)) {
      node.append(el('p', 'pi-line', 'Rien : Grimoire attend tes demandes.'));
      for (const part of details) part.classList.add('tech-only');
    }
    node.append(...details);
  };
  const refresh = async () => {
    const mine = ++generation;
    const view = await api.pilotagePortfolio().catch(() => null);
    if (ctx.signal.aborted || mine !== generation) return;
    paint(view);
  };
  refresh();
  return { node, refresh };
}
