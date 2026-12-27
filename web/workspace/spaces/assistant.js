// « Assistant » : parler avec son projet, de face, comme dans un appel. La mascotte et ce qu'elle dit tiennent la page ;
// rien ne démarre tant que la personne n'a rien écrit ni dit.

import { createAbout } from '../assistant/about.js';
import { createAsks } from '../assistant/asks.js';
import { createComposer } from '../assistant/composer.js';
import { el, fillWhenNew, remarkWithLink, sheet } from '../assistant/dom.js';
import { createHistory } from '../assistant/history.js';
import { createMascot, moodOf } from '../assistant/mascot.js';
import { limitNotice, needsReading, nobodyHere, pilotDecided, restLine, sayElsewhere } from '../assistant/phrases.js';
import { elsewhere, sessionOf, watchSessions } from '../assistant/session.js';
import { createStage } from '../assistant/stage.js';
import { lastExchange, limitsOf, passages, waitedFor, wentWell } from '../assistant/thread.js';
import { createVoiceChoice } from '../assistant/voice_choice.js';
import { createWho } from '../assistant/who.js';
import { openable, projectButtons } from '../project_choice.js';
import { phraseTaches, tasksOf } from './apercu-logic.js';

/** Des débuts de phrase : ils remplissent le champ, la personne complète et envoie. */
const STARTERS = [
  ['J’ai une idée', 'J’ai une idée, aide-moi à la préciser : '],
  ['Quelque chose ne marche pas', 'Quelque chose ne marche pas : '],
  ['Explique-moi ce projet', 'Explique-moi ce projet en quelques phrases simples.'],
];

/** En vue « Tous les projets », celui dont on parle (`slug`), gardé d'une visite à l'autre ; vide tant qu'il n'est pas choisi. */
let chosen = '';
/** Le nom des projets, par `slug` : c'est lui qui se lit. */
const names = new Map();
const nameOf = (slug) => names.get(slug) || slug;
/** Écrit avant d'avoir choisi le projet : gardé jusqu'à ce choix, même si la personne va voir une autre page. */
let wanted = '';

export async function mount(canvas, ctx) {
  if (!ctx.scope.all) { converse(canvas, ctx, ctx.host.project); return; }
  const projects = openable((await ctx.api.projects()).projects || []);
  if (ctx.signal.aborted) return;
  for (const { slug, name } of projects) names.set(slug, name || slug);
  if (projects.length === 1) chosen = projects[0].slug;
  if (chosen && names.has(chosen)) converse(canvas, ctx, chosen);
  else chooseProject(canvas, ctx, projects);
}

/** Un seul projet est concerné : la personne écrit ce qu'elle veut, puis le choisit. Rien ne part avant sa relecture. */
function chooseProject(canvas, ctx, projects) {
  const mascot = createMascot(ctx.signal);
  const pick = (slug) => {
    if (wanted.trim()) sessionOf(slug).prepare(wanted.trim());
    wanted = '';
    goTo(ctx, slug);
  };
  const buttons = projects.length
    ? projectButtons(projects, pick)
    : [el('button', { type: 'button', class: 'btn pri', text: 'Ajouter un projet', on: { click: () => ctx.goto('projets') } })];
  const which = el('p', { class: 'as-where', role: 'status' });
  const field = el('textarea', {
    class: 'as-input', rows: '1', enterkeyhint: 'go', placeholder: 'Dis-moi ce que tu veux faire', 'aria-label': 'Dis-moi ce que tu veux faire',
  });
  field.value = wanted;
  field.addEventListener('input', () => { wanted = field.value; });
  field.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    if (!field.value.trim()) return;
    which.textContent = 'Pour quel projet ?';
    buttons[0].focus();
  });
  canvas.replaceChildren(el('section', { class: 'as', 'data-view': 'home', 'aria-label': 'Assistant' },
    el('div', { class: 'as-face' }, mascot.element),
    el('div', { class: 'as-hello' }, el('h2', { text: projects.length ? 'On parle de quel projet ?' : 'Il n’y a pas encore de projet ici.' })),
    projects.length ? el('div', { class: 'as-talk', 'data-call': 'off' }, field) : null,
    which,
    el('div', { class: 'as-starters' }, ...buttons),
    el('p', { class: 'as-foot' }))); // vide : sa place garde le choix au milieu de la page, comme l'accueil
}

/** Passe à la conversation d'un autre projet ; vide : le choisir. Celle qu'on quitte continue. */
function goTo(ctx, slug) {
  chosen = slug;
  ctx.goto('assistant', {});
}

/** Grimoire n'est pas installé dans ce projet : une ligne le dit et mène au guide. Sans réponse, on n'affirme rien. */
async function sayIfNotInstalled(line, ctx, project) {
  const health = await ctx.api.health(project).catch(() => null);
  line.hidden = health?.kit?.scaffolded !== false;
}

/** « Où en est Cuisine du soir : 2 à faire, 1 bloquée », lu à l'arrivée. Sans tâche, ou sans réponse : pas de ligne. */
async function sayWhereItStands(line, ctx, project) {
  const sheet = await ctx.api.sheet(project || undefined, ['name', 'taskCounts']).catch(() => null);
  const tasks = phraseTaches(tasksOf(sheet?.taskCounts));
  line.textContent = tasks && `Où en est ${sheet.name || nameOf(project)} : ${tasks}`;
}

/** Les jetons du jour, lus à l'arrivée et à la fin d'une réponse, jamais en boucle ; illisibles : pas de chiffre. */
function dayCost(ctx, onRead) {
  let tokens = 0;
  return {
    tokens: () => tokens,
    async read() {
      const view = await ctx.api.depenses(ctx.scope.all).catch(() => null);
      tokens = view?.tokens?.total || 0;
      if (!ctx.signal.aborted) onRead();
    },
  };
}

function converse(canvas, ctx, project) {
  const session = sessionOf(project);
  const mascot = createMascot(ctx.signal);
  // `grimoire serve` n'a qu'un projet et ne le vise pas : l'Atelier retient alors celui que nomme `status`.
  const about = createAbout({ project: project || ctx.host.status?.slug, onRemove: () => { composer.focus(); draw(); } });
  const composer = createComposer({
    session, readOnly: () => ctx.host.readOnly, about, onActivity: draw, onRefused: () => who.glance(),
    toConfirm: (...reply) => asks.confirm(...reply), onTrouble: sayTrouble, onFirstTalk: () => voiceChoice.begin(),
  });
  const { call } = composer;
  const stage = createStage(mascot.element, call);
  const voiceChoice = createVoiceChoice({ call, signal: ctx.signal });
  const who = createWho({ session, onChange: draw, voice: call.voice, onVoice: voiceChoice.open });
  const asks = createAsks({ session, call, inOwnWords: composer.aim, onSettled: takeFocus });
  const history = createHistory({ session });
  const again = sheet({ title: 'On repart de zéro ?', name: 'restart', fill: restartQuestion });

  const review = el('button', { type: 'button', class: 'btn', text: 'Notre échange', on: { click: history.open } });
  const restart = el('button', { type: 'button', class: 'btn', text: 'Nouvelle conversation', on: { click: again.open } });
  const subject = ctx.scope.all && el('button', {
    type: 'button', class: 'btn', text: `Projet : ${nameOf(project)}`, title: 'Parler d’un autre projet', on: { click: () => goTo(ctx, '') },
  });
  const hello = el('div', { class: 'as-hello' }, el('h2', { text: 'Salut. Qu’est-ce que tu voudrais faire ?' }),
    el('p', { text: 'Dis-le avec tes mots, même si c’est flou. On va y voir clair ensemble.' }));
  const starters = el('div', { class: 'as-starters' }, ...STARTERS.map(([name, text]) => el('button', {
    type: 'button', class: 'btn', text: name, on: { click: () => composer.suggest(text) },
  })));
  const standing = el('button', {
    type: 'button', class: 'as-link', 'data-role': 'standing',
    on: { click: () => (ctx.scope.all ? ctx.scope.set(project, '#travail') : ctx.goto('travail')) },
  });
  const where = el('p', { class: 'as-where' }, standing);
  const remedies = el('div', { class: 'as-starters' });
  const remedy = el('p');
  const nobody = el('div', { class: 'as-hello' }, el('h2', { text: 'Je n’ai personne pour te répondre ici.' }), remedy, remedies);
  const news = el('div', { class: 'as-news' });
  const guide = remarkWithLink('Grimoire n’est pas installé dans ce projet.', 'Voir comment démarrer', '#a-traiter?view=demarrer');
  guide.classList.add('as-setup');
  guide.hidden = true;
  if (ctx.scope.all) {
    guide.querySelector('a').addEventListener('click', (event) => { event.preventDefault(); ctx.scope.set(project, '#a-traiter?view=demarrer'); });
  }
  const foot = el('p', { class: 'as-foot', role: 'status' });
  const cost = dayCost(ctx, () => draw());
  // `aria-live` : la zone de travail du cockpit relirait toute la page à chaque mot ; ici, seul ce qui compte s'annonce.
  const root = el('section', { class: 'as', 'aria-label': 'Assistant', 'aria-live': 'off' },
    el('header', { class: 'as-top' }, who.pill, el('div', { class: 'as-top-more' }, subject || null, review, restart), guide, news),
    stage.face, hello, nobody, stage.text, stage.more, asks.element, asks.said, composer.element, starters, where, foot, stage.spoken,
    who.element, voiceChoice.element, history.element, again.element);

  let wasAnswering = false;
  let trouble = { why: '', during: null }; // ce qui n'a pas marché (recommencer, lire à voix haute), tant que rien d'autre ne s'est dit

  function sayTrouble(why) {
    trouble = { why, during: lastExchange(session.state.thread) };
    draw();
  }

  function restartQuestion() {
    return [
      el('p', { text: 'Notre échange s’efface de cette machine et je ne m’en souviendrai plus. Ce qui a changé dans tes fichiers reste.' }),
      el('div', { class: 'as-ask-answers' },
        el('button', { type: 'button', class: 'btn pri', text: 'Effacer et recommencer', on: { click: startOver } }),
        el('button', { type: 'button', class: 'btn', text: 'Garder', on: { click: again.close } })),
    ];
  }

  async function startOver() {
    again.close();
    try {
      await session.chat.chatNew();
      sayTrouble('');
    } catch (error) { sayTrouble(`Je n’ai pas pu recommencer : ${error.message}`); }
    takeFocus();
  }

  /** Au clavier, on retrouve le champ ; sur un téléphone, il ne s'ouvre pas tout seul. */
  function takeFocus() {
    if (matchMedia('(pointer: fine)').matches) composer.focus();
  }

  function footText({ thread, lost }) {
    if (lost) return 'Je ne capte plus le cockpit. Je réessaie…';
    if (trouble.why && trouble.during === lastExchange(thread)) return trouble.why;
    if (ctx.host.readOnly) return 'Lecture seule : tu peux relire notre échange, pas m’écrire.';
    const limit = limitNotice(limitsOf(thread));
    if (limit) return limit;
    // En plein appel, ou sans personne pour répondre, « quand tu m'écris » n'aurait pas de sens.
    const asleep = thread.agent === 'asleep' && !thread.busy && call.line().mode === 'off' && !who.isMissing();
    return asleep ? restLine({ voice: call.available(), tokens: cost.tokens() }) : '';
  }

  /** Au repos, la ligne mène aux Dépenses dès qu'il y a un chiffre à expliquer. */
  function drawFoot() {
    const line = footText(session.state);
    const link = cost.tokens() > 0 && line.startsWith('Je ne démarre');
    fillWhenNew(foot, [line, link], () => [...(line ? [el('span', { text: line })] : []), ...(link ? [el('button', {
      type: 'button', class: 'as-link', text: 'Voir les dépenses', on: { click: () => ctx.goto('depenses') },
    })] : [])]);
  }

  /** Toute la page à partir de l'état : chaque changement, et chaque seconde pendant une réponse. */
  function draw() {
    if (ctx.signal.aborted) return; // page quittée : ce qui lui reste à dire attend la prochaine visite
    const { state } = session;
    const { thread, lost } = state;
    const at = Date.now();
    const exchange = lastExchange(thread);
    const texts = exchange ? passages(exchange) : [];
    const seconds = waitedFor(thread, at);
    const missing = who.isMissing() && !exchange;
    const others = elsewhere(session);

    root.dataset.view = exchange ? (needsReading(texts) ? 'reading' : 'call') : 'home';
    root.dataset.call = call.line().mode;
    hello.hidden = Boolean(exchange) || missing;
    starters.hidden = hello.hidden || ctx.host.readOnly || call.line().mode !== 'off';
    where.hidden = hello.hidden || call.line().mode !== 'off';
    nobody.hidden = !missing;
    if (missing) {
      remedy.textContent = nobodyHere(who.found());
      fillWhenNew(remedies, who.absence(), who.absent);
    }
    composer.element.hidden = missing || ctx.host.readOnly;
    if (composer.element.hidden) call.hangUp(); // jamais de micro ouvert sans la barre qui le dit
    review.hidden = !exchange;
    restart.hidden = !exchange || ctx.host.readOnly;
    fillWhenNew(news, [thread.pilot, others], () => [
      ...(thread.pilot && thread.pilot.count ? [remarkWithLink(pilotDecided(thread.pilot.count), 'Voir lesquelles', thread.pilot.journal)] : []),
      ...others.map(({ project: slug, signal }) => el('p', { class: 'as-remark' }, `${sayElsewhere({ project: nameOf(slug), signal })} `,
        el('button', { type: 'button', class: 'as-link', text: 'Y aller', on: { click: () => goTo(ctx, slug) } }))),
    ]);

    who.render(thread);
    session.setNoAgent(who.isMissing());
    stage.render(thread, { texts, seconds, at, lost });
    composer.render(state);
    asks.render(thread, mayTakeFocus);
    drawFoot();

    const reading = Boolean(call.reading()); // une lecture commencée va au bout, même sans le cockpit
    if (lost && !reading) mascot.set('sleep');
    else if (missing) mascot.set('sorry');
    else mascot.set(moodOf(thread, { typing: composer.typing(), recording: composer.recording(), reading, call: call.line().mode, seconds, now: at }));
    if (wasAnswering && !thread.busy && wentWell(exchange)) mascot.set('joy', 900);
    if (wasAnswering && !thread.busy) cost.read(); // une réponse vient de finir : ce qu'elle a coûté
    wasAnswering = thread.busy;
  }

  /** Une demande qui arrive prend le focus, sauf si la personne écrit, ou travaille ailleurs dans le cockpit. */
  function mayTakeFocus() {
    const { activeElement } = document;
    return !composer.typing() && (activeElement === document.body || root.contains(activeElement));
  }

  /**
   * Une lettre tapée hors du champ y va, au lieu de déclencher un raccourci du cockpit : « non » s'écrit, il n'agit pas.
   * En plein appel il n'y a pas de champ : elle ne fait rien. « ? » ouvre l'aide, comme ailleurs.
   */
  function catchTyping(event) {
    const letter = event.key.length === 1 && !' ?'.includes(event.key) && !event.ctrlKey && !event.metaKey && !event.altKey;
    const here = event.target === document.body || root.contains(event.target);
    if (!letter || !here || composer.element.hidden || event.target.closest('input, textarea, select, dialog')) return;
    event.stopPropagation();
    if (composer.canWrite()) composer.focus();
  }

  canvas.replaceChildren(root);
  mascot.set('welcome', 2600);
  const stopWatching = watchSessions(draw);
  const clock = setInterval(() => { if (session.state.thread.busy) draw(); }, 1000);
  document.addEventListener('keydown', catchTyping, { capture: true, signal: ctx.signal });
  ctx.signal.addEventListener('abort', () => {
    stopWatching();
    clearInterval(clock);
    composer.release();
    session.leave();
  }, { once: true });
  session.enter();
  who.glance();
  cost.read();
  if (ctx.params?.choix) who.pill.click(); // venu de Réglages › Modèles pour changer
  sayIfNotInstalled(guide, ctx, project);
  sayWhereItStands(standing, ctx, project);
  takeFocus();
}
