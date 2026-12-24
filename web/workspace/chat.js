// Le chat de l'orchestrateur (ACP2) : l'onglet « Orchestrateur » du dock.
//
// Le cockpit n'est pas un harness. Le serveur tient le processus ACP de l'agent de l'hôte
// (Claude Code d'abord) et nous pousse son flux en Server-Sent Events
// (`/api/workspace/chat/stream`, même mécanique que le pouls) ; ce que la personne tape part
// en POST sous les gardes d'écriture du cockpit (loopback, jeton de session, Origin).
//
// Gouvernance (ADR-007) : un message tapé ici est un tour humain. Rien dans ce fichier
// n'écrit dans le projet — c'est l'agent qui agit, avec ses permissions, et chacune de ses
// demandes s'affiche dans le fil avec l'action exacte et ses boutons : une fois, toujours
// (en nommant ce qui le serait), refuser. Sans réponse, rien n'est accordé.
//
// Accessibilité : le fil est un `role="log"` (`aria-live="polite"`), la saisie est au
// clavier — Entrée envoie, Maj+Entrée saute une ligne. Une demande de permission prend le
// focus sur sa carte, jamais sur un bouton ni pendant que la personne écrit : Entrée
// n'accorde rien par accident.

import { api, currentChatTarget, host, projectName, setChatTarget } from './api.js';
import { renderMarkdown } from './markdown.js';
import { getAtelierContext } from './atelier-context.js';
import { publish } from './mascotte_bus.js';
import { createMascotteLink } from './mascotte_lazy.js';
import { createVoiceInput } from './voice.js';
import { createVoiceOutbox, liveTarget, withoutSpokenTag } from './voice_outbox.js';

function mk(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (key === 'text') node.textContent = value;
    else if (key === 'class') node.className = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) if (child != null) node.append(child);
  return node;
}

/** Du markdown de l'agent vers le DOM : le texte est échappé d'abord, les liens à schéma non sûr perdent leur cible (liste blanche dans markdown.js). */
function markdownInto(node, source) {
  node.innerHTML = renderMarkdown(source);
  for (const link of node.querySelectorAll('a')) link.setAttribute('target', '_blank');
}

const STATUS_LABEL = {
  pending: 'en attente',
  in_progress: 'en cours',
  completed: 'terminé',
  failed: 'échec',
};

const AGENT_STATE = {
  starting: 'Démarrage de l’agent…',
  resuming: 'Reprise de la conversation…',
  asleep: 'Orchestrateur au repos : le prochain message le réveille.',
};

const STOP_LABEL = {
  end_turn: null,
  cancelled: 'Tour arrêté.',
  max_tokens: 'Tour interrompu : limite de longueur atteinte.',
  max_turn_requests: 'Tour interrompu : limite d’appels atteinte.',
  refusal: 'L’agent a refusé de poursuivre.',
  error: 'Tour interrompu par une erreur.',
};

/** Décision envoyée au serveur, par nature d'option ACP ; le libellé du bouton est celui de l'option : il dit ce qu'elle accorde. */
const DECISION_OF = { allow_once: 'allow_once', allow_always: 'allow_always', reject_once: 'reject', reject_always: 'reject' };

/**
 * Monte le chat. `readOnly()` dit si l'hôte n'est qu'un témoin du projet (cockpit en
 * lecture seule) : le fil reste lisible, la saisie est fermée et aucune conversation ne démarre.
 */
export function createChat({ readOnly = () => false } = {}) {
  const log = mk('div', {
    class: 'chat-log',
    role: 'log',
    'aria-live': 'polite',
    'aria-relevant': 'additions text',
    'aria-label': 'Conversation avec l’orchestrateur',
    tabindex: '0',
  });
  const status = mk('div', { class: 'chat-status', 'aria-live': 'off' });
  const input = mk('textarea', {
    class: 'chat-input',
    id: 'chat-input',
    rows: '2',
    enterkeyhint: 'send',
    placeholder: 'Parler à l’orchestrateur — Entrée envoie, Maj+Entrée saute une ligne',
    autocomplete: 'off',
    spellcheck: 'true',
  });
  const send = mk('button', { type: 'submit', class: 'btn pri chat-send', text: 'Envoyer' });
  const stop = mk('button', { type: 'button', class: 'btn chat-stop', text: 'Stop', 'aria-label': 'Arrêter le tour en cours' });
  stop.hidden = true;
  const form = mk('form', { class: 'chat-form', 'aria-label': 'Message à l’orchestrateur' },
    mk('label', { for: 'chat-input', class: 'sr-only', text: 'Message à l’orchestrateur' }),
    input, mk('div', { class: 'chat-actions' }, send, stop));
  // La mascotte vocale (en test, éteinte par défaut) : elle observe la dictée, les tours et la lecture, sans rien ouvrir.
  const mascotte = createMascotteLink({ api, place: (node) => element.insertBefore(node, form) });
  // Le mode conversation (vocal actif seulement, chargé à la demande) : il pilote la dictée et la lecture existantes.
  let conversation = null;
  const voice = createVoiceInput({
    api, input, slot: form.querySelector('.chat-actions'), readOnly,
    note: (text, kind) => note(text, kind), setStatus: (text) => setStatus(text),
    onMic: {
      open: (session) => { mascotte.micOpened(session); if (conversation) conversation.micOpened(session); },
      close: () => { mascotte.micClosed(); if (conversation) conversation.micClosed(); },
    },
    onText: (text) => { if (conversation) conversation.text(text); },
  });
  const voiceOut = createVoiceOutbox({
    onPlay: (audio) => mascotte.playing(audio),
    onStop: () => { mascotte.stopped(); if (conversation) conversation.event({ type: 'play-ended' }); },
    note: (text, kind) => note(text, kind), setStatus: (text) => setStatus(text), api,
    onReply: (message) => replyToVoiceQuestion(message),
    onOption: (message, option) => answerVoiceQuestion(message, option),
  });
  const hostSelect = mk('select', { class: 'chat-host', id: 'chat-host', 'aria-label': 'Hôte de l’orchestrateur' });
  const hostBar = mk('div', { class: 'chat-hostbar' },
    mk('label', { for: 'chat-host', class: 'chat-host-label', text: 'Hôte' }), hostSelect);
  // Vue « Tous les projets » : le chat n'a pas de projet par défaut. Le sélecteur est OBLIGATOIRE : tant qu'aucun projet
  // n'est choisi, rien n'est connecté ni envoyé ; le choix est la seule cible des routes de chat (`setChatTarget`).
  const targetSelect = mk('select', { class: 'chat-target', id: 'chat-target', 'aria-label': 'Projet à qui vous parlez' });
  const targetBar = mk('div', { class: 'chat-targetbar', 'data-role': 'chat-target-bar' },
    mk('label', { for: 'chat-target', class: 'chat-host-label', text: 'Parler au projet' }), targetSelect);
  targetBar.hidden = true;
  // Aucun agent utilisable : le chat se replie sur le Kanban et le dit ici (jamais en silence).
  const banner = mk('div', { class: 'chat-banner', role: 'status', 'data-role': 'chat-no-agent' });
  banner.hidden = true;
  const element = mk('section', { class: 'chat', 'aria-label': 'Orchestrateur' }, targetBar, hostBar, banner, status, log, voiceOut.interview, voiceOut.element, form);

  let stream = null;
  let lastSeq = 0;
  let thread = null; // identité du fil côté serveur : une relance du cockpit renumérote les événements
  let replayUntil = 0; // dernier numéro de l'historique annoncé par `hello` : ce qui le précède est rejoué, pas vécu
  let busy = false;
  let opened = false;
  /** Ce que le fil est en train d'accumuler : un message d'agent / de la personne / une réflexion. */
  let current = null;
  const tools = new Map();
  const permissions = new Map();
  const questions = new Map();
  const gestures = new Set();
  let summaryShown = false;
  /** La question du pilote à laquelle la prochaine saisie répond (ACP4), ou null. */
  let target = null;

  const nearBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  const append = (node) => {
    const follow = nearBottom();
    log.append(node);
    if (follow) log.scrollTop = log.scrollHeight;
  };
  const scrollDown = () => { log.scrollTop = log.scrollHeight; };

  // Ce que la mascotte permanente du cockpit sait de l'orchestrateur (aucune requête : des faits du fil déjà reçus).
  let waitingCount = 0;
  let failed = false;
  let noAgent = false; // aucun agent d'hôte utilisable : le chat est en repli Kanban (« sans agent », pas une erreur)
  function announce() { publish('orchestrator', { busy, waiting: waitingCount, error: failed, noAgent }); }

  function setBusy(value) {
    busy = value;
    if (value) failed = false;
    announce();
    mascotte.setBusy(value);
    stop.hidden = !value;
    send.disabled = value || readOnly();
    element.setAttribute('aria-busy', String(value));
  }

  function setStatus(text) {
    status.textContent = text;
  }

  function note(text, kind = 'info') {
    current = null;
    append(mk('div', { class: `chat-note is-${kind}`, role: kind === 'error' ? 'alert' : 'note', text }));
  }

  // ── Messages : le texte arrive par morceaux, le markdown se rend sur le tout ─
  let spokenToken = null; // jeton de la balise parlée du tour en cours (donné par le serveur)

  function addText(role, text) {
    const follow = nearBottom();
    if (!current || current.role !== role) {
      const body = mk('div', { class: 'chat-body' });
      const label = { agent: 'Orchestrateur', user: 'Vous', thought: 'Réflexion' }[role];
      let box;
      if (role === 'thought') {
        box = mk('details', { class: 'chat-msg is-thought' }, mk('summary', { text: label }), body);
      } else {
        box = mk('article', { class: `chat-msg is-${role}` }, mk('div', { class: 'chat-who', text: label }), body);
      }
      log.append(box);
      current = { role, body, text: '' };
    }
    current.text += text;
    if (role === 'agent') current.text = current.text.replace(/\[\[pilote:(on|off)\]\]/g, '');
    if (role === 'user') current.body.textContent = current.text;
    else markdownInto(current.body, role === 'agent' ? withoutSpokenTag(current.text, spokenToken) : current.text);
    if (follow) scrollDown();
  }

  // ── Appels d'outils, diffs, plans ───────────────────────────────────────
  function renderContent(items) {
    const out = [];
    for (const item of items || []) {
      if (item.type === 'diff') {
        const pre = mk('pre', { class: 'chat-diff', 'aria-label': `Diff de ${item.path}` });
        pre.append(mk('div', { class: 'chat-diff-path', text: item.path }));
        for (const line of String(item.oldText ?? '').split('\n')) if (line || item.oldText) pre.append(mk('div', { class: 'is-del', text: `- ${line}` }));
        for (const line of String(item.newText ?? '').split('\n')) pre.append(mk('div', { class: 'is-add', text: `+ ${line}` }));
        out.push(pre);
      } else if (item.type === 'content' && item.content && item.content.type === 'text') {
        out.push(mk('pre', { class: 'chat-tool-text', text: item.content.text }));
      } else if (item.type === 'terminal') {
        out.push(mk('div', { class: 'chat-tool-text', text: `terminal ${item.terminalId || ''}` }));
      }
    }
    return out;
  }

  /** Ce que l'action fera, en entier : le texte modifié, la commande exacte, et tout autre paramètre. Rien n'est résumé. */
  function callDetails(call) {
    const given = { ...call.rawInput };
    const shown = renderContent(call.content);
    if (shown.length) for (const key of ['file_path', 'old_string', 'new_string', 'content']) delete given[key];
    if (given.command) shown.push(mk('pre', { class: 'chat-tool-text', 'data-role': 'command', text: given.command }));
    delete given.command;
    if (given.description === call.title) delete given.description;
    if (Object.keys(given).length) shown.push(mk('pre', { class: 'chat-tool-text', text: JSON.stringify(given, null, 2) }));
    return shown;
  }

  function toolCall(update) {
    current = null;
    let entry = tools.get(update.toolCallId);
    if (!entry) {
      const summary = mk('summary');
      const body = mk('div', { class: 'chat-tool-body' });
      const box = mk('details', { class: 'chat-tool' }, summary, body);
      entry = { box, summary, body };
      tools.set(update.toolCallId, entry);
      append(box);
    }
    if (update.title) entry.title = update.title;
    if (update.status) entry.status = update.status;
    if (update.kind) entry.kind = update.kind;
    entry.summary.replaceChildren(
      mk('span', { class: 'chat-tool-kind', text: entry.kind || 'outil' }),
      mk('span', { class: 'chat-tool-title', text: entry.title || update.toolCallId }),
      mk('span', { class: `chat-tool-status is-${entry.status || 'pending'}`, text: STATUS_LABEL[entry.status] || entry.status || '' }),
    );
    const details = callDetails({ ...update, title: entry.title });
    if (details.length) entry.body.replaceChildren(...details);
  }

  let planBox = null;
  function plan(entries) {
    current = null;
    const list = mk('ol', { class: 'chat-plan-list' });
    for (const entry of entries || []) {
      list.append(mk('li', { class: `is-${entry.status || 'pending'}` },
        mk('span', { class: 'chat-plan-mark', 'aria-hidden': 'true', text: entry.status === 'completed' ? '✓' : entry.status === 'in_progress' ? '…' : '○' }),
        mk('span', { text: entry.content }),
        mk('span', { class: 'sr-only', text: ` (${STATUS_LABEL[entry.status] || entry.status || 'en attente'})` })));
    }
    if (!planBox) {
      planBox = mk('section', { class: 'chat-plan', 'aria-label': 'Plan de l’agent' }, mk('div', { class: 'chat-who', text: 'Plan' }), list);
      append(planBox);
    } else {
      planBox.replaceChild(list, planBox.querySelector('.chat-plan-list'));
    }
  }

  /** Ce qui attend la personne (questions et permissions non tranchées) : la mascotte y reste « en attente ». */
  function refreshWaiting() {
    let count = 0;
    for (const entry of [...permissions.values(), ...questions.values()]) if (!entry.box.classList.contains('is-done')) count += 1;
    mascotte.setWaiting(count);
    waitingCount = count;
    announce();
  }

  // ── Permissions ─────────────────────────────────────────────────────────
  function permission(event) {
    current = null;
    const call = event.tool_call || {};
    const result = mk('div', { class: 'chat-perm-result', role: 'status' });
    // Une seule option par décision : le serveur retient la première de sa nature, un second bouton mentirait.
    const options = event.options.filter((option, rank, all) => DECISION_OF[option.kind]
      && rank === all.findIndex((other) => DECISION_OF[other.kind] === DECISION_OF[option.kind]));
    if (!options.some((option) => DECISION_OF[option.kind] === 'reject')) options.push({ kind: 'reject_once', name: 'Refuser' });
    const buttons = options.map((option) => {
      const decision = DECISION_OF[option.kind];
      const button = mk('button', { type: 'button', class: `btn chat-perm-btn${decision === 'reject' ? '' : ' pri'}`, 'data-decision': decision, text: option.name });
      button.addEventListener('click', async () => {
        for (const b of buttons) b.disabled = true;
        try {
          await api.chatPermission(event.request_id, decision);
        } catch (error) {
          for (const b of buttons) b.disabled = false;
          result.textContent = `Réponse non transmise : ${error.message}`;
        }
      });
      return button;
    });
    const box = mk('section', { class: 'chat-perm', role: 'group', 'aria-label': 'Demande de permission', 'data-request': event.request_id, tabindex: '-1' },
      mk('div', { class: 'chat-who', text: 'Permission demandée' }),
      mk('div', { class: 'chat-perm-title', text: call.title || call.toolCallId || 'Action de l’agent' }),
      ...callDetails(call),
      mk('div', { class: 'chat-perm-actions' }, ...buttons), result);
    permissions.set(String(event.request_id), { box, buttons, result });
    append(box);
    if (document.activeElement !== input) box.focus({ preventScroll: true });
    refreshWaiting();
  }

  function permissionResolved(event) {
    const entry = permissions.get(String(event.request_id));
    if (!entry) return;
    for (const b of entry.buttons) b.disabled = true;
    const chosen = event.option_id ? event.option_id : null;
    entry.result.textContent = event.outcome === 'cancelled' ? 'Annulée : rien n’a été accordé.' : `Réponse envoyée à l’agent (${chosen}).`;
    entry.box.classList.add('is-done');
    refreshWaiting();
  }

  // ── Le pilote automatique (ACP4) ─────────────────────────────────────────
  function pilotSummary(event) {
    if (summaryShown) return;
    summaryShown = true;
    current = null;
    const list = mk('ul', { class: 'chat-pilot-list' });
    for (const d of event.decisions || []) {
      list.append(mk('li', {}, mk('strong', { text: `${d.task_id} — ` }), mk('span', { text: `${d.question} → ${d.option}` })));
    }
    const since = event.since ? ` depuis votre dernière visite` : '';
    append(mk('section', { class: 'chat-pilot', role: 'note', 'aria-label': 'Décisions du pilote' },
      mk('div', { class: 'chat-who', text: 'Pilote automatique' }),
      mk('p', { text: `${event.count} décision${event.count > 1 ? 's' : ''} prise${event.count > 1 ? 's' : ''}${since}.` }),
      list,
      mk('a', { class: 'chat-pilot-link', href: event.journal || '#journal', text: 'Décidé par le pilote — voir le journal' })));
  }

  function setTarget(entry) {
    target = entry;
    for (const other of questions.values()) other.box.classList.toggle('is-target', other === entry);
    input.placeholder = entry
      ? `Votre réponse à ${entry.task_id} — Entrée tranche la question`
      : 'Parler à l’orchestrateur — Entrée envoie, Maj+Entrée saute une ligne';
    if (entry) input.focus({ preventScroll: true });
  }

  function question(event) {
    const key = `${event.task_id}/${event.question_id}`;
    if (questions.has(key)) return;
    current = null;
    const reply = mk('button', { type: 'button', class: 'btn pri chat-question-reply', text: 'Répondre ici' });
    const state = mk('div', { class: 'chat-question-state', role: 'status' });
    const parts = [
      mk('div', { class: 'chat-who', text: 'Question pour vous' }),
      mk('div', { class: 'chat-question-text', text: event.text }),
      mk('div', { class: 'chat-question-kept', text: event.kept }),
    ];
    if (event.options && event.options.length) parts.push(mk('div', { class: 'chat-question-options', text: `Options : ${event.options.join(' · ')}` }));
    if (event.recommended) parts.push(mk('div', { class: 'chat-question-reco', text: `Recommandée : ${event.recommended}` }));
    const box = mk('section', { class: 'chat-question', role: 'group', 'aria-label': `Question sur ${event.task_id}`, 'data-question': key },
      ...parts, mk('div', { class: 'chat-question-actions' }, reply), state);
    const entry = { box, reply, state, task_id: event.task_id, question_id: event.question_id };
    questions.set(key, entry);
    reply.addEventListener('click', () => setTarget(target === entry ? null : entry));
    append(box);
    refreshWaiting();
  }

  /** « Répondre » sur une question vocale : la saisie vise cette question (dictée ou texte, relue avant l'envoi). */
  function replyToVoiceQuestion(message) {
    if (!message.ref) { input.focus({ preventScroll: true }); return true; } // question d'entretien : la saisie suffit
    const entry = liveTarget(message, questions);
    if (!entry) { // la carte n'existe plus dans le fil : aucune cible gardée, rien de prérempli
      setTarget(null);
      note('Cette question n’est plus posée dans le fil.', 'error');
      return false;
    }
    setTarget(entry);
    return true;
  }

  /** Un clic sur une option d'une question vocale ne répond pas : il cible la question et préremplit la saisie. L'envoi reste un geste explicite. */
  function answerVoiceQuestion(message, option) {
    if (!replyToVoiceQuestion(message)) return;
    input.value = option;
    input.focus({ preventScroll: true });
  }

  function questionResolved(event) {
    const entry = questions.get(`${event.task_id}/${event.question_id}`);
    if (!entry) return;
    entry.box.classList.add('is-done');
    entry.reply.disabled = true;
    entry.state.textContent = 'Tranchée.';
    if (target === entry) setTarget(null);
    refreshWaiting();
  }

  function gesture(event) {
    const key = event.on ? 'on' : 'off';
    if (gestures.has(key) && !event.seq) return;
    gestures.add(key);
    current = null;
    const label = event.on ? 'Activer le pilote' : 'Couper le pilote';
    const keyField = mk('input', { type: 'password', class: 'chat-gesture-key', autocomplete: 'off', 'aria-label': 'Clé de contrôle', placeholder: 'Clé de contrôle' });
    const button = mk('button', { type: 'button', class: 'btn pri chat-gesture-btn', 'data-pilot': key, text: label });
    const result = mk('div', { class: 'chat-gesture-result', role: 'status' });
    // Lot 3 : le geste vise le projet de la portée (le corps le nomme aussi).
    // Le nom du projet s'affiche AVANT le champ de la clé de contrôle.
    const targetLine = mk('div', { class: 'chat-gesture-target' });
    const aimed = host.scopeAll ? currentChatTarget() : host.project;
    if (aimed) {
      projectName(aimed).then((name) => { targetLine.textContent = `Cible : ${name}.`; });
    }
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        await api.autopilotSet(event.on, keyField.value, host.scopeAll ? aimed : undefined);
        keyField.value = '';
        result.textContent = event.on ? 'Pilote activé.' : 'Pilote coupé.';
      } catch (error) {
        button.disabled = false;
        result.textContent = `Geste refusé : ${error.message}`;
      }
    });
    append(mk('section', { class: 'chat-gesture', role: 'group', 'aria-label': 'Geste proposé par l’orchestrateur' },
      mk('div', { class: 'chat-who', text: 'L’orchestrateur propose' }),
      mk('div', { text: `${label} ? Le geste reste le vôtre : saisissez la clé de contrôle et cliquez.` }),
      targetLine, mk('div', { class: 'chat-gesture-actions' }, keyField, button), result));
  }

  // ── L'hôte (ACP3) : réglage du projet, hôte détecté par défaut ───────────
  // Vue « Tous les projets » sans projet cible choisi : les hôtes sont ceux d'un projet, il n'y en a pas encore, donc
  // rien n'est lu (la lecture retomberait sur un projet implicite) et la saisie reste fermée par `lockForTarget`.
  const needsTarget = () => host.scopeAll && !currentChatTarget();

  async function loadHosts() {
    if (needsTarget()) return;
    // La première lecture attend les sondes des hôtes installés (au plus quelques secondes, ensuite gardées) : le
    // sélecteur est là tout de suite, « vérification… », et la saisie n'est fermée par RIEN tant que la réponse n'est pas
    // là — seul un « aucun hôte utilisable » confirmé la ferme.
    hostBar.hidden = false;
    hostSelect.replaceChildren(mk('option', { value: '', text: 'Vérification des hôtes…' }));
    let state;
    try { state = await api.chatHosts(); } catch { hostBar.hidden = true; return; }
    if (needsTarget()) return; // la cible a été retirée pendant la lecture : cette réponse n'est plus la bonne
    hostBar.hidden = false;
    hostSelect.replaceChildren();
    for (const host of state.hosts) {
      const flags = [host.preview ? 'preview' : '', host.detected ? 'détecté' : ''].filter(Boolean);
      const label = host.display_name + (flags.length ? ` (${flags.join(', ')})` : '')
        + (host.available ? '' : ` — ${host.reason}`);
      const option = mk('option', { value: host.alias, text: label });
      option.disabled = !host.available;
      option.selected = host.selected;
      if (host.note) option.title = host.note;
      hostSelect.append(option);
    }
    // Aucun agent utilisable : le chat se replie tout seul sur le Kanban (la saisie reste ouverte), mais le dit — un
    // bandeau en tête du fil, le sélecteur sur « Kanban », la mascotte « sans agent ».
    noAgent = Boolean(state.fallback);
    banner.hidden = !noAgent;
    banner.replaceChildren();
    if (noAgent) {
      banner.append(
        mk('strong', { text: 'Aucun agent n’est disponible : le chat est en mode Kanban. ' }),
        mk('span', { text: 'Ce mode dépose votre message en consigne sur une tâche vivante ; les sessions y répondent par leurs notes, en différé. ' }),
        mk('span', { text: state.reason || '' }),
      );
      // Les autres hôtes de la machine qui répondent : PROPOSÉS sur une ligne à part, jamais pris d'office.
      for (const offer of state.offers || []) {
        const choose = mk('button', {
          type: 'button', class: 'btn chat-offer-btn', 'data-offer': offer.alias, text: 'Le choisir pour ce projet',
        });
        choose.addEventListener('click', async () => {
          choose.disabled = true;
          try {
            await api.chatHost(offer.alias);
            note(`Hôte changé : ${offer.display_name} pour ce projet.`);
          } catch (error) {
            note(`Hôte non changé : ${error.message}`, 'error');
          }
          loadHosts();
        });
        banner.append(mk('div', { class: 'chat-offer', 'data-role': 'chat-offer' },
          mk('span', { text: `${offer.display_name} est installé et répond : ` }), choose));
      }
    }
    announce();
    if (state.mode === 'kanban') {
      setStatus(`Mode différé : ${state.reason || 'le chat écrit dans le kanban'}. Les réponses arrivent par les notes des sessions.`);
    }
  }

  hostSelect.addEventListener('change', async () => {
    hostSelect.disabled = true;
    try {
      await api.chatHost(hostSelect.value);
      note('Hôte changé : la prochaine conversation démarre sur ce nouvel hôte.');
    } catch (error) {
      note(`Hôte non changé : ${error.message}`, 'error');
    } finally {
      hostSelect.disabled = false;
      loadHosts();
    }
  });

  // ── Le flux ─────────────────────────────────────────────────────────────
  /** Vide le fil affiché : autre projet, serveur relancé, nouvelle conversation. */
  function clearThread() {
    log.replaceChildren();
    lastSeq = 0;
    replayUntil = 0;
    current = null;
    tools.clear();
    permissions.clear();
    questions.clear();
    gestures.clear();
    target = null;
  }

  /** L'ouverture du pilote arrive hors journal (seq 0) : elle ne touche pas au compteur de rejeu. */
  function handle0(event) {
    if (event.type === 'pilot_summary') pilotSummary(event);
    else question(event);
  }

  function handle(event) {
    if (event.type === 'reply' || event.type === 'kanban_sent') {
      if (event.seq && event.seq <= lastSeq) return;
      if (event.seq) lastSeq = event.seq;
      if (event.type === 'kanban_sent') {
        note(`Consigne déposée sur ${event.task_id} : la session la lira à son prochain tour, sa réponse apparaîtra ici.`);
      } else {
        current = null;
        addText('agent', `**${event.actor || 'session'}** (${event.task_id}) — ${event.text}`);
        current = null;
      }
      return;
    }
    if (event.seq === 0 && ['pilot_summary', 'question'].includes(event.type)) { handle0(event); return; }
    if (event.seq && event.seq <= lastSeq) return; // un rejeu après reconnexion
    if (event.seq) lastSeq = event.seq;
    switch (event.type) {
      case 'hello':
        if (thread && event.state && event.state.thread !== thread) clearThread();
        thread = (event.state && event.state.thread) || thread;
        replayUntil = Number((event.state && event.state.seq) || 0);
        setBusy(Boolean(event.state && event.state.busy));
        setStatus(event.state && event.state.running ? 'Orchestrateur connecté.' : 'Orchestrateur au repos : le premier message le lance.');
        break;
      case 'status':
        setStatus(AGENT_STATE[event.state] || AGENT_STATE.starting);
        break;
      case 'ready':
        setStatus(event.resumed ? 'Conversation reprise.' : 'Nouvelle conversation.');
        break;
      case 'user':
        current = null;
        addText('user', event.text);
        if (event.chantier && event.chantier.titre) { // message envoyé depuis l'Atelier : le chantier visé
          const boxes = log.querySelectorAll('.chat-msg.is-user');
          boxes[boxes.length - 1]?.append(mk('div', { class: 'chat-chantier', 'data-chantier': event.chantier.slug, text: `Chantier : ${event.chantier.titre}` }));
        }
        current = null;
        break;
      case 'turn_started':
        spokenToken = event.spoken_token || null; // jeton du message parlé de ce tour
        // Un tour rejoué est déjà fini ou déjà compté par `hello` : l'allumer ferait clignoter Stop et ignorerait la saisie.
        if (!(event.seq && event.seq <= replayUntil)) setBusy(true);
        break;
      case 'update': {
        const update = event.update || {};
        const kind = update.sessionUpdate;
        const text = update.content && update.content.type === 'text' ? update.content.text : null;
        const lived = !(event.seq && event.seq <= replayUntil); // un rejeu n'est pas vécu : la mascotte l'ignore
        if (kind === 'agent_message_chunk' && text != null) { addText('agent', text); if (lived) mascotte.wrote(); }
        else if (kind === 'agent_thought_chunk' && text != null) addText('thought', text);
        else if (kind === 'user_message_chunk' && text != null) addText('user', text);
        else if (kind === 'tool_call' || kind === 'tool_call_update') { toolCall(update); if (lived) mascotte.toolCall(update); }
        else if (kind === 'plan') plan(update.entries);
        break;
      }
      case 'pilot_summary':
        pilotSummary(event);
        break;
      case 'question':
        question(event);
        break;
      case 'question_resolved':
        questionResolved(event);
        break;
      case 'voice_message':
        voiceOut.receive(event.message);
        if (conversation && !(event.seq && event.seq <= replayUntil)) conversation.event({ type: 'voice', id: event.message.id });
        break;
      case 'pilot_gesture':
        gesture(event);
        break;
      case 'permission':
        permission(event);
        if (conversation) conversation.event({ type: 'permission' }); // seul un clic tranche : le micro se ferme
        break;
      case 'permission_resolved':
        permissionResolved(event);
        break;
      case 'turn_ended': {
        current = null;
        planBox = null;
        if (!(event.seq && event.seq <= replayUntil)) setBusy(false);
        if (event.stop_reason === 'error' && !(event.seq && event.seq <= replayUntil)) { failed = true; announce(); }
        mascotte.turnEnded(event.stop_reason, Boolean(event.seq && event.seq <= replayUntil));
        if (conversation && !(event.seq && event.seq <= replayUntil)) {
          conversation.event(event.stop_reason === 'end_turn' ? { type: 'turn-ended' } : { type: 'stop', reason: 'stop' });
        }
        voiceOut.refreshInterview();
        const label = STOP_LABEL[event.stop_reason];
        if (label) note(label, event.stop_reason === 'error' ? 'error' : 'info');
        element.dispatchEvent(new CustomEvent('chat:turn-ended', { bubbles: true, detail: { stopReason: event.stop_reason } }));
        break;
      }
      case 'notice':
        note(event.text);
        break;
      case 'error':
        note(event.message || 'Erreur de l’agent.', 'error');
        failed = true;
        announce();
        break;
      default:
        break;
    }
  }

  function connect() {
    if (stream) return; // déjà branché (la veille de la mascotte permanente, puis l'ouverture de l'onglet)
    if (typeof EventSource !== 'function') {
      setStatus('Ce navigateur ne sait pas lire le flux : le chat est indisponible.');
      return;
    }
    stream = new EventSource(api.chatStreamUrl(true));
    stream.addEventListener('chat', (message) => {
      let event;
      try { event = JSON.parse(message.data); } catch { return; }
      handle(event);
    });
    stream.onerror = () => {
      if (stream && stream.readyState === EventSource.CONNECTING) setStatus('Flux interrompu, reconnexion…');
    };
  }

  // ── Saisie ──────────────────────────────────────────────────────────────
  async function submit() {
    const text = input.value.trim();
    if (!text || busy || readOnly()) return;
    if (host.scopeAll && !currentChatTarget()) { note('Choisissez d’abord le projet à qui vous parlez.', 'error'); return; }
    const answering = target;
    const dictation = voice.dictationPending(text); // consommée après un envoi réussi seulement
    const tokens = voice.dictationTokens(text); // jetons de transcription : le serveur reconnaît la dictée sans se fier au seul marqueur
    input.value = '';
    if (answering) {
      try {
        await api.chatSend(text, { task_id: answering.task_id, question_id: answering.question_id }, { dictation, tokens });
        voice.commitDictation();
        answering.state.textContent = 'Réponse transmise : tranchée par vous.';
        setTarget(null);
        if (conversation) { conversation.event({ type: 'sent' }); conversation.event({ type: 'turn-ended' }); } // répondre à une question n'ouvre pas de tour
      } catch (error) {
        input.value = text;
        note(`Réponse non transmise : ${error.message}`, 'error');
      }
      return;
    }
    setBusy(true);
    try {
      await api.chatSend(text, null, { dictation, tokens, chantier: getAtelierContext() });
      voice.commitDictation();
      if (conversation) conversation.event({ type: 'sent' });
    } catch (error) {
      setBusy(false);
      input.value = text;
      note(`Message non transmis : ${error.message}`, 'error');
    }
  }

  /** Le mode conversation, seulement si le vocal est actif ; sinon le module n'est même pas demandé. */
  async function setupConversation() {
    if (conversation || !opened || !voice.known()) return; // vocal inconnu (vue globale, lecture seule) : rien à montrer
    const { createConversation } = await import('./conversation.js');
    if (conversation || !opened) return;
    conversation = createConversation({
      recorder: voice,
      // La réponse lue : le message parlé de l'orchestrateur, par la synthèse de la boîte vocale. Une question se cible
      // comme avec « Répondre » : la dictée la vise, mais l'envoi reste un geste de la personne.
      read: async (id) => {
        const started = await voiceOut.play(id);
        const message = voiceOut.message(id);
        if (started && message && message.kind === 'question' && !message.answered) replyToVoiceQuestion(message);
        return started;
      },
      stopReading: () => voiceOut.abort(),
      unavailableReason: () => voice.unavailableReason(),
    });
    element.insertBefore(conversation.element, form);
    conversation.sync();
  }

  form.addEventListener('submit', (event) => { event.preventDefault(); submit(); });
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      submit();
    }
  });
  stop.addEventListener('click', async () => {
    stop.disabled = true;
    try { await api.chatCancel(); } catch (error) { note(`Arrêt non transmis : ${error.message}`, 'error'); } finally { stop.disabled = false; }
  });

  // ── La cible en vue globale ─────────────────────────────────────────────
  function lockForTarget(chosen) {
    input.disabled = !chosen;
    if (!chosen) { hostBar.hidden = true; banner.hidden = true; noAgent = false; announce(); } // l'état du projet précédent
    send.disabled = !chosen || busy || readOnly();
    if (!chosen) setStatus('Choisissez le projet à qui vous parlez : le chat n’a pas de projet par défaut dans cette vue.');
  }

  /** Change de projet cible : le fil et le flux du précédent sont fermés, ceux du nouveau s'ouvrent. */
  function pickTarget(slug) {
    if (stream) stream.close();
    stream = null;
    setChatTarget(slug);
    clearThread();
    thread = null;
    setBusy(false);
    lockForTarget(slug);
    if (!slug) return;
    projectName(slug).then((name) => setStatus(`Connexion à l’orchestrateur de « ${name} »…`));
    loadHosts();
    connect();
  }

  async function loadTargets() {
    targetBar.hidden = false;
    let projects = [];
    try { projects = (await api.projects()).projects || []; } catch { /* registre illisible : aucune cible, rien n'est deviné */ }
    const chosen = currentChatTarget();
    targetSelect.replaceChildren(mk('option', { value: '', text: 'Choisir un projet…' }));
    for (const entry of projects) {
      const option = mk('option', { value: entry.slug, text: entry.name || entry.slug });
      option.selected = entry.slug === chosen;
      targetSelect.append(option);
    }
    if (chosen && !projects.some((p) => p.slug === chosen)) setChatTarget(null);
  }

  targetSelect.addEventListener('change', () => pickTarget(targetSelect.value));

  return {
    element,
    /** À l'affichage de l'onglet : ouvre le flux la première fois, remet le focus dans la saisie. */
    /**
     * La veille de la mascotte permanente : branche le flux du fil (une seule fois, sans rien afficher ni prendre le focus)
     * pour que la mascotte sache si l'orchestrateur réfléchit ou attend la personne, même chat jamais ouvert.
     * Pas en lecture seule ni en vue « Tous les projets » (le projet visé s'y choisit dans le chat).
     */
    watch() {
      if (opened || stream || readOnly() || host.scopeAll) return;
      connect();
    },
    open() {
      if (!opened && host.scopeAll && !readOnly()) {
        opened = true;
        loadTargets().then(() => pickTarget(currentChatTarget()));
        scrollDown();
        return;
      }
      if (!opened) {
        opened = true;
        if (readOnly()) {
          input.disabled = true;
          send.disabled = true;
          setStatus('Lecture seule : ce projet n’est que consulté. Ouvrez le cockpit depuis lui pour parler à son orchestrateur.');
        } else {
          if (!stream) { // déjà branché par la veille : l'état reçu (tour en cours) n'est pas remis à zéro
            setBusy(false);
            setStatus('Connexion à l’orchestrateur…');
          }
          loadHosts();
          voice.refresh().then(setupConversation);
          voiceOut.refresh();
          mascotte.refresh();
          connect();
        }
      }
      if (!readOnly()) queueMicrotask(() => input.focus({ preventScroll: true }));
      scrollDown();
    },
    close() {
      if (conversation) { conversation.destroy(); conversation = null; }
      voice.abort();
      voiceOut.abort();
      mascotte.destroy();
      if (stream) stream.close();
      stream = null;
      opened = false;
    },
  };
}
