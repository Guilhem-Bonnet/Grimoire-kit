// « Assistant » : parler avec son projet, de face, comme dans un appel. La mascotte et ce qu'elle dit tiennent la page ;
// rien ne démarre tant que la personne n'a rien écrit ni dit.

import { currentChatTarget, setChatTarget } from '../api.js';
import { createAbout } from '../assistant/about.js';
import { createAsks } from '../assistant/asks.js';
import { createComposer } from '../assistant/composer.js';
import { el, remarkWithLink } from '../assistant/dom.js';
import { createHistory } from '../assistant/history.js';
import { createMascot, moodOf } from '../assistant/mascot.js';
import { limitNotice, needsReading, pilotDecided } from '../assistant/phrases.js';
import { session } from '../assistant/session.js';
import { createStage } from '../assistant/stage.js';
import { lastExchange, passages } from '../assistant/thread.js';
import { createWho } from '../assistant/who.js';

/** Des débuts de phrase : ils remplissent le champ, la personne complète et envoie. */
const STARTERS = [
  ['J’ai une idée', 'J’ai une idée, aide-moi à la préciser : '],
  ['Quelque chose ne marche pas', 'Quelque chose ne marche pas : '],
  ['Explique-moi ce projet', 'Explique-moi ce projet en quelques phrases simples.'],
];

export async function mount(canvas, ctx) {
  if (ctx.scope.all && !await aimedProject(ctx) && !await chooseProject(canvas, ctx)) return;
  if (!ctx.signal.aborted) converse(canvas, ctx);
}

/** Le projet retenu en vue « Tous les projets », s'il est encore au registre ; sinon le choix est oublié. */
async function aimedProject(ctx) {
  const slug = currentChatTarget();
  if (!slug) return null;
  const { projects = [] } = await ctx.api.projects().catch(() => ({}));
  if (!projects.length || projects.some((project) => project.slug === slug)) return slug;
  setChatTarget(null);
  return null;
}

/** En vue « Tous les projets », un seul est concerné : la personne le choisit. Vrai si la conversation peut commencer. */
async function chooseProject(canvas, ctx) {
  const { projects = [] } = await ctx.api.projects();
  if (ctx.signal.aborted) return false;
  if (projects.length === 1) { setChatTarget(projects[0].slug); return true; }
  const pick = (slug) => { setChatTarget(slug); converse(canvas, ctx); };
  const mascot = createMascot(ctx.signal);
  canvas.replaceChildren(el('section', { class: 'as', 'data-view': 'choose', 'aria-label': 'Assistant' },
    el('div', { class: 'as-face' }, mascot.element),
    el('div', { class: 'as-hello' }, el('h2', { text: projects.length ? 'On parle de quel projet ?' : 'Il n’y a pas encore de projet ici.' })),
    el('div', { class: 'as-starters' }, ...(projects.length
      ? projects.map(({ slug, name }) => el('button', { type: 'button', class: 'btn', text: name || slug, on: { click: () => pick(slug) } }))
      : [el('button', { type: 'button', class: 'btn pri', text: 'Ajouter un projet', on: { click: () => ctx.goto('projets') } })]))));
  return false;
}

/** Grimoire n'est pas installé dans ce projet : une ligne le dit et mène au guide. Sans réponse, on n'affirme rien. */
async function sayIfNotInstalled(line, ctx, slug) {
  const health = await ctx.api.health(ctx.scope.all ? slug : undefined).catch(() => null);
  line.hidden = health?.kit?.scaffolded !== false;
}

/** En vue « Tous les projets », à qui l'on parle se lit ; le nom vient du registre, le slug à défaut. */
async function sayWhichProject(label, ctx, slug) {
  const { projects = [] } = await ctx.api.projects().catch(() => ({}));
  label.textContent = `Tu parles à « ${projects.find((project) => project.slug === slug)?.name || slug} »`;
}

function converse(canvas, ctx) {
  const slug = ctx.scope.all ? currentChatTarget() : ctx.host.project;
  const mascot = createMascot(ctx.signal);
  session.enter(slug); // d'abord : la saisie lit le brouillon de ce projet, pas celui d'avant
  const about = createAbout({ project: () => slug, onRemove: () => { composer.focus(); draw(); } });
  const composer = createComposer({
    session, readOnly: () => ctx.host.readOnly, about, onActivity: draw, onTrouble: (text) => { trouble = text; draw(); },
  });
  const { call } = composer;
  const stage = createStage(mascot.element, call);
  const who = createWho({ onChange: draw, voiceMissing: call.missing });
  const asks = createAsks({ inOwnWords: composer.aim, call, onDone: () => composer.focus() });
  const history = createHistory({ session, billing: who.billing });

  const review = el('button', { type: 'button', class: 'btn', text: 'Notre échange', on: { click: history.open } });
  const restart = el('button', { type: 'button', class: 'btn', text: 'Nouvelle conversation', on: { click: startOver } });
  const otherProject = ctx.scope.all && el('button', {
    type: 'button', class: 'btn', text: 'Changer de projet', on: { click: () => { setChatTarget(null); ctx.goto('assistant', {}); } },
  });
  const hello = el('div', { class: 'as-hello' }, el('h2', { text: 'Salut. Qu’est-ce que tu voudrais faire ?' }),
    el('p', { text: 'Dis-le avec tes mots, même si c’est flou. On va y voir clair ensemble.' }));
  const starters = el('div', { class: 'as-starters' }, ...STARTERS.map(([name, text]) => el('button', {
    type: 'button', class: 'btn', text: name, on: { click: () => composer.suggest(text) },
  })));
  const nobody = el('div', { class: 'as-hello' }, el('h2', { text: 'Je n’ai personne pour te répondre ici.' }),
    el('p', { text: 'Il me faut un assistant installé sur cette machine, comme Claude Code.' }), el('div', { class: 'as-starters' }));
  const news = el('div', { class: 'as-news' });
  const guide = remarkWithLink('Grimoire n’est pas installé dans ce projet.', 'Voir comment démarrer', '#a-traiter?view=demarrer');
  guide.classList.add('as-setup');
  guide.hidden = true;
  if (ctx.scope.all) {
    guide.querySelector('a').addEventListener('click', (event) => { event.preventDefault(); ctx.scope.set(slug, '#a-traiter?view=demarrer'); });
  }
  const whom = ctx.scope.all && el('span', { class: 'as-whom' });
  const foot = el('p', { class: 'as-foot', role: 'status' });
  const root = el('section', { class: 'as', 'aria-label': 'Assistant' },
    el('header', { class: 'as-top' }, who.pill, el('div', { class: 'as-top-more' }, whom || null, otherProject || null, review, restart), guide, news),
    stage.face, hello, nobody, stage.text, asks.element, asks.said, composer.element, starters, foot, stage.spoken, who.element, history.element);

  let wasAnswering = false;
  let trouble = ''; // ce qui n'a pas marché : « Nouvelle conversation », une lecture à voix haute

  async function startOver() {
    trouble = '';
    call.hangUp();
    try { await ctx.api.chatNew(); } catch (error) { trouble = `Je n’ai pas pu recommencer : ${error.message}`; }
    draw();
  }

  function footText({ thread, lost }) {
    if (lost) return 'Je ne capte plus le cockpit. Je réessaie…';
    if (trouble) return trouble;
    if (ctx.host.readOnly) return 'Lecture seule : tu peux relire notre échange, pas m’écrire.';
    const limit = limitNotice(thread.limits);
    if (limit) return limit;
    // Sans champ à l'écran, « quand tu m'écris » n'aurait pas de sens.
    const asleep = thread.agent === 'asleep' && !thread.busy && call.line().mode === 'off' && !who.isMissing();
    return asleep ? `Rien ne tourne. Je ne démarre que quand tu m’écris${call.available() ? ' ou me parles' : ''}.` : '';
  }

  /** Toute la page à partir de l'état : chaque changement, et chaque seconde pendant une réponse. */
  function draw() {
    const { state } = session;
    const { thread } = state;
    const at = Date.now();
    const exchange = lastExchange(thread);
    const texts = exchange ? passages(exchange) : [];
    const seconds = exchange && exchange.startedAt ? (at - exchange.startedAt) / 1000 : 0;
    const missing = who.isMissing() && !exchange;

    root.dataset.view = exchange ? (needsReading(texts) ? 'reading' : 'call') : 'home';
    root.dataset.call = call.line().mode;
    hello.hidden = Boolean(exchange) || missing;
    starters.hidden = hello.hidden || ctx.host.readOnly || call.line().mode !== 'off';
    nobody.hidden = !missing;
    if (missing) nobody.lastElementChild.replaceChildren(...who.absent());
    composer.element.hidden = missing || ctx.host.readOnly;
    review.hidden = thread.exchanges.length < 2;
    news.replaceChildren(...(thread.pilot && thread.pilot.count ? [remarkWithLink(pilotDecided(thread.pilot.count), 'Voir lesquelles', thread.pilot.journal)] : []));
    restart.hidden = !exchange || ctx.host.readOnly;

    who.render(thread);
    session.setNoAgent(who.isMissing());
    stage.render(thread, { texts, seconds, at, billing: who.billing() });
    composer.render(state);
    asks.render(thread, () => !composer.typing());
    foot.textContent = footText(state);

    mascot.set(moodOf(thread, {
      typing: composer.typing(), recording: composer.recording(), reading: Boolean(call.reading()), call: call.line().mode, seconds, now: at,
    }));
    if (wasAnswering && !thread.busy && exchange && exchange.stop === 'end_turn') mascot.set('joy', 900);
    wasAnswering = thread.busy;
  }

  canvas.replaceChildren(root);
  mascot.set('welcome', 2600);
  const unsubscribe = session.subscribe(draw);
  const clock = setInterval(() => { if (session.state.thread.busy) draw(); }, 1000);
  ctx.signal.addEventListener('abort', () => {
    unsubscribe();
    clearInterval(clock);
    composer.release();
    session.leave();
  }, { once: true });
  draw();
  who.refresh();
  sayIfNotInstalled(guide, ctx, slug);
  if (whom) sayWhichProject(whom, ctx, slug);
  if (matchMedia('(pointer: fine)').matches) composer.focus();
}
