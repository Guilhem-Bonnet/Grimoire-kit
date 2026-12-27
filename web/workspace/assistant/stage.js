// La scène : la mascotte, ce qu'elle fait en ce moment, et ce qu'elle dit. Seul le dernier échange est là, comme les
// sous-titres d'un appel ; les autres se relisent dans « Notre échange ».

import { markdownInto } from '../markdown.js';
import { callDetails } from '../tool_call_view.js';
import { el, fillWhenNew, listenButton, remarkWithLink } from './dom.js';
import { bill, doing, duration, pilotGesture, preparing, stopped, whatWasDone } from './phrases.js';
import { doneSteps, hasFailed, isSpeaking, isWaiting, lastExchange, remarksOf, runningStep } from './thread.js';

const STEP_STATE = { completed: 'fait', failed: 'raté', interrupted: 'interrompu', in_progress: 'en cours', pending: 'en attente' };

/** Une action, repliée : la phrase, son état, et le détail exact quand on l'ouvre. */
export function stepNode(step) {
  const name = el('span', { class: 'as-step-name' });
  const state = el('span', { class: 'as-step-state' });
  const node = el('details', { class: 'as-step' }, el('summary', {}, name, state));
  node.addEventListener('toggle', () => {
    if (node.open && node.childElementCount === 1) node.append(...callDetails(step.call, doing(step.call)));
  });
  return {
    node,
    render() {
      name.textContent = doing(step.call);
      state.textContent = step.call.declined ? 'pas fait' : STEP_STATE[step.call.status] || '';
      node.dataset.state = step.call.declined ? 'declined' : step.call.status;
    },
  };
}

export function planNode(plan) {
  return el('ul', { class: 'as-plan', 'aria-label': 'Mon plan' },
    ...plan.map(({ content, status }) => el('li', { 'data-state': status }, el('span', { text: content }),
      status === 'pending' ? null : el('span', { class: 'sr-only', text: ` (${STEP_STATE[status] || status})` }))));
}

/** La phrase de ce qu'il fait en ce moment ; vide quand il parle, qu'il attend la personne ou qu'il a fini. */
function doingNow(thread, seconds, now) {
  if (!thread.busy || isWaiting(thread)) return '';
  const step = lastExchange(thread) && runningStep(lastExchange(thread));
  if (step) return `${doing(step.call)}…`;
  return isSpeaking(thread, now) ? '' : preparing(thread.agent, seconds);
}

/** `call` : ce qui se dit à voix haute. */
export function createStage(mascot, call) {
  const now = el('span');
  const clock = el('span', { class: 'as-clock' });
  const face = el('div', { class: 'as-face' }, mascot, el('p', { class: 'as-doing' }, now, clock));

  const you = el('p', { class: 'as-you' });
  const chantier = el('p', { class: 'as-chantier' });
  const lines = el('div', { class: 'as-lines' });
  const plan = el('div');
  const remarks = el('div');
  const stepList = el('div', { class: 'as-step-list' });
  const stepCount = el('summary');
  const steps = el('details', { class: 'as-steps' }, stepCount, stepList);
  const cost = el('p', { class: 'as-cost', title: 'Les jetons mesurent la quantité de texte que l’assistant a lue et écrite.' });
  const hear = listenButton(call);
  const text = el('div', { class: 'as-text', tabindex: '0', role: 'region', 'aria-label': 'La réponse de l’assistant' },
    you, chantier, lines, plan, remarks, steps, cost, hear.button);
  const more = el('button', { type: 'button', class: 'btn as-more', hidden: true, text: 'Lire la suite',
    on: { click: () => text.scrollBy(0, text.clientHeight * 0.8) } });
  const sayIfItGoesOn = () => { more.hidden = text.scrollHeight - text.scrollTop - text.clientHeight < 24; };
  text.addEventListener('scroll', sayIfItGoesOn, { passive: true });
  const sizes = new ResizeObserver(sayIfItGoesOn);
  for (const node of [text, ...text.children]) sizes.observe(node);
  // Lu à voix haute par un lecteur d'écran : ce qu'il fait, puis la réponse entière, jamais ses morceaux.
  const spoken = el('p', { class: 'sr-only', role: 'status' });

  let current = null; // l'échange à l'écran
  let shown = []; // ses passages : { node, source }
  let known = new Map(); // ses actions, par identifiant

  function start(exchange) {
    current = exchange;
    shown = [];
    known = new Map();
    lines.replaceChildren();
    stepList.replaceChildren();
    steps.open = false;
    text.scrollTop = 0;
    you.textContent = exchange && exchange.text ? `Toi : ${exchange.text}` : '';
    chantier.textContent = exchange && exchange.chantier ? `Document : ${exchange.chantier}` : '';
  }

  /** Seul un passage qui a changé se redessine. */
  function renderLines(texts) {
    texts.forEach((source, rank) => {
      if (!shown[rank]) {
        shown[rank] = { node: el('div', { class: 'as-line' }), source: '' };
        lines.append(shown[rank].node);
      }
      if (shown[rank].source !== source) {
        shown[rank].source = source;
        markdownInto(shown[rank].node, source);
      }
    });
  }

  function renderSteps(list) {
    steps.hidden = !list.length;
    const failed = list.filter(hasFailed).length;
    stepCount.textContent = whatWasDone(list.length, failed);
    steps.dataset.failed = String(failed > 0);
    for (const step of list) {
      if (!known.has(step.id)) {
        known.set(step.id, stepNode(step));
        stepList.append(known.get(step.id).node);
      }
      known.get(step.id).render();
    }
  }

  return {
    face,
    text,
    more,
    spoken,
    /** Dessine le dernier échange. `texts` : ce qu'il a dit ; `at` : l'heure ; `lost` : on ne sait plus ce qu'il fait. */
    render(thread, { texts, seconds, at, lost }) {
      const exchange = lastExchange(thread);
      if (exchange !== current) start(exchange);
      const phrase = lost ? '' : doingNow(thread, seconds, at);
      now.textContent = phrase;
      clock.textContent = phrase && seconds >= 3 ? duration(seconds * 1000) : '';
      if (!exchange) return;
      renderLines(texts);
      renderSteps(doneSteps(exchange));
      fillWhenNew(plan, exchange.plan, () => (exchange.plan.length ? [planNode(exchange.plan)] : []));
      const end = thread.busy ? '' : stopped(exchange.stop);
      fillWhenNew(remarks, [remarksOf(exchange), exchange.gesture, end], () => [
        ...remarksOf(exchange).map(({ kind, text: said }) => el('p', { class: 'as-remark', 'data-kind': kind,
          text: kind === 'error' ? `Ça n’a pas marché : ${said}` : said })),
        ...(exchange.gesture ? [remarkWithLink(pilotGesture(exchange.gesture), 'Régler le pilote automatique', '#mandat')] : []),
        ...(end ? [el('p', { class: 'as-remark', text: end })] : [])]);
      cost.textContent = thread.busy ? '' : bill(exchange);
      hear.show(thread.busy ? null : exchange.voice);
      const aloud = phrase || (thread.busy ? '' : [...lines.children, ...remarks.children].map((said) => said.textContent).join(' '));
      if (aloud && spoken.textContent !== aloud) spoken.textContent = aloud;
    },
  };
}
