// Dépenses — ce que les agents ont consommé aujourd'hui, la limite par jour et l'arrêt.
//
// Tout vient de `GET /api/workspace/depenses` (grimoire/tools/workspace_depenses.py), relu au pouls de la coque
// (`ctx.live`) : la page ne sonde jamais d'elle-même. Les gestes sont des gestes d'humain : chacun passe par le
// dialogue de la clé de contrôle du pilotage (`runGesture`). La limite s'écrit par `POST depenses/limite` ; bloquer,
// autoriser et tout arrêter sont les pauses de toute la machine déjà servies par `pilotage/machine/…`.
// Aucun `innerHTML` : tout le texte passe par `textContent`.

import { spaceHead } from '../shell.js';
import {
  CHOICES, EFFECT, SCALE, SOURCE_LABELS, UNIT, WHO_PAYS, blockedProjectsLine, cacheLine, capAlert, choiceFor, countedLine, headline,
  ignoredLine, limitSentence, parseMillions, priceLine, resetTime, runningLine, sourceRows, stopLines,
  switchState, tokensText,
} from '../depenses_logic.js';
import { runGesture } from './pilotage.js';

function el(tag, className, text, attrs) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null && text !== '') node.textContent = text;
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
  return node;
}

function card(role, title) {
  const section = el('section', 'dp-card', null, { 'data-role': role, 'aria-label': title });
  section.append(el('h3', null, title));
  return section;
}

const line = (text, className = 'dp-note', attrs) => (text ? el('p', className, text, attrs) : null);
const append = (node, ...children) => node.append(...children.filter(Boolean));

function todayCard(view) {
  const section = card('today', 'Consommation');
  append(
    section,
    el('p', 'dp-total', headline(view.tokens.total, view.ignored || view.notes.length), { 'data-role': 'total' }),
    line(cacheLine(view.tokens.cache_read), 'dp-note', { 'data-role': 'cache' }),
    line(priceLine(view.cost_usd, view.cost_status), 'dp-note', { 'data-role': 'price' }),
    line(WHO_PAYS, 'dp-note', { 'data-role': 'who-pays' }),
    line(UNIT, 'dp-note', { 'data-role': 'unit' }),
    line(ignoredLine(view.ignored), 'dp-warn', { 'data-role': 'ignored' }),
    ...view.notes.map((note) => line(note, 'dp-warn')),
  );
  return section;
}

function sourcesCard(ctx, view) {
  const rows = sourceRows(view.sources);
  if (!rows.length) return null;
  const section = card('sources', 'Qui consomme');
  const list = el('ul', 'dp-rows');
  const max = rows[0].tokens;
  for (const row of rows) {
    const item = el('li', 'dp-row', null, { 'data-source': row.id });
    const head = el('div', 'dp-row-head');
    head.append(el('span', 'dp-row-name', row.label), el('span', 'dp-row-value', row.text));
    const bar = el('div', 'dp-bar', null, {
      role: 'meter', 'aria-label': row.label, 'aria-valuemin': '0', 'aria-valuemax': String(max),
      'aria-valuenow': String(row.tokens), 'aria-valuetext': row.text,
    });
    const fill = el('span', 'dp-bar-fill');
    fill.style.width = `${row.width}%`;
    bar.append(fill);
    const see = el('button', 'dp-link', 'Voir les sessions', {
      type: 'button', 'data-control': `sessions-${row.id}`, 'aria-label': `Voir les sessions : ${SOURCE_LABELS[row.id]}`,
    });
    see.addEventListener('click', () => ctx.goto('travail', { view: 'sessions' }));
    item.append(head, bar, see);
    list.append(item);
  }
  section.append(list);
  return section;
}

/** La limite d'un projet. *draft* garde le choix en cours quand la page se relit. */
function limitCard(ctx, view, slug, draft, act) {
  const section = card('limit-card', 'Limite par jour');
  const { cap } = view;
  const resets = resetTime(view.resets_at);
  if (cap.error) {
    section.append(line(cap.error, 'dp-warn', { 'data-role': 'cap-alert' }));
    return section;
  }
  append(
    section,
    el('p', 'dp-strong', limitSentence(cap), { 'data-role': 'limit' }),
    line(capAlert(cap, resets), 'dp-warn', { 'data-role': 'cap-alert' }),
    line(countedLine(cap, view.sources.find((s) => s.id === 'grimoire')?.tokens), 'dp-note', { 'data-role': 'counted' }),
    line(SCALE, 'dp-note', { 'data-role': 'scale' }),
  );
  const current = String(cap.tokens_per_day);
  const picked = draft.choice ?? choiceFor(cap.tokens_per_day);
  const group = el('fieldset', 'dp-choices');
  group.append(el('legend', 'dp-note', 'Choisis une limite, en jetons par jour'));
  const custom = el('input', 'dp-input', null, {
    type: 'text', inputmode: 'decimal', autocomplete: 'off', 'data-control': 'custom', 'aria-label': 'Limite, en millions de jetons',
  });
  custom.value = draft.custom ?? (choiceFor(cap.tokens_per_day) === 'other' ? String(cap.tokens_per_day / 1e6).replace('.', ',') : '');
  const customRow = el('label', 'dp-custom');
  customRow.append(custom, el('span', 'dp-note', 'millions de jetons'));
  const save = el('button', 'btn pri', 'Enregistrer la limite…', { type: 'button', 'data-control': 'save' });

  const wanted = () => {
    const choice = draft.choice ?? choiceFor(cap.tokens_per_day);
    if (choice === 'unlimited') return 'unlimited';
    return choice === 'other' ? parseMillions(custom.value) : Number(choice);
  };
  const sync = () => {
    customRow.hidden = (draft.choice ?? choiceFor(cap.tokens_per_day)) !== 'other';
    const value = wanted();
    custom.setAttribute('aria-invalid', String(!customRow.hidden && custom.value !== '' && value === null));
    save.disabled = ctx.host.readOnly || value === null || String(value) === current;
  };
  for (const choice of CHOICES) {
    const label = el('label', 'dp-choice');
    const radio = el('input', null, null, { type: 'radio', name: 'dp-limit', value: choice.value, 'data-control': `choice-${choice.value}` });
    radio.checked = choice.value === picked;
    radio.addEventListener('change', () => { draft.choice = choice.value; sync(); });
    label.append(radio, el('span', null, choice.label));
    group.append(label);
  }
  custom.addEventListener('input', () => { draft.custom = custom.value; sync(); });
  save.addEventListener('click', () => {
    const value = wanted();
    act(
      {
        title: 'Changer la limite par jour',
        lines: [
          value === 'unlimited'
            ? 'Plus de limite : Grimoire pourra lancer des agents quel que soit le total du jour.'
            : `Nouvelle limite : ${tokensText(value)} par jour, pour les agents lancés par Grimoire sur ${ctx.scope.name}.`,
          EFFECT,
        ],
        confirmLabel: 'Enregistrer',
      },
      (answer) => ctx.api.depensesLimit(slug, value, answer.key),
      () => {
        draft.choice = undefined;
        draft.custom = undefined;
        return value === 'unlimited' ? 'Limite retirée.' : `Limite enregistrée : ${tokensText(value)} par jour.`;
      },
    );
  });
  sync();
  append(section, group, customRow, save, line(EFFECT, 'dp-note', { 'data-role': 'effect' }));
  return section;
}

function projectsCard(ctx, view) {
  const section = card('projects', 'Par projet');
  const list = el('ul', 'dp-rows');
  for (const project of view.projects) {
    const item = el('li', 'dp-row', null, { 'data-project': project.slug });
    const head = el('div', 'dp-row-head');
    const open = el('button', 'dp-link dp-row-name', project.name, { type: 'button', title: `Régler la limite de ${project.name}` });
    open.addEventListener('click', () => ctx.scope.set(project.slug, '#depenses'));
    head.append(open, el('span', 'dp-row-value', tokensText(project.tokens)));
    append(item, head, line(project.blocked && view.launches.allowed ? 'Lancements bloqués pour ce projet.' : ''));
    list.append(item);
  }
  if (!view.projects.length) section.append(line('Aucun projet enregistré.'));
  append(section, list, line('Choisis un projet pour changer sa limite.', 'dp-note', { 'data-role': 'pick-project' }));
  return section;
}

function launchesCard(ctx, view, anchor, act) {
  const section = card('launches', 'Lancements automatiques');
  const { launches } = view;
  const state = switchState(launches);
  const toggle = el('button', 'dp-switch', null, {
    type: 'button', role: 'switch', 'aria-checked': String(state.on), 'data-control': 'switch',
    'aria-label': 'Lancements automatiques',
  });
  toggle.append(el('span', 'dp-switch-track', null, { 'aria-hidden': 'true' }), el('span', null, state.label));
  toggle.disabled = state.disabled || !anchor || ctx.host.readOnly;
  toggle.addEventListener('click', () => {
    if (state.on) {
      act(
        {
          title: 'Bloquer les lancements automatiques',
          lines: [
            'Grimoire ne lancera plus rien tout seul, sur aucun projet de cette machine.',
            'Les sessions en cours finissent leur tâche. Tes conversations continuent.',
          ],
          confirmLabel: 'Bloquer',
        },
        (answer) => ctx.api.pilotageGesture('machine/pause', anchor, { mode: 'drain', confirm: true }, answer.key),
        () => 'Lancements bloqués.',
      );
    } else {
      act(
        {
          title: 'Autoriser les lancements automatiques',
          lines: [
            launches.author ? `La pause a été posée par ${launches.author}.` : 'Une pause est en place sur toute la machine.',
            'Elle sera levée. Un projet bloqué de son côté, ou retenu par sa limite, le reste.',
          ],
          confirmLabel: 'Autoriser',
        },
        (answer) => ctx.api.pilotageGesture('machine/resume', anchor, {}, answer.key),
        // Ce que dit la page relue : un projet peut rester bloqué ou retenu.
        () => (after) => `Pause de la machine levée.${after ? ` ${after.launches.sentence}` : ''}`,
      );
    }
  });

  const stopped = launches.blocked_by === 'machine' && launches.mode === 'hold';
  const stop = el('button', 'btn dp-stop', stopped ? 'Déjà arrêté' : 'Tout arrêter maintenant', { type: 'button', 'data-control': 'stop' });
  stop.disabled = stopped || !anchor || ctx.host.readOnly;
  stop.addEventListener('click', () => {
    const count = view.running;
    act(
      { title: 'Tout arrêter maintenant', lines: stopLines(count, launches), confirmLabel: 'Tout arrêter' },
      (answer) => ctx.api.pilotageGesture(
        'machine/pause', anchor,
        // « Tout arrêter » remplace toute pause en place : aucune n'arrête davantage.
        { mode: 'hold', confirm: true, replace: true },
        answer.key,
      ),
      () => 'Arrêt demandé : Grimoire ne lancera plus rien tout seul.',
    );
  });

  append(section, toggle, el('p', 'dp-note', launches.sentence, { 'data-role': 'launch-sentence' }));
  if (state.elsewhere) {
    const open = el('button', 'dp-link', 'Régler dans Projets', { type: 'button', 'data-control': 'fleet' });
    open.addEventListener('click', () => ctx.goto('flotte'));
    section.append(open);
  }
  append(
    section,
    line(blockedProjectsLine(launches.blocked_projects)),
    stop,
    line(runningLine(view.running, stopped), 'dp-note', { 'data-role': 'running' }),
    line(ctx.host.readOnly ? 'Cockpit en lecture seule : ces gestes se font depuis le projet.' : ''),
  );
  return section;
}

export async function mount(root, ctx) {
  const all = !!ctx.scope.all;
  const wrap = el('div', 'dp-wrap', null, { 'data-role': 'depenses' });
  const body = el('div', 'dp-body');
  // La région d'annonce vit hors de ce qui se redessine : un lecteur d'écran entend le résultat d'un geste.
  const status = el('p', 'dp-status', '', { role: 'status', 'aria-live': 'polite', 'data-role': 'status' });
  const draft = {};
  let shown = '';
  let generation = 0;

  const act = async (options, call, done) => {
    status.textContent = '';
    try {
      const answer = await runGesture(options, call);
      if (!answer || ctx.signal.aborted) return;
      const said = done();
      shown = '';
      const view = await refresh();
      const message = typeof said === 'function' ? said(view) : said;
      status.textContent = answer.journaled === false ? `${message} Le geste n’a pas pu être noté au journal.` : message;
    } catch (failure) {
      status.textContent = `Refusé : ${failure && failure.message ? failure.message : 'geste impossible'}`;
    }
  };

  // L'heure de la mesure suit chaque relecture, même quand rien d'autre ne change : une conversation qui consomme
  // ne réveille pas la page, « Actualiser » le fait.
  const measured = el('p', 'dp-measured');
  const measuredAt = el('span', 'dp-note', '', { 'data-role': 'measured' });
  const reload = el('button', 'dp-link', 'Actualiser', { type: 'button', 'data-control': 'reload' });
  reload.addEventListener('click', () => { shown = ''; refresh(); });
  measured.append(measuredAt, reload);

  const draw = (view) => {
    const active = wrap.contains(document.activeElement) ? document.activeElement : null;
    const focused = active?.dataset.control;
    const caret = active?.type === 'text' ? [active.selectionStart, active.selectionEnd] : null;
    const slug = view.projects.length ? view.projects[0].slug : '';
    const grid = el('div', 'dp-grid');
    append(
      grid,
      todayCard(view),
      sourcesCard(ctx, view),
      all ? projectsCard(ctx, view) : limitCard(ctx, view, slug, draft, act),
      launchesCard(ctx, view, slug, act),
    );
    body.replaceChildren(spaceHead('Dépenses', `Le compteur repart de zéro à ${resetTime(view.resets_at)}`), measured, grid);
    if (focused) {
      const target = body.querySelector(`[data-control="${CSS.escape(focused)}"]:not(:disabled)`);
      if (target) target.focus({ preventScroll: true });
      if (target && caret) target.setSelectionRange(...caret);
    }
  };

  async function refresh() {
    const mine = ++generation;
    let view;
    try {
      view = await ctx.api.depenses(all);
    } catch {
      if (ctx.signal.aborted || mine !== generation) return;
      shown = '';
      body.replaceChildren(ctx.empty('Dépenses injoignables', 'Le serveur ne répond pas. La page se relira dès qu’il revient.'));
      return;
    }
    if (ctx.signal.aborted || mine !== generation) return;
    measuredAt.textContent = `Mesuré à ${resetTime(view.as_of)}`;
    const key = JSON.stringify({ ...view, as_of: '' });
    if (key !== shown) {
      shown = key;
      draw(view);
    }
    return view;
  }

  body.append(el('p', 'dp-note', 'Lecture de la consommation du jour…', { 'data-role': 'loading' }));
  wrap.append(status, body);
  root.replaceChildren(wrap);
  ctx.live.on(() => { if (!ctx.signal.aborted) refresh(); }, { scope: () => (all ? 'portfolio' : 'project') });
  await refresh();
}
