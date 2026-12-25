// « On parle de : … » : le chantier de l'Atelier qui part avec le message, et le moyen de l'enlever.

import { getAtelierContext, setAtelierContext } from '../atelier-context.js';
import { el } from './dom.js';

/** `project` : le projet à qui l'on parle ; `onRemove()` : redessiner. */
export function createAbout({ project, onRemove }) {
  const title = el('strong');
  const remove = el('button', { type: 'button', class: 'as-link', text: 'Enlever', 'aria-label': 'Enlever ce document de la conversation',
    on: { click: () => { setAtelierContext(null); onRemove(); } } });
  const element = el('p', { class: 'as-beside as-about', hidden: true }, el('span', {}, 'On parle de : ', title), remove);

  return {
    element,
    /** Ce qui accompagne le prochain message : `{ slug, phase }`, ou `null`. */
    chantier() {
      const open = getAtelierContext(project);
      return open && { slug: open.slug, phase: open.phase };
    },
    /** `goes` : le prochain texte part avec lui ; une réponse à une question part seule. */
    render(goes) {
      const open = goes && getAtelierContext(project);
      element.hidden = !open;
      title.textContent = open ? open.titre : '';
    },
  };
}
