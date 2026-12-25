// Ce que l'assistant demande : le droit de faire une action, ou une décision. L'action se lit en entier avant la réponse.

import { answersTo } from '../tool_call.js';
import { callDetails } from '../tool_call_view.js';
import { el } from './dom.js';
import { askedFor, wants } from './phrases.js';

/** Une carte qui vient d'arriver n'écoute pas encore : le second clic d'un double clic tomberait sur elle. */
const ARM_MS = 700;
/** Ce qu'on voit toujours du détail, même sur un écran très bas : deux ou trois lignes. */
const LEAST_DETAIL_PX = 56;

/**
 * `inOwnWords(question)` : la personne préfère écrire sa réponse ; `onSettled()` : elle a répondu, et plus rien n'est demandé.
 */
export function createAsks({ session, inOwnWords, onSettled }) {
  const element = el('div', { class: 'as-asks' });
  let shown = '';

  /**
   * Une carte et ses boutons. `send` envoie la réponse ; un échec se dit sur la carte, qui reste ouverte. `turn` ne répond pas :
   * il change seulement ce que la page montre. `grants` : la réponse accorde ce que `details` décrit, elle attend donc que la
   * fin en soit passée à l'écran.
   */
  function card({ title, details = [], answers, more = 0 }) {
    let armed = false;
    let sent = false;
    let read = !details.length || !answers.some((answer) => answer.grants);
    const what = !details.length ? null : el('div', { class: 'as-ask-what', tabindex: '0', role: 'group', 'aria-label': 'Le détail', on: { scroll: look } }, ...details);
    const rest = el('p', { class: 'as-ask-rest', hidden: true });
    const result = el('p', { class: 'as-ask-result', role: 'status' });
    const buttons = answers.map(({ name, main, data, send, turn }) => el('button', {
      type: 'button', class: `btn${main ? ' pri' : ''}`, text: name, disabled: true, ...data,
      on: { click: (event) => { if (event.detail < 2) (turn || reply)(send); } },
    }));
    const node = el('section', { class: 'as-ask', tabindex: '-1', 'aria-label': title },
      el('h3', { class: 'as-ask-title', text: title }), what, rest,
      el('div', { class: 'as-ask-answers' }, ...buttons),
      more ? el('p', { class: 'as-ask-more', text: `Ensuite, j’ai ${more} autre${more > 1 ? 's' : ''} demande${more > 1 ? 's' : ''}.` }) : null,
      result);

    function refresh() {
      buttons.forEach((button, rank) => { button.disabled = !armed || sent || (Boolean(answers[rank].grants) && !read); });
      rest.hidden = read;
    }

    /** Ce qu'il faut à la carte pour tout montrer : son titre, ses boutons, et quelques lignes de son détail (qui, lui, défile). */
    function leastHeight() {
      const end = Math.max(...[...node.children].map((part) => part.offsetTop + part.offsetHeight));
      return Math.ceil(end - node.offsetTop + parseFloat(getComputedStyle(node).paddingBottom) - what.offsetHeight + Math.min(what.scrollHeight, LEAST_DETAIL_PX));
    }

    /** La fin du détail est-elle passée à l'écran ? Une fois lue, elle le reste. */
    function look() {
      if (!node.offsetHeight) return; // la page n'est pas affichée
      element.style.minHeight = `${leastHeight()}px`;
      if (read || !what.clientHeight) return;
      read = what.scrollTop + what.clientHeight >= what.scrollHeight - 8;
      const lines = what.innerText.trimEnd().split('\n').length;
      rest.textContent = `C’est long${lines > 1 ? ` (${lines} lignes)` : ''} : descends jusqu’au bout pour pouvoir accepter.`;
      refresh();
    }

    async function reply(send) {
      node.focus({ preventScroll: true }); // le bouton va se griser : au clavier, on ne se retrouve pas nulle part
      sent = true;
      refresh();
      try { await send(); } catch (error) {
        sent = false;
        refresh();
        result.textContent = `Ta réponse n’est pas partie : ${error.message}`;
      }
    }

    if (what) new ResizeObserver(look).observe(what);
    setTimeout(() => { armed = true; refresh(); }, ARM_MS);
    return node;
  }

  function permissionCard({ id, call, options }, more) {
    const title = wants(call);
    const answers = answersTo(options, { plain: true }).map(({ decision, name }) => ({
      name, main: decision === 'allow_once', grants: decision !== 'reject', data: { 'data-decision': decision },
      send: () => session.chat.chatPermission(id, decision),
    }));
    return card({ title, details: callDetails(call, title), answers, more });
  }

  function questionCard(question, more) {
    const decide = (option) => () => session.answer(option, question);
    const answers = (question.options || []).map((option) => ({
      name: option, main: option === question.recommended,
      ...(question.reserved ? { turn: () => show(confirmCard(question, option, decide(option), more)) } : { send: decide(option) }),
    }));
    answers.push({ name: 'Répondre avec mes mots', turn: () => inOwnWords(question) });
    return card({ title: question.text, details: askedFor(question).map((text) => el('p', { text })), answers, more });
  }

  /** Une décision qui engage (fusion, publication, dépense…) se confirme : on relit ce qu'on a choisi. */
  function confirmCard(question, option, send, more) {
    return card({
      title: `Tu confirmes : « ${option} » ?`, details: [el('p', { text: question.text })],
      answers: [{ name: 'Oui, je confirme', main: true, send }, { name: 'Revenir', turn: () => show(questionCard(question, more)) }],
    });
  }

  function show(...nodes) {
    element.style.minHeight = '';
    element.replaceChildren(...nodes);
    nodes[0]?.scrollIntoView({ block: 'nearest' });
  }

  return {
    element,
    /** Montre la première demande ; `mayFocus()` dit si elle peut prendre le focus sans couper la personne. */
    render({ permissions, questions }, mayFocus) {
      const more = permissions.length + questions.length - 1;
      const [asked] = [...permissions, ...questions];
      const key = asked ? `${asked.key} ${more}` : '';
      if (key === shown) return;
      shown = key;
      const held = element.contains(document.activeElement);
      if (!asked) {
        show();
        if (held) onSettled();
        return;
      }
      show(permissions.length ? permissionCard(asked, more) : questionCard(asked, more));
      if (held || mayFocus()) element.firstElementChild.focus({ preventScroll: true });
    },
  };
}
