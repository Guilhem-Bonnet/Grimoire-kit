// Les briques de la page « Assistant » : un élément, un morceau de page qui ne se redessine que s'il change, une fenêtre.

/** Un élément : `text` est son texte, `on` ses écouteurs, le reste est attribut. Ce qui est `false` ou nul est omis. */
export function el(tag, { text, on = {}, ...attributes } = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value != null && value !== false) node.setAttribute(name, value === true ? '' : value);
  }
  if (text != null) node.textContent = text;
  for (const [event, handler] of Object.entries(on)) node.addEventListener(event, handler);
  node.append(...children.filter((child) => child != null && child !== false));
  return node;
}

/**
 * Remplit `node` avec les éléments de `make()`, seulement si `facts` a changé : redessiner ferait perdre le focus et le texte
 * sélectionné.
 */
export function fillWhenNew(node, facts, make) {
  const key = JSON.stringify(facts);
  if (node.dataset.facts === key) return;
  node.dataset.facts = key;
  node.replaceChildren(...make());
}

/** Une remarque de l'assistant, et la page où la suite se passe. */
export const remarkWithLink = (text, link, href) => el('p', { class: 'as-remark' }, `${text} `, el('a', { class: 'as-link', href, text: link }));

/** Une commande à copier : la personne la lance elle-même, la page n'exécute rien. */
export function commandLine(command) {
  const said = el('p', { class: 'as-voice', role: 'status' });
  const copy = el('button', { type: 'button', class: 'btn', text: 'Copier', on: { click: async () => {
    try {
      await navigator.clipboard.writeText(command);
      said.textContent = 'Copiée : colle-la dans un terminal.';
    } catch { said.textContent = 'Le navigateur refuse la copie : sélectionne la commande à la main.'; }
  } } });
  return el('div', {}, el('div', { class: 'as-command' }, el('code', { text: command }), copy), said);
}

/** « Écouter » : dit un message à voix haute ; le même bouton l'arrête, dès que la voix se prépare. `call` : voir `call.js`. */
export function listenButton(call) {
  let message = null;
  const button = el('button', { type: 'button', class: 'btn as-listen', hidden: true, on: { click: () => call.listen(message) } });
  return {
    button,
    /** `next` : ce que l'assistant en dirait, s'il l'a préparé. */
    show(next) {
      message = call.sayable(next);
      button.hidden = !message;
      if (!message || message.id !== call.asked()) button.textContent = 'Écouter';
      else button.textContent = call.reading() ? 'Couper le son' : 'Un instant…';
    },
  };
}

/**
 * Une fenêtre par-dessus la page : le navigateur garde le focus dedans, Échap et un clic à côté la ferment.
 * `fill()` rend son contenu à chaque ouverture ; un élément marqué `data-key` garde le focus quand le contenu change.
 */
export function sheet({ title, name, fill }) {
  const body = el('div', { class: 'as-sheet-body' });
  const close = () => dialog.close();
  const heading = el('h2', { class: 'as-sheet-title', id: `as-${name}-title`, text: title });
  const dialog = el('dialog', { class: `as-sheet as-${name}`, 'aria-labelledby': heading.id },
    el('div', { class: 'as-sheet-in' },
      el('header', { class: 'as-sheet-top' }, heading, el('button', { type: 'button', class: 'btn', text: 'Fermer', on: { click: close } })), body));

  let outside = false; // un texte sélectionné jusqu'au bord finit à côté : ce n'est pas un clic à côté
  dialog.addEventListener('pointerdown', (event) => { outside = event.target === dialog; });
  dialog.addEventListener('click', (event) => { if (outside && event.target === dialog) close(); });

  async function refill() {
    const content = await fill();
    const held = body.contains(document.activeElement) ? document.activeElement.dataset.key : '';
    body.replaceChildren(...content);
    if (held) body.querySelector(`[data-key="${CSS.escape(held)}"]`)?.focus();
  }

  return {
    element: dialog,
    body,
    refill,
    close,
    async open() { await refill(); if (!dialog.open) dialog.showModal(); },
    isOpen: () => dialog.open,
  };
}
