// Un document où rien n'est écrit s'ouvre sur la conversation, pas sur ses cases vides : le document se montre quand on le
// demande.

import { el } from '../assistant/dom.js';
import { createMascot } from '../assistant/mascot.js';
import { sessionOf } from '../assistant/session.js';

/** `project` : celui du document ; `show(view)` : ouvrir le document (`document`) ou ses questions (`questions`). */
export function createWelcome(ctx, doc, { project, show }) {
  const title = doc.chantier.titre || doc.chantier.slug;
  const talk = () => {
    sessionOf(project).prepare(`Aide-moi à écrire le document « ${title} ». Pose-moi tes questions une par une, puis remplis-le avec mes réponses.`);
    ctx.goto('assistant');
  };
  return el('section', { class: 'at-welcome', 'data-role': 'atelier-accueil', 'aria-labelledby': 'at-welcome-title' },
    createMascot(ctx.signal).element,
    el('h2', { class: 'at-welcome-title', id: 'at-welcome-title', tabindex: '-1', text: title }),
    el('p', { class: 'at-welcome-say', text: 'Rien n’est encore écrit. Raconte-moi ton idée, j’écris le document avec toi.' }),
    el('div', { class: 'at-welcome-acts' },
      el('button', { type: 'button', class: 'btn pri', 'data-act': 'welcome-talk', text: 'En parler avec l’assistant', on: { click: talk } }),
      el('button', { type: 'button', class: 'btn', 'data-act': 'welcome-questions', text: 'Répondre à des questions, sans IA', on: { click: () => show('questions') } })),
    el('button', { type: 'button', class: 'at-link', 'data-act': 'welcome-document', text: 'Voir le document vide', on: { click: () => show('document') } }));
}
