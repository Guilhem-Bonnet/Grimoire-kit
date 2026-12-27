// Ce que l'assistant demande : le droit de faire une action, ou une décision. L'action se lit en entier avant la réponse.

import { answersTo } from '../tool_call.js';
import { callDetails } from '../tool_call_view.js';
import { el, listenButton } from './dom.js';
import { askedFor, isNamed, wants } from './phrases.js';
import { risksOf } from './risk.js';
import { firstAsk } from './thread.js';

/**
 * Une carte qui vient d'arriver n'écoute pas encore : le second clic d'un double clic tomberait sur elle. Rien ne le montre, un
 * bouton gris qui s'allume ferait croire qu'il ne marche pas.
 */
const ARM_MS = 700;
/** Une demande dont rien ne dit ce qu'elle fera : on ne peut que la refuser. */
const UNKNOWN = {
  title: 'Je voudrais agir, mais ma demande ne dit pas ce que je ferais.',
  advice: 'Sans ça, tu ne peux pas accepter. Refuse, puis demande-moi de préciser.',
};

/**
 * `call` : ce qui se dit à voix haute ; `inOwnWords(question)` : la personne préfère écrire sa réponse ; `onSettled()` : elle a
 * répondu, et plus rien n'est demandé.
 */
export function createAsks({ session, call, inOwnWords, onSettled }) {
  const element = el('div', { class: 'as-asks' });
  const said = el('p', { class: 'sr-only', role: 'status' }); // la demande qui arrive sans prendre le focus
  const hear = listenButton(call);
  let waiting = { permissions: [], questions: [] };
  let shown = '';

  /**
   * Une carte et ses boutons. `send` envoie la réponse ; un échec se dit sur la carte, qui reste ouverte. `turn` ne répond pas :
   * il change seulement ce que la page montre. `grants` : la réponse accorde ce que `details` décrit, elle attend donc que la
   * fin en soit passée à l'écran. `lasting` : elle engage plus que cette fois-ci, elle se tient à l'écart des autres.
   */
  function card({ title, details = [], answers, more = 0 }) {
    let armed = false;
    let sent = false;
    let read = !details.length || !answers.some((answer) => answer.grants);
    const end = el('i', { class: 'as-ask-end' });
    const what = !details.length ? null : el('div', { class: 'as-ask-what', tabindex: '0', role: 'group', 'aria-label': 'Le détail' }, ...details, end);
    const rest = el('p', { class: 'as-ask-rest', hidden: true });
    const result = el('p', { class: 'as-ask-result', role: 'status' });
    const buttons = answers.map(({ name, main, lasting, data, send, turn }) => el('button', {
      type: 'button', class: lasting ? 'as-link' : `btn${main ? ' pri' : ''}`, text: name, 'aria-disabled': 'true', ...data,
      on: { click: (event) => { if (armed && event.detail < 2) (turn || reply)(send); } },
    }));
    const [apart, usual] = [true, false].map((wanted) => buttons.filter((_, rank) => Boolean(answers[rank].lasting) === wanted));
    const node = el('section', { class: 'as-ask', tabindex: '-1', 'aria-label': title },
      el('div', { class: 'as-ask-top' }, el('h3', { class: 'as-ask-title', text: title })), what, rest,
      el('div', { class: 'as-ask-answers' }, ...usual),
      apart.length ? el('div', { class: 'as-ask-lasting' }, ...apart) : null,
      more ? el('p', { class: 'as-ask-more', text: `Ensuite, j’ai ${more} autre${more > 1 ? 's' : ''} demande${more > 1 ? 's' : ''}.` }) : null,
      result);

    function refresh() {
      buttons.forEach((button, rank) => {
        button.disabled = sent || (Boolean(answers[rank].grants) && !read);
        button.setAttribute('aria-disabled', String(!armed || button.disabled));
      });
      rest.hidden = read || !rest.textContent;
    }

    /** La fin du détail est passée à l'écran, qu'il ait fallu faire défiler le détail ou la page : il est lu, et le reste. */
    const reading = new IntersectionObserver((sights) => {
      read = sights.some((sight) => sight.isIntersecting);
      if (read) reading.disconnect();
      else if (what.scrollHeight > what.clientHeight) {
        const lines = [...what.querySelectorAll('pre')].flatMap((box) => box.innerText.trimEnd().split('\n')).length;
        rest.textContent = `C’est long${lines > 1 ? ` (${lines} lignes)` : ''} : descends jusqu’au bout pour pouvoir accepter.`;
      }
      refresh();
    });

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

    refresh();
    if (!read) reading.observe(end);
    setTimeout(() => { armed = true; refresh(); }, ARM_MS);
    return node;
  }

  function permissionCard({ id, call, options }, more) {
    const title = wants(call);
    const details = callDetails(call, title);
    const choices = answersTo(options);
    const answers = choices.map(({ decision, name }) => ({
      name, main: decision === 'allow_once', grants: decision.startsWith('allow'), data: { 'data-decision': decision },
      lasting: decision === 'allow_always' && choices.some((other) => other.decision === 'allow_once'),
      send: () => session.chat.chatPermission(id, decision),
    }));
    const told = isNamed(call) || details.some((part) => part.dataset.role !== 'places'); // un fichier seul ne dit pas ce qu'il subit
    const risks = risksOf(call);
    // Juste après ses mots, avant la commande : si les deux se contredisent, cela se voit.
    if (risks.length) details.splice(details[0]?.dataset.role === 'title' ? 1 : 0, 0, el('p', { 'data-role': 'warning', text: risks.join(' ') }));
    if (told) return card({ title, details, answers, more });
    return card({ title: UNKNOWN.title, details: [el('p', { text: UNKNOWN.advice }), ...details], answers: answers.filter((answer) => !answer.grants), more });
  }

  function questionCard(question, more) {
    const decide = (option) => () => session.answer(option, question);
    const answers = (question.options || []).map((option) => ({
      name: option, main: option === question.recommended,
      ...(question.reserved ? { turn: () => confirm(question, option, decide(option)) } : { send: decide(option) }),
    }));
    answers.push({ name: 'Répondre avec mes mots', turn: () => inOwnWords(question) });
    return card({ title: question.text, details: askedFor(question).map((text) => el('p', { text })), answers, more });
  }

  /** Une décision qui engage (fusion, publication, dépense…) se confirme : on relit la question et sa réponse, bouton ou mots. */
  function confirm(question, answer, send) {
    show(card({
      title: 'Tu confirmes ta réponse ?', details: [question.text, `« ${answer} »`].map((text) => el('p', { text })),
      answers: [{ name: 'Oui, je confirme', main: true, send }, { name: 'Revenir', turn: () => show(firstCard()) }],
    }));
    element.firstElementChild.focus({ preventScroll: true });
  }

  /** La première demande, et combien d'autres suivent. */
  function first() {
    return { asked: firstAsk(waiting), more: waiting.permissions.length + waiting.questions.length - 1 };
  }

  function firstCard() {
    const { asked, more } = first();
    const node = waiting.permissions.length ? permissionCard(asked, more) : questionCard(asked, more);
    node.querySelector('.as-ask-top').append(hear.button);
    return node;
  }

  function show(...nodes) {
    element.replaceChildren(...nodes);
    nodes[0]?.scrollIntoView({ block: 'nearest' });
  }

  return {
    element,
    said,
    confirm,
    /** Montre la première demande ; `mayFocus()` dit si elle peut prendre le focus sans couper la personne. */
    render({ permissions, questions }, mayFocus) {
      waiting = { permissions, questions };
      const { asked, more } = first();
      hear.show(asked && asked.voice); // l'annonce arrive juste après la demande
      const key = asked ? `${asked.key} ${more}` : '';
      if (key === shown) return;
      shown = key;
      const held = element.contains(document.activeElement);
      said.textContent = '';
      if (!asked) {
        show();
        if (held) onSettled();
        return;
      }
      const node = firstCard();
      show(node);
      if (held || mayFocus()) node.focus({ preventScroll: true });
      else said.textContent = node.getAttribute('aria-label');
    },
  };
}
