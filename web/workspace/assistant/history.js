// « Notre échange » : toute la conversation, à relire et à copier.

import { markdownInto } from '../markdown.js';
import { el, sheet } from './dom.js';
import { bill, stopped } from './phrases.js';
import { planNode, stepNode } from './stage.js';
import { passages, remarksOf, stepsOf } from './thread.js';

function exchangeNode(exchange) {
  const said = passages(exchange).map((source) => {
    const node = el('div', { class: 'as-line' });
    markdownInto(node, source);
    return node;
  });
  const steps = stepsOf(exchange).map((step) => {
    const { node, render } = stepNode(step);
    render();
    return node;
  });
  const cost = bill(exchange);
  const end = stopped(exchange.stop);
  return el('article', { class: 'as-past' },
    exchange.text ? el('p', { class: 'as-you', text: `Toi : ${exchange.text}` }) : null,
    exchange.sent ? el('p', { class: 'as-remark as-sent tech-only', text: `Consigne envoyée : ${exchange.sent}` }) : null,
    exchange.chantier ? el('p', { class: 'as-chantier', text: `Document : ${exchange.chantier}` }) : null,
    ...said,
    exchange.plan.length ? planNode(exchange.plan) : null,
    ...remarksOf(exchange).map(({ kind, text }) => el('p', { class: 'as-remark', 'data-kind': kind, text })),
    end ? el('p', { class: 'as-remark', text: end }) : null,
    ...steps,
    cost ? el('p', { class: 'as-cost', text: cost }) : null);
}

export function createHistory({ session }) {
  const history = sheet({
    title: 'Notre échange',
    name: 'history',
    fill: () => {
      const { cut, exchanges } = session.state.thread;
      return [
        ...(cut ? [el('p', { class: 'as-remark', text: 'Notre échange est très long : son début n’est plus affiché.' })] : []),
        ...exchanges.map(exchangeNode),
      ];
    },
  });
  return {
    element: history.element,
    async open() {
      await history.open();
      history.body.lastElementChild?.scrollIntoView({ block: 'end' });
    },
  };
}
