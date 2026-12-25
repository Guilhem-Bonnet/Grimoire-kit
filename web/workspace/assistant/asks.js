// Ce que l'assistant demande : le droit de faire une action, ou une décision. L'action s'affiche en entier avant la réponse.

import { api } from '../api.js';
import { answersTo } from '../tool_call.js';
import { callDetails } from '../tool_call_view.js';
import { el, listenButton } from './dom.js';
import { wants } from './phrases.js';
import { firstAsk } from './thread.js';

/** `inOwnWords(question)` : la personne préfère écrire sa réponse ; `call` : ce qui se dit à voix haute. */
export function createAsks({ inOwnWords, call }) {
  const element = el('div', { class: 'as-asks' });
  const hear = listenButton(call);
  let shown = '';

  /** Une carte et ses boutons ; `send` part au clic, et un échec se dit sur la carte, qui reste ouverte. */
  function card(title, details, answers, more) {
    const result = el('p', { class: 'as-ask-result', role: 'status' });
    const buttons = answers.map(({ name, main, send, data }) => el('button', {
      type: 'button', class: `btn${main ? ' pri' : ''}`, text: name, ...data,
      on: {
        async click() {
          for (const button of buttons) button.disabled = true;
          try { await send(); } catch (error) {
            for (const button of buttons) button.disabled = false;
            result.textContent = `Ta réponse n’est pas partie : ${error.message}`;
          }
        },
      },
    }));
    return el('section', { class: 'as-ask', tabindex: '-1', 'aria-label': title },
      el('div', { class: 'as-ask-top' }, el('h3', { class: 'as-ask-title', text: title }), hear.button),
      details.length ? el('div', { class: 'as-ask-what' }, ...details) : null,
      el('div', { class: 'as-ask-answers' }, ...buttons),
      more ? el('p', { class: 'as-ask-more', text: `Ensuite, j’ai ${more} autre${more > 1 ? 's' : ''} demande${more > 1 ? 's' : ''}.` }) : null,
      result);
  }

  function permissionCard({ id, call, options }, more) {
    const answers = answersTo(options).map(({ decision, name }) => ({
      name, main: decision === 'allow_once', data: { 'data-decision': decision }, send: () => api.chatPermission(id, decision),
    }));
    return card(wants(call), callDetails(call), answers, more);
  }

  function questionCard(question, more) {
    const target = { task_id: question.task_id, question_id: question.question_id };
    // Réservée à l'humain (mot de passe, fusion, publication) : ses options se lisent, aucune ne part d'un clic.
    const options = question.options || [];
    const reserved = question.reserved !== false; // au moindre doute, aucun bouton
    const answers = (reserved ? [] : options).map((option) => ({
      name: option, main: option === question.recommended, send: () => api.chatSend(option, target),
    }));
    answers.push({ name: 'Répondre avec mes mots', send: async () => { shown = ''; inOwnWords(question); } });
    const details = [question.kept, reserved && options.length && `Choix proposés : ${options.join(', ')}`];
    return card(question.text, details.filter(Boolean).map((text) => el('p', { text })), answers, more);
  }

  return {
    element,
    /** Montre la première demande ; `mayFocus()` dit si elle peut prendre le focus sans couper la personne. */
    render(thread, mayFocus) {
      const { permissions, questions } = thread;
      const more = permissions.length + questions.length - 1;
      const asked = firstAsk(thread);
      hear.show(asked && asked.voice); // l'annonce arrive juste après la demande
      const key = asked ? `${asked.id} ${more}` : '';
      if (key === shown) return;
      shown = key;
      element.replaceChildren(...(asked ? [permissions.length ? permissionCard(asked, more) : questionCard(asked, more)] : []));
      if (asked && mayFocus()) element.firstElementChild.focus({ preventScroll: true });
    },
  };
}
