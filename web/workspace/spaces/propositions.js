// Les propositions d'un projet : une phrase chacune, puis accepter ou refuser. Quand rien ne se fait en un clic
// (`accept_blocker`), l'assistant regarde avec la personne.
//
// API : `proposalAction(slug, 'accept' | 'reject', project)`.

import { el } from '../assistant/dom.js';
import { actionStatus } from '../shell.js';
import { askAssistant } from './mise-a-jour.js';
import { citedFile, proposalFacts, proposalRequest } from './propositions-logic.js';
import { runInline } from './sur-place.js';

const button = (label, run, className = 'btn') => el('button', { type: 'button', class: className, text: label, on: { click: run } });

function proposalRow(ctx, proposal, { slug, onChanged }) {
  const { accept_blocker: blocked } = proposal;
  const cited = citedFile(proposal);
  const status = actionStatus();
  const decide = (action, waiting) => ({ currentTarget }) => {
    const others = [...currentTarget.parentElement.children].filter((other) => other !== currentTarget);
    return runInline(currentTarget, waiting, status, async () => {
      const result = await ctx.api.proposalAction(proposal.slug, action, slug);
      if (!result?.ok) throw new Error(result?.error || 'motif non communiqué');
      if (result.to_do) sayWhatIsLeft(result.to_do);
      else onChanged();
    }, others);
  };
  /** C'est fait, mais une suite revient à la personne : la ligne la garde jusqu'à ce qu'elle l'ait lue. */
  const sayWhatIsLeft = (text) => {
    const read = button('Compris', onChanged);
    row.replaceChildren(el('p', { class: 'pl-prop-facts', role: 'status', text: `C’est fait. ${text}` }), el('div', { class: 'pl-prop-actions' }, read));
    read.focus();
  };
  const row = el('div', { class: 'pl-prop-row', 'data-proposal': proposal.slug },
    el('b', { class: 'pl-prop-name', text: proposal.title }),
    el('p', { class: 'pl-prop-facts', text: proposal.what }),
    el('p', { class: 'pl-prop-facts tech-only', text: proposalFacts(proposal) }),
    el('div', { class: 'pl-prop-actions' },
      !blocked && button('Accepter', decide('accept', 'Acceptation…'), 'btn pri'),
      blocked && !ctx.host.readOnly && askAssistant(ctx, proposalRequest(proposal)),
      button(blocked ? 'Ignorer' : 'Refuser', decide('reject', 'Un instant…')),
      cited && button('Ouvrir le fichier', () => ctx.goto('source', cited))),
    status);
  return row;
}

/** La section, cachée quand rien n'attend. `slug` : le projet de la fiche, pas celui que le cockpit sert. */
export function proposalsSection(ctx, payload, options) {
  const waiting = (payload?.proposals || []).filter((p) => p.status === 'pending');
  if (!waiting.length) return el('div', { class: 'pl-section', hidden: true });
  return el('div', { class: 'pl-section' }, el('h3', { text: 'Propositions' }),
    el('div', { class: 'pl-props' }, ...waiting.map((proposal) => proposalRow(ctx, proposal, options))));
}
