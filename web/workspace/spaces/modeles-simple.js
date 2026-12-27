// Réglages, Modèles : ce que tout le monde voit. Qui répond, puis les modèles de l'ordinateur qu'on peut autoriser.
// Le détail (registre, niveaux, ordre, plafonds) reste dans `modeles-autorises.js`, avec les détails techniques.

import { modelName, nobodyHere } from '../assistant/phrases.js';
import { FEW, autorisations, isAuthorized, localModels, searchOnly, splitLocals } from './modeles-logic.js';
import { runGesture } from './pilotage.js';

/** L'alias d'une consigne laissée aux agents : ce n'est pas un assistant. */
const LATER = 'kanban';

function el(tag, className, text, attrs) {
  const node = document.createElement(tag);
  node.className = className;
  if (text != null) node.textContent = text;
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
  return node;
}

function button(label, run, attrs, className = 'btn') {
  const node = el('button', className, label, { type: 'button', ...attrs });
  node.addEventListener('click', () => run(node));
  return node;
}

function say(state) {
  const host = state.hosts.find((h) => h.selected && h.alias !== LATER);
  if (state.fallback) return null;
  if (!host) return 'Ton assistant : les agents du projet, qui répondront plus tard.';
  const chosen = state.model && state.model !== 'default' ? ` · ${modelName(state.model)}` : '';
  return `Ton assistant : ${host.display_name}${chosen}${host.available ? '' : ' (pas prêt)'}`;
}

/** « Ton assistant : Claude Code » et le bouton qui mène au choix de la page Assistant. Aucun programme n'est lancé. */
export function assistantCard(ctx) {
  const card = el('section', 'ma-card ma-assistant', null, { 'data-role': 'assistant', 'aria-label': 'Ton assistant' });
  ctx.api.chatHosts({ quick: true }).then((state) => {
    if (ctx.signal.aborted) return;
    const line = say(state);
    card.replaceChildren(...(line
      ? [el('p', 'ma-who', line), button('Changer d’assistant ou de modèle', () => ctx.goto('assistant', { choix: 1 })),
        el('p', 'ma-note', 'Un modèle est le cerveau de l’assistant : plus il est puissant, plus il consomme. '
          + 'Ton assistant répond avec ton propre compte, Grimoire est gratuit.')]
      : [el('div', 'ma-who', 'Je n’ai personne pour te répondre ici.'), el('p', 'ma-note', nobodyHere([])),
        button('Voir avec l’assistant', () => ctx.goto('assistant'), {}, 'btn pri')]));
  }).catch(() => card.replaceChildren(el('p', 'ma-note', 'Impossible de savoir quel assistant répond ici.')));
  return card;
}

/** La ligne d'un modèle : son nom, et le geste possible. `act(model, on)` écrit ; `badge` dit pourquoi il dort. */
function row(model, usages, act, badge) {
  const item = el('li', 'ma-row', null, { 'data-role': 'local', 'data-key': model.key });
  item.append(el('span', 'ma-row-name', model.label));
  if (searchOnly(model.label)) {
    item.classList.add('tech-only'); // aucun choix à faire
    item.append(el('span', 'ma-sub', 'Sert à chercher dans la mémoire, pas à discuter.'));
  } else if (isAuthorized(usages, model.key)) {
    item.append(el('span', 'ma-sub', 'Autorisé'), button('Retirer', () => act(model, false), { 'aria-label': `Retirer ${model.label}` }, 'btn ghost'));
  } else if (model.state !== 'disponible') item.append(badge(model));
  else item.append(button('Autoriser', () => act(model, true), { 'aria-label': `Autoriser ${model.label}` }));
  return item;
}

/**
 * « Modèles gratuits sur ton ordinateur » : `null` quand il n'en a aucun. Ceux qui servent d'abord ; les autres se
 * déplient dès qu'ils sont nombreux. Autoriser écrit la même route, avec la même clé de contrôle, une fois par usage.
 */
export function localSection(ctx, view, { draw, target, badge }) {
  const models = localModels(view.inventory.models);
  if (!models.length) return null;
  const section = el('section', 'ma-card', null, { 'data-role': 'locals', 'aria-label': 'Modèles gratuits sur ton ordinateur' });
  const status = el('p', 'ma-note', '', { role: 'status', 'aria-live': 'polite', 'data-role': 'local-status' });
  const act = async (model, on) => {
    const writes = autorisations(view.usages, model.key, on);
    const verb = on ? 'Autoriser' : 'Retirer';
    const lines = [
      target,
      on ? `Grimoire pourra se servir de ${model.label} pour : ${view.usages.map((u) => u.label.toLowerCase()).join(', ')}.`
        : `Grimoire ne se servira plus de ${model.label}.`,
      'Rien ne sort de ta machine.',
    ];
    try {
      const next = await runGesture({ title: `${verb} ${model.label}`, lines, confirmLabel: verb }, async (answer) => {
        let last = view;
        for (const write of writes) last = await ctx.api.directUseWrite(write.usage, write.models, answer.key);
        return last;
      });
      if (next && !ctx.signal.aborted) draw(next);
    } catch (error) {
      status.textContent = `Refusé : ${error.message}`;
    }
  };
  const list = (some) => {
    const node = el('ul', 'ma-rows');
    node.append(...some.map((model) => row(model, view.usages, act, badge)));
    return node;
  };
  const { allowed, others, count } = splitLocals(models, view.usages);
  const fold = el('details', 'ma-others', null, { 'data-role': 'local-others' });
  fold.open = count <= FEW;
  fold.append(el('summary', '', count > 1 ? `Voir les ${count} modèles` : 'Voir le modèle'), list(others));
  section.append(
    el('h3', '', 'Modèles gratuits sur ton ordinateur'),
    el('p', 'ma-note', 'Rien à payer, et rien ne sort de ta machine. Tu peux t’en passer : Grimoire ne s’en sert que si tu les autorises.'),
    ...(allowed.length ? [list(allowed)] : []), ...(others.length ? [fold] : []), status,
  );
  return section;
}
