/** Un élément : `text` est son texte, `on` ses écouteurs, une propriété `false` ou nulle est omise, le reste est attribut. */
export function el(tag, { text, on = {}, ...attributes } = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value != null && value !== false) node.setAttribute(name, value === true ? '' : value);
  }
  if (text != null) node.textContent = text;
  for (const [event, handler] of Object.entries(on)) node.addEventListener(event, handler);
  node.append(...children.filter((child) => child != null));
  return node;
}

/** Une remarque de l'assistant, et la page où la suite se passe. */
export const remarkWithLink = (text, link, href) => el('p', { class: 'as-remark' }, `${text} `, el('a', { class: 'as-link', href, text: link }));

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
      else button.textContent = call.reading() ? 'Couper' : 'Un instant…';
    },
  };
}

/**
 * Une fenêtre par-dessus la page : le navigateur garde le focus dedans, Échap et un clic à côté la ferment.
 * `fill()` rend son contenu à chaque ouverture.
 */
export function sheet({ title, name, fill }) {
  const body = el('div', { class: 'as-sheet-body' });
  const close = el('button', { type: 'button', class: 'btn', text: 'Fermer', on: { click: () => dialog.close() } });
  const heading = el('h2', { class: 'as-sheet-title', id: `as-${name}-title`, text: title });
  const dialog = el('dialog', { class: `as-sheet as-${name}`, 'aria-labelledby': heading.id },
    el('div', { class: 'as-sheet-in' }, el('header', { class: 'as-sheet-top' }, heading, close), body));
  dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close(); });
  const refill = async () => { body.replaceChildren(...await fill()); };
  return {
    element: dialog,
    body,
    refill,
    async open() { await refill(); dialog.showModal(); },
    close: () => dialog.close(),
    isOpen: () => dialog.open,
  };
}
