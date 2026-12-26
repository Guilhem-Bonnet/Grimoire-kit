// Atelier de spec, lot 5 : l'assistant qui guide le cadrage (épique #1197, #1342).
//
// Une barre, toujours au même endroit sous la feuille. Le moteur est l'agent de l'hôte, piloté par le chat du cockpit :
// la page n'envoie jamais le texte d'une consigne, seulement un identifiant de geste (liste fermée côté serveur,
// `src/grimoire/tools/workspace_atelier_assistant.py`) et, pour « Répondre », la réponse de la personne. L'assistant n'écrit
// pas dans le document : l'agent consigne la réponse que l'humain vient de donner, propose par suggestion, commente.
// L'état vient de `GET atelier/chantiers/<slug>/entretien` (état de l'entretien et faits du chat), relu régulièrement.

import { publish } from '../mascotte_bus.js';
import { badge, icon } from '../shell.js';
import { createGuided, engineBadge } from './atelier-entretien.js';
import { avancementText } from './atelier-avancement.js';
import { keepFocus, setText } from './atelier-focus.js';
import { initialOpen, pillSummary, readPref, writePref } from './atelier-layout-logic.js';
import { BIG_KEY, handKey, readFlag, writeFlag } from './atelier-entretien-logic.js';

const PHASE_NAMES = { brief: 'Brief', brainstorm: 'Brainstorm', comprehension: 'Compréhension', exigences: 'Exigences', 'cahier-des-charges': 'Cahier des charges' };
const PHASE_ORDER = ['brief', 'brainstorm', 'comprehension', 'exigences', 'cahier-des-charges'];
const POSTURES = [['explorer', 'Explorer'], ['sceptique', 'Sceptique'], ['simplificateur', 'Simplificateur']];
const MODEL_GESTES = [['modele-reformuler', 'Reformuler'], ['modele-suggerer', 'Suggérer'], ['modele-challenger', 'Questionner'], ['modele-relance', 'Relancer']];
const FAST_MS = 1000;
const SLOW_MS = 5000;

function el(tag, className, text, attrs) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
  return node;
}

/**
 * `hooks` : `focus()` la phase affichée, `goPhase(id)` la navigation existante, `reload(message)` le rechargement
 * du document, `say(message)` la ligne d'état de la feuille, `drafts` les brouillons locaux (voir `atelier-brouillons.js`),
 * `address()` la remise à jour de l'adresse, `project` le projet du document,
 * `files(fichiers, annexes, { force })` (facultatif) reçoit à chaque réponse l'empreinte des fichiers de phase, celle des
 * suggestions et des commentaires, et `force` quand un tour d'agent vient de finir (voir `atelier-synchro.js`).
 * Onglet caché, le pouls ne fait aucune requête ; il repart dès le retour.
 */
export function createAssistant(ctx, slug, hooks) {
  // Colonne à droite du document (large) ou tiroir (étroit) ; replié, il ne reste que la pastille de la barre des phases.
  const bar = el('aside', 'at-asst', null, { 'aria-label': 'Assistant du cadrage', 'data-role': 'assistant', id: 'at-asst-panel' });
  // Le contenu change à chaque état ; la mascotte (si la fonction en test est allumée) reste posée à côté, jamais refaite.
  const main = el('div', 'at-asst-main');
  bar.append(main);
  const pill = el('button', 'at-asst-pill', null, { type: 'button', 'data-role': 'assistant-pill', 'aria-expanded': 'false', 'aria-controls': 'at-asst-panel' });
  const pillText = el('span', 'at-asst-pill-text');
  const pillCount = el('span', 'at-asst-pill-count', null, { 'aria-hidden': 'true' });
  pill.append(icon('i-act-add'), pillText, pillCount);
  const storage = (() => { try { return window.localStorage; } catch { return null; } })();
  let open = true;
  // « Agrandir » : l'entretien au centre, le document replié à côté (un rail à rouvrir). Le choix est mémorisé par navigateur ;
  // il ne s'applique que panneau déplié, et se défait de lui-même quand le panneau se replie.
  let big = readFlag(storage, BIG_KEY);
  const rail = el('button', 'at-asst-rail', null, { type: 'button', 'data-role': 'document-rail', 'aria-label': 'Déplier le document', title: 'Déplier le document' });
  rail.append(icon('i-act-back'), el('span', 'at-asst-rail-text', 'Document'));
  rail.hidden = true;
  // Venu de l'accueil pour répondre à des questions : elles sont seules à l'écran, et l'adresse le dit (un rechargement les
  // retrouve). Déplier le document, replier le panneau ou reprendre avec l'assistant y met fin.
  let asking = false;
  const setAsking = (next) => {
    if (asking === next) return;
    asking = next;
    bar.parentElement?.classList.toggle('at-asst-only', asking);
    hooks.address();
  };
  const paintBig = () => {
    const on = big && open;
    if (!on) setAsking(false);
    const grid = bar.parentElement;
    if (grid) grid.classList.toggle('at-asst-big', on);
    bar.classList.toggle('is-big', on);
    rail.hidden = !on;
    const toggle = bar.querySelector('[data-act="grow"]');
    if (toggle) {
      toggle.setAttribute('aria-pressed', String(on));
      toggle.lastChild.textContent = on ? 'Réduire' : 'Agrandir';
      toggle.title = on ? 'Rendre au document sa place' : 'Mettre l’entretien au centre, le document replié à côté';
    }
  };
  const setBig = (next, { focus = false } = {}) => {
    big = next;
    writeFlag(storage, BIG_KEY, big);
    paintBig();
    if (focus) bar.querySelector('[data-act="grow"]')?.focus({ preventScroll: true });
  };
  rail.addEventListener('click', () => setBig(false));
  const setOpen = (next, { remember = true, focus = false } = {}) => {
    open = next;
    bar.hidden = !open;
    pill.hidden = open;
    pill.setAttribute('aria-expanded', String(open));
    if (remember) writePref(storage, slug, open);
    paintBig();
    if (focus) (open ? bar.querySelector('[data-act="fold"]') : pill)?.focus({ preventScroll: true });
  };
  /** Appelée une fois la barre posée dans la page : le choix mémorisé du chantier, sinon la largeur, décide. */
  const layout = () => {
    bar.after(rail);
    setOpen(initialOpen(readPref(storage, slug), hooks.narrow ? !hooks.narrow() : true, hooks.phone ? hooks.phone() : false), { remember: false });
  };
  pill.addEventListener('click', () => setOpen(true, { focus: true }));
  /** Ce qui attend, dit sur la pastille : question en cours, suggestions, permission. */
  // La personne a choisi les questions sans IA, même si un agent est là : ce document le retient jusqu'au choix inverse.
  const hand = handKey(hooks.project, slug);
  let byHand = readFlag(storage, hand);
  const alone = (v) => Boolean(v && v.agent && (byHand || !v.agent.available));
  // Sans agent, la question guidée en cours (cadrage joué dans la page) attend la personne comme celle d'un agent.
  const guidedAsking = (v) => Boolean(alone(v) && v.guide && v.guide.available && v.guide.started && !v.guide.finished);
  const paintPill = () => {
    const v = view;
    const turn = (v && v.turn) || {};
    const sum = pillSummary({
      error: v ? v.error : '',
      unavailable: Boolean(v && v.agent && !v.agent.available && !(v.guide && v.guide.available)),
      permission: Boolean(turn.permission),
      question: Boolean(v && v.question && !turn.mine) || guidedAsking(v),
      busy: Boolean(turn.mine),
      suggestions: hooks.suggestions ? hooks.suggestions() : 0,
    });
    setText(pillText, sum.text);
    setText(pillCount, sum.count > 0 ? String(sum.count) : '');
    pillCount.hidden = sum.count < 1;
    pill.setAttribute('data-tone', sum.tone);
    pill.setAttribute('aria-label', `${sum.text}${sum.count > 0 ? ` (${sum.count} en attente)` : ''}. Ouvrir l’assistant.`);
  };
  let mascotte = null;
  let view = null;
  let signature = '';
  let wasMine = false;
  let covered = -1;
  let timer = null;
  let skippedHidden = false; // le dernier tour n'a rien demandé parce que l'onglet était caché
  let draft = '';
  // Sans agent joignable, le cadrage se joue dans la page avec les questions du kit (voir atelier-entretien.js).
  const guided = createGuided(ctx, slug, {
    focus: () => hooks.focus(), reload: (m, k) => hooks.reload(m, k), ownWrite: (send) => (hooks.ownWrite ? hooks.ownWrite(send) : send()), say: (m, k) => hooks.say(m, k), refresh: () => tick(), drafts: hooks.drafts,
    // Voir une rubrique dans le document : l'entretien agrandi lui rend d'abord sa place (le document est replié).
    show: (phaseId, section) => { if (big) setBig(false); if (hooks.showRubrique) hooks.showRubrique(phaseId, section); },
    unfold: () => (hooks.phone && hooks.phone() ? setOpen(false, { remember: false, focus: true }) : setBig(false, { focus: true })),
  });

  const withAgent = () => {
    byHand = false;
    writeFlag(storage, hand, false);
    setAsking(false);
    render();
    bar.querySelector('.at-asst-body :is(textarea, button)')?.focus({ preventScroll: true });
  };

  const call = async (body, done) => {
    try {
      await ctx.api.atelierAssistant(slug, { phase: hooks.focus(), ...body });
      if (done) hooks.say(done);
    } catch (cause) {
      if (!ctx.signal.aborted) {
        const message = `L’assistant n’a pas pu partir : ${cause.message || cause}`;
        hooks.say(message);
        if (body.block_id && hooks.blockError) hooks.blockError(body.block_id, message); // le geste visait un bloc : l'erreur s'y lit aussi
      }
    }
    await tick();
  };

  const button = (label, act, onClick, { primary = false, iconName = '' } = {}) => {
    const node = el('button', 'at-btn' + (primary ? ' pri' : ''), null, { type: 'button', 'data-act': act });
    if (iconName) node.append(icon(iconName));
    node.append(label);
    node.addEventListener('click', onClick);
    return node;
  };

  const head = (text) => {
    const mark = el('span', 'at-ai', null, { 'aria-hidden': 'true' });
    mark.append(icon('i-act-add'));
    const who = el('div', 'at-asst-head');
    const fold = el('button', 'at-asst-fold', null, { type: 'button', 'data-act': 'fold', 'aria-label': 'Replier l’assistant', title: 'Replier l’assistant' });
    fold.append(icon('i-act-close'));
    fold.addEventListener('click', () => setOpen(false, { focus: true }));
    const grow = el('button', 'at-asst-grow', null, { type: 'button', 'data-act': 'grow', 'aria-pressed': String(big && open) });
    grow.append(big && open ? 'Réduire' : 'Agrandir');
    grow.title = big && open ? 'Rendre au document sa place' : 'Mettre l’entretien au centre, le document replié à côté';
    grow.addEventListener('click', () => setBig(!big, { focus: true }));
    who.append(mark, el('b', null, 'Grimoire'), el('span', 'at-muted', text || ''), grow, fold);
    return who;
  };

  /** Les faits que la mascotte reflète : ce que l'assistant dit (entretien) et les suggestions du document. */
  const syncMascotte = () => {
    paintPill();
    if (!mascotte) return;
    const v = view;
    const turn = (v && v.turn) || {};
    const facts = {
      error: v ? v.error : '',
      unavailable: Boolean(v && v.agent && !v.agent.available && !(v.guide && v.guide.available)),
      question: Boolean(v && v.question && !turn.mine) || guidedAsking(v),
      permission: Boolean(turn.permission),
      suggestions: hooks.suggestions ? hooks.suggestions() : 0,
      busy: Boolean(turn.mine),
      text: v && v.question ? v.question.text : (guidedAsking(v) && v.guide.current ? v.guide.current.question : ''),
    };
    mascotte.update(facts);
    // La mascotte permanente du cockpit s'efface ici (celle de l'Atelier la remplace) et sait où mener un clic ailleurs.
    publish('assistant', { ...facts, slug });
  };

  /** Le clic sur la mascotte : le panneau passe au premier plan sur ce qui attend. */
  const activate = (target) => {
    if (target === 'suggestion') { if (hooks.showSuggestion && hooks.showSuggestion()) return; }
    if (!open) setOpen(true, { focus: false });
    bar.scrollIntoView({ block: 'nearest' });
    const aim = (target === 'question' && bar.querySelector('.at-asst-area'))
      || (target === 'permission' && bar.querySelector('[data-act="open-chat"]'))
      || bar.querySelector('.at-asst-area, button:not([disabled])');
    if (aim) aim.focus();
  };

  /**
   * La dictée du mode conversation arrive dans le champ de réponse. Rien n'est envoyé : l'envoi reste un clic ou Entrée,
   * car un geste de l'assistant ne se déclenche pas par une dictée (garde du serveur).
   */
  const fill = (text) => {
    const area = bar.querySelector('.at-asst-area');
    if (!area) return false;
    area.value = area.value.trim() ? `${area.value.trim()} ${text}` : text;
    area.dispatchEvent(new Event('input', { bubbles: true })); // le brouillon suit
    area.focus({ preventScroll: true });
    return true;
  };

  // La mascotte : seulement si la fonction en test « Mascotte » est allumée (sinon ce module n'est jamais demandé).
  ctx.api.testFeatures().then(async (features) => {
    if (!features || features.mascotte !== true || ctx.signal.aborted) return;
    const { createAtelierMascotte } = await import('./atelier-mascotte.js');
    if (ctx.signal.aborted) return;
    mascotte = createAtelierMascotte(ctx, { activate, fill, say: hooks.say });
    bar.prepend(mascotte.element);
    ctx.signal.addEventListener('abort', () => publish('assistant', null));
    syncMascotte();
  }).catch(() => { /* sans mascotte, la barre reste telle quelle */ });

  /** Le moteur de chaque geste, dit en clair : l'agent de l'hôte (sans modèle du kit), ou le modèle optionnel du kit. */
  const engineNote = (v) => {
    const m = v.modele;
    let text = 'Moteur : agent de ton outil, sans modèle du kit.';
    if (m && m.enabled && m.available) {
      text = `Moteur : agent de ton outil (sans modèle) ; modèle du kit actif sur les blocs, haiku ou sonnet au choix. Jetons du jour : ${m.budget.day} sur ${m.budget.day_cap}.`;
    } else if (m && m.enabled) {
      text = `Moteur : agent de ton outil, sans modèle. Modèle du kit indisponible : ${m.reason}.`;
    }
    // Sans modèle du kit, c'est un détail : l'assistant dit déjà qui répond.
    return el('p', `at-muted at-asst-engine${m && m.enabled ? '' : ' tech-only'}`, text, { 'data-role': 'engine-note' });
  };

  // Le panneau est redessiné quand l'état de l'entretien ou la phase lue change : la réponse en cours de saisie (reprise du
  // brouillon) et le focus, curseur compris, passent au nouvel élément équivalent. Le focus n'est jamais pris s'il était ailleurs.
  const render = () => keepFocus(main, draw);

  const draw = () => {
    const v = view;
    main.replaceChildren();
    syncMascotte();
    if (!v) return;
    const busy = Boolean(v.turn.mine);
    const where = v.current ? `${v.current.title}, ${PHASE_NAMES[v.current.phase] || v.current.phase}` : '';
    const progress = v.avancement ? avancementText(v.avancement) : ''; // court : le panneau est une colonne étroite
    main.append(head(progress), engineBadge(v, { alone: alone(v) }), alone(v) ? '' : engineNote(v));
    if (alone(v)) {
      main.append(guided.render(v));
      if (v.agent.available) {
        const change = el('button', 'at-link at-asst-switch', 'Continuer avec l’assistant', { type: 'button', 'data-act': 'with-agent' });
        change.addEventListener('click', withAgent);
        main.append(change);
      }
      return;
    }
    const body = el('div', 'at-asst-body');
    main.append(body);
    if (v.error) { body.append(el('p', 'at-error', v.error, { role: 'alert' })); return; }
    if (v.turn.permission) {
      const ask = el('p', null, 'L’agent attend une permission sur la page Assistant.', { 'data-role': 'assistant-permission' });
      body.append(ask, button('Ouvrir l’assistant', 'open-chat', () => ctx.goto('assistant')));
    }
    if (!v.started) {
      body.append(el('p', null, 'Je peux t’aider à remplir ce document : je pose les questions une à une, tu réponds, et il se remplit.', { 'data-role': 'assistant-invite' }));
      const row = el('div', 'at-asst-row');
      row.append(button('Démarrer le cadrage', 'start', () => call({ geste: 'demarrer' }, 'Cadrage lancé : la première question arrive.'), { primary: true, iconName: 'i-act-send' }));
      if (busy) { row.replaceChildren(el('span', 'at-muted', 'Grimoire prépare la première question…', { role: 'status' }), pause()); }
      body.append(row);
      return;
    }
    const focus = hooks.focus();
    const here = v.phases[focus];
    if (v.complete) {
      // Complet seulement si plus aucun bloc n'est resté au gabarit ; sinon on dit combien de points restent à préciser.
      const av = v.avancement;
      body.append(el('p', null, av && av.etat !== 'complet'
        ? `L’essentiel est dit. Pour finir : ${avancementText(av)}. Complète ce qui reste dans le document.`
        : 'Le cadrage est complet : tous les points sont renseignés. Relis le document, puis valide et découpe quand tu es prêt.', { 'data-role': av && av.etat !== 'complet' ? 'assistant-cadre' : 'assistant-complete' }));
      return;
    }
    if (here && here.complete) {
      const next = PHASE_ORDER[PHASE_ORDER.indexOf(focus) + 1];
      const line = el('p', null, `La partie ${PHASE_NAMES[focus] || focus} est complète.`, { 'data-role': 'assistant-phase-done' });
      body.append(line);
      if (next) line.after(button(`Passer à ${PHASE_NAMES[next]}`, 'next-phase', () => hooks.goPhase(next)));
    }
    if (busy) {
      const row = el('div', 'at-asst-row');
      row.append(el('span', 'at-muted', 'Grimoire réfléchit…', { role: 'status', 'data-role': 'assistant-busy' }), pause());
      body.append(row);
      return;
    }
    if (v.question) {
      const q = el('div', 'at-asst-q', null, { 'data-role': 'assistant-question' });
      const tags = el('div', 'at-asst-tags');
      const asked = v.question;
      if (asked.angle) tags.append(badge(`${asked.title}, ${PHASE_NAMES[asked.phase] || asked.phase}`, 'acc'));
      q.append(tags, el('p', null, v.question.text));
      body.append(q, answerForm(v));
    } else {
      body.append(el('p', null, `L’entretien est ouvert${where ? ` : prochain sujet, ${where}` : ''}.`, { 'data-role': 'assistant-open' }));
      body.append(button('Reprendre', 'resume', () => call({ geste: 'reprendre' }, 'Je reprends l’entretien : la prochaine question arrive.'), { primary: true, iconName: 'i-act-next' }));
    }
  };

  const pause = () => button('Pause', 'pause', async () => {
    try { await ctx.api.chatCancel(); hooks.say('Tour arrêté : tu peux reprendre quand tu veux.'); } catch (cause) { hooks.say(`Arrêt non transmis : ${cause.message || cause}`); }
    await tick();
  }, { iconName: 'i-act-pause' });

  const answerForm = (v) => {
    // L'angle que l'agent a NOMMÉ pour sa question (validé par le serveur) : celui que les deux gestes visent.
    const shown = v.question && v.question.angle ? v.question.angle : '';
    const label = shown ? ` : ${v.question.title}` : '';
    const area = el('textarea', 'at-asst-area', null, { rows: '2', 'aria-label': 'Ta réponse', placeholder: 'Ta réponse — Entrée envoie, Maj+Entrée saute une ligne', maxlength: '4000' });
    area.value = draft;
    area.addEventListener('input', () => { draft = area.value; });
    const send = async () => {
      const text = area.value.trim();
      if (!text) { area.focus(); return; }
      draft = '';
      area.value = '';
      await call({ geste: 'repondre', text }, 'Réponse envoyée : l’agent la consigne.');
    };
    area.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); send(); }
    });
    const row = el('div', 'at-asst-row');
    const unknown = button(`Je ne sais pas${label}`, 'unknown', () => call({ geste: 'ne-sais-pas', angle: shown }, 'Noté comme hypothèse : la question suivante arrive.'));
    const skip = button(`Sans objet${label}`, 'skip', () => call({ geste: 'sans-objet', angle: shown }, 'Sujet écarté : la question suivante arrive.'));
    row.append(button('Répondre', 'answer', send, { primary: true, iconName: 'i-act-send' }), unknown, skip);
    const form = el('div', 'at-asst-form');
    form.append(area, row);
    if (!shown) { // sans angle nommé, ces deux gestes ne sauraient pas ce qu'ils touchent : fermés, et on le dit
      unknown.disabled = true;
      skip.disabled = true;
      form.append(el('p', 'at-muted', 'L’assistant n’a pas dit de quel sujet parle sa question : « Je ne sais pas » et « Sans objet » sont indisponibles. Tu peux toujours répondre.', { 'data-role': 'assistant-noangle' }));
    }
    return form;
  };

  const tick = async () => {
    clearTimeout(timer);
    if (ctx.signal.aborted) return;
    if (document.hidden) { skippedHidden = true; timer = setTimeout(tick, SLOW_MS); return; } // onglet caché : aucune requête
    let next;
    const started = Date.now();
    try {
      next = await ctx.api.atelierEntretien(slug);
    } catch {
      timer = setTimeout(tick, SLOW_MS);
      return;
    }
    if (ctx.signal.aborted) return;
    const mine = Boolean(next.turn.mine);
    const changed = (wasMine && !mine) || (covered >= 0 && next.covered !== covered);
    const was = signature;
    signature = JSON.stringify([next, hooks.focus()]);
    view = next;
    if (signature !== was) render();
    covered = next.covered;
    wasMine = mine;
    // Le redessin garde toute saisie en cours : plus besoin d'attendre qu'elle finisse. Sans le suivi des fichiers, rechargement simple.
    if (hooks.files) await hooks.files(next.fichiers, next.annexes, { force: changed, started }); // fichier de phase, suggestion ou commentaire déposé hors du cockpit : le document le suit
    else if (changed) await hooks.reload();
    timer = setTimeout(tick, mine || next.turn.busy ? FAST_MS : SLOW_MS);
  };

  /** Le bouton « Questionner » d'un bloc : trois postures, une liste fermée ; la réponse arrive comme suggestion ou commentaire. */
  const challenge = (block) => {
    const wrap = el('span', 'at-ch');
    const open = el('button', 'at-ch-add', null, { type: 'button', 'data-act': 'challenge', 'aria-haspopup': 'true', 'aria-expanded': 'false' });
    open.append(icon('i-act-add'), el('span', null, 'Questionner ce bloc'));
    const menu = el('div', 'at-ch-menu', null, { role: 'group', 'aria-label': 'Posture du challenge' });
    menu.hidden = true;
    const close = () => { menu.hidden = true; open.setAttribute('aria-expanded', 'false'); };
    for (const [id, label] of POSTURES) {
      const item = el('button', 'at-btn', label, { type: 'button', 'data-posture': id });
      item.append(el('span', 'at-ch-tag', ' · sans modèle')); // l'agent de l'hôte, pas le modèle du kit
      item.addEventListener('click', async (event) => {
        event.stopPropagation();
        close();
        if (view && !view.agent.available) {
          const message = `Challenge impossible : ${view.agent.reason || 'aucun agent disponible dans ton outil'}. Au terminal : ${view.equivalent}`;
          hooks.say(message);
          if (hooks.blockError) hooks.blockError(block.id, message); // au pied du bloc visé, là où l'on a cliqué
          return;
        }
        await call({ geste: `challenger-${id}`, block_id: block.id }, `Challenge ${label.toLowerCase()} demandé : la réponse arrive sous le bloc, en suggestion ou en commentaire.`);
      });
      menu.append(item);
    }
    // Le modèle optionnel du kit (éteint par défaut) : un sélecteur et quatre gestes, seulement si l'option est active.
    const modelBox = el('div', 'at-ch-model', null, { 'data-role': 'model-box' });
    menu.append(modelBox);
    const fillModel = () => {
      modelBox.replaceChildren();
      const m = view && view.modele;
      if (!m || !m.enabled) return;
      if (!m.available) {
        modelBox.append(el('p', 'at-muted', `Modèle du kit indisponible : ${m.reason}.`, { 'data-role': 'model-off' }));
        return;
      }
      const pick = el('select', 'at-ch-engine', null, { 'aria-label': 'Modèle du kit pour ce geste', 'data-role': 'engine' });
      pick.append(
        el('option', null, 'Modèle par défaut du geste', { value: '' }),
        el('option', null, `Haiku (${m.models.haiku})`, { value: 'haiku' }),
        el('option', null, `Sonnet (${m.models.sonnet})`, { value: 'sonnet' }),
      );
      modelBox.append(pick);
      for (const [geste, label] of MODEL_GESTES) {
        const go = el('button', 'at-btn', null, { type: 'button', 'data-geste': geste });
        const tag = () => { go.textContent = `${label} · ${pick.value || m.defaults[geste]}`; };
        tag();
        pick.addEventListener('change', tag);
        go.addEventListener('click', async (event) => {
          event.stopPropagation();
          close();
          hooks.say('Appel du modèle du kit…');
          try {
            const done = await ctx.api.atelierAssistant(slug, { geste, block_id: block.id, modele: pick.value, phase: hooks.focus() });
            await hooks.reload(`Proposition de ${done.modele} déposée (${done.jetons} jetons) : à relire sous le bloc.`);
          } catch (cause) {
            if (!ctx.signal.aborted) hooks.say(`Modèle du kit : ${cause.message || cause}`);
          }
          await tick();
        });
        modelBox.append(go);
      }
      modelBox.append(el('p', 'at-muted', `Jetons du jour : ${m.budget.day} sur ${m.budget.day_cap} ; ce document : ${m.budget.chantier} sur ${m.budget.chantier_cap}.`));
    };
    open.addEventListener('click', (event) => {
      event.stopPropagation(); // n'ouvre pas l'édition du bloc
      fillModel();
      menu.hidden = !menu.hidden;
      open.setAttribute('aria-expanded', String(!menu.hidden));
    });
    wrap.addEventListener('keydown', (event) => {
      event.stopPropagation();
      if (event.key === 'Escape') { close(); open.focus(); }
    });
    wrap.addEventListener('click', (event) => event.stopPropagation());
    wrap.append(open, menu);
    return wrap;
  };

  ctx.signal.addEventListener('abort', () => clearTimeout(timer));
  // Revenu sur l'onglet : le pouls repart tout de suite au lieu d'attendre la fin de son attente.
  const onVisible = () => { if (!document.hidden && skippedHidden) { skippedHidden = false; tick(); } };
  document.addEventListener('visibilitychange', onVisible);
  ctx.signal.addEventListener('abort', () => document.removeEventListener('visibilitychange', onVisible));
  const first = tick();
  /** Les questions du kit, une à la fois, au centre de la page. */
  const askMe = async () => {
    byHand = true;
    writeFlag(storage, hand, true);
    setOpen(true, { remember: false });
    big = true; // pour cette fois : la taille choisie avec « Agrandir » reste celle de la personne
    paintBig();
    setAsking(true);
    await first;
    signature = '';
    render();
    await guided.start(view);
    if (document.activeElement === document.body) bar.querySelector('.at-asst-area')?.focus({ preventScroll: true });
  };
  return { element: bar, pill, layout, challenge, askMe, asking: () => asking, sync: syncMascotte, refresh: () => { signature = ''; return tick(); } };
}
