// « Qui répond ? » : l'assistant, son modèle et son effort. Le choix vaut dès le prochain message et la conversation continue.
// Regarder la page ne lance aucun programme : les assistants installés ne sont essayés qu'en ouvrant ce choix.

import { el, sheet } from './dom.js';
import { limitNotice, modelName, voiceStage } from './phrases.js';
import { limitsOf } from './thread.js';

const PAID_BY = { quota: 'Compris dans ton abonnement.', api: 'Payé à l’usage, avec ta clé.' };
const EFFORTS = { '': 'Par défaut', low: 'Rapide', medium: 'Normal', high: 'Poussé', xhigh: 'Très poussé', max: 'Maximum' };
/** Sans assistant à qui parler, un message part en consigne : ce n'est pas un assistant de plus. */
const LATER = 'kanban';

/**
 * `state` : ce que le serveur dit des assistants de cette machine, ou `null` tant qu'il ne l'a pas dit. `voice()` : ce qu'il
 * dit de la voix ; `onVoice()` : la personne veut la régler.
 */
export function createWho({ session, onChange, voice, onVoice }) {
  const { chat } = session;
  let state = null;
  let problem = '';
  let checking = false; // les assistants installés sont en train d'être essayés

  const label = el('span', { text: 'Je cherche qui peut répondre…' });
  const pill = el('button', { type: 'button', class: 'as-who chip-pick', 'aria-haspopup': 'dialog', on: { click: open } },
    el('i', { 'aria-hidden': 'true' }), label, el('span', { class: 'chevron', 'aria-hidden': 'true' }));
  const choice = sheet({ title: 'Qui répond ?', name: 'choice', fill: () => (state ? content() : [el('p', { text: problem || 'Un instant…' })]) });

  const chosen = () => state && state.hosts.find((host) => host.selected && host.alias !== LATER);
  const chosenModel = () => state.models.find((model) => model.id === state.model) || state.models[0];

  /** Qui paie : un abonnement épuisé ne comprend plus rien, quoi que l'assistant ait annoncé au démarrage. */
  function whoPays() {
    const limits = limitsOf(session.state.thread);
    return (limits && limits.overage && limitNotice(limits)) || PAID_BY[state.paid_by] || '';
  }

  /** Lit ou change le choix, puis redessine tout ce qui en dépend. */
  async function settle(request) {
    checking = true;
    try {
      state = await request;
      problem = '';
    } catch (error) { problem = error.message; }
    checking = false;
    if (choice.isOpen()) await choice.refill();
    onChange();
  }

  /** Montre ce qu'on sait déjà, puis essaie les assistants installés : la liste se complète. */
  async function open() {
    const tried = settle(chat.chatHosts());
    await choice.open();
    await tried;
  }

  function option({ key, name, note, title, selected, disabled, pick }) {
    return el('button', { type: 'button', class: 'as-option', 'data-key': key, title, 'aria-pressed': String(Boolean(selected)), disabled, on: { click: pick } },
      el('strong', { text: name }), note ? el('span', { text: note }) : null);
  }

  function hostOption(host) {
    const later = host.alias === LATER;
    return option({
      key: `host ${host.alias}`,
      name: later ? 'Laisser un message' : host.display_name,
      note: later ? 'Personne ne te répond tout de suite : les agents qui travaillent déjà sur le projet le liront, et leur réponse s’affichera ici.' : '',
      title: later ? null : host.note || null, // des détails d'installation : au survol
      selected: host.selected,
      disabled: session.state.thread.busy,
      pick: () => settle(chat.chatHost(host.alias)),
    });
  }

  function modelPart() {
    const model = chosenModel();
    if (!model) return [];
    const pick = (id, effort) => () => settle(chat.chatModel(id, effort));
    return [
      el('h3', { text: 'Avec quel modèle ?' }),
      el('div', { class: 'as-options' }, ...state.models.map(({ id, name, description }) => option({
        key: `model ${id}`, name: id === 'default' ? 'Par défaut' : name, note: description, selected: id === model.id, pick: pick(id, ''),
      }))),
      ...(model.efforts.length ? [
        el('h3', { text: 'Combien il réfléchit' }),
        el('div', { class: 'seg', role: 'group', 'aria-label': 'Combien il réfléchit' }, ...['', ...model.efforts].map((effort) => el('button', {
          type: 'button', 'data-key': `effort ${effort}`, 'aria-pressed': String(effort === state.effort), text: EFFORTS[effort] || effort,
          on: { click: pick(model.id, effort) },
        }))),
      ] : []),
    ];
  }

  /** La voix se règle dans sa propre fenêtre ; ici, où elle en est. */
  function voicePart() {
    if (!voice()) return [];
    const isOn = voiceStage(voice()).stage === 'on';
    const settings = el('button', { type: 'button', class: 'as-link', text: isOn ? 'Régler la voix' : 'Activer la voix', on: { click: () => { choice.close(); onVoice(); } } });
    return [el('h3', { text: 'Voix' }), el('p', { class: 'as-voice' }, isOn ? 'Tu peux me parler à voix haute. ' : 'Tu peux aussi me parler, comme au téléphone. ', settings)];
  }

  function content() {
    const here = state.hosts.filter((host) => host.available);
    const missing = state.hosts.filter((host) => !host.available);
    return [
      problem ? el('p', { class: 'as-remark', 'data-kind': 'error', text: `Ça n’a pas marché : ${problem}` }) : null,
      checking ? el('p', { class: 'as-remark', role: 'status', text: 'J’essaie ceux qui sont installés ici…' }) : null,
      session.state.thread.busy ? el('p', { class: 'as-remark', text: 'Une réponse est en cours : attends sa fin ou arrête-la pour changer d’assistant.' }) : null,
      el('div', { class: 'as-options' }, ...here.map(hostOption)),
      whoPays() ? el('p', { class: 'as-paid', text: whoPays() }) : null,
      ...modelPart(),
      ...voicePart(),
      missing.length ? el('details', { class: 'as-missing' },
        el('summary', { text: `Autres assistants à installer (${missing.length})` }),
        el('ul', {}, ...missing.map((host) => el('li', {}, el('strong', { text: host.display_name }), ` ${host.reason}`)))) : null,
    ].filter(Boolean);
  }

  /** À la place de la conversation quand personne ne peut répondre : un bouton par assistant trouvé sur la machine. */
  function absent() {
    const offers = state.offers.map(({ alias, display_name: name }) => el('button', {
      type: 'button', class: 'btn pri', text: `Parler avec ${name}`, on: { click: () => settle(chat.chatHost(alias)) },
    }));
    return [
      ...offers,
      el('button', { type: 'button', class: 'btn', text: checking ? 'J’essaie…' : 'Réessayer', disabled: checking, on: { click: retry } }),
      el('button', { type: 'button', class: 'as-link', text: 'Pourquoi ?', on: { click: open } }),
    ];
  }

  /** Oublie ce qu'on savait et réessaie tout : la personne vient peut-être d'installer un assistant. */
  function retry() {
    const tried = settle(chat.chatHosts({ fresh: true }));
    onChange();
    return tried;
  }

  return {
    pill,
    element: choice.element,
    /** Ce qu'on sait sans rien lancer. */
    glance: () => settle(chat.chatHosts({ quick: true })),
    absent,
    /** Le nom des assistants trouvés sur la machine, à défaut de ceux du projet. */
    found: () => (state ? state.offers.map((offer) => offer.display_name) : []),
    /** De quoi `absent()` dépend. */
    absence: () => (state ? [state.offers, checking] : null),
    /** Personne ne peut répondre : aucun assistant du projet ne marche, et la personne n'a rien choisi. */
    isMissing: () => Boolean(state && state.fallback),
    render(thread) {
      const host = chosen();
      const model = state && chosenModel();
      const name = model ? modelName(model.model) || model.name : modelName((state && state.model) || (thread.agent === 'ready' ? thread.model : ''));
      if (host && !host.available) label.textContent = `${host.display_name} n’est pas prêt`;
      else if (host) label.textContent = [host.display_name, name].filter(Boolean).join(' · ');
      else if (state) label.textContent = state.fallback ? 'Personne pour répondre' : 'Réponse plus tard';
      else if (problem) label.textContent = 'Qui répond ?';
      pill.dataset.state = host && host.available ? 'ready' : 'none';
    },
  };
}
