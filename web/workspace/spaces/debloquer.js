// « Donne ce qui manque » : la réponse part en consigne, puis la tâche repart. Servi par À traiter et par la fiche.

import { el } from '../assistant/dom.js';
import { actionStatus, doneToast, failureText, setActionStatus } from '../shell.js';
import { UNBLOCK_TO } from './travail-logic.js';

/** Par visite d'une page : le même formulaire survit aux redessins, avec sa saisie et le message déjà parti. */
const visits = new WeakMap();
let nextField = 0;

/** `project` : celui de la ligne en vue « Tous les projets », rien sinon. `onDone` relit la page. */
export function debloquerForm(ctx, { id, project, onDone }) {
  if (!visits.has(ctx)) visits.set(ctx, new Map());
  const forms = visits.get(ctx);
  const key = `${project || ''}/${id}`;
  if (!forms.has(key)) {
    forms.set(key, build(ctx, id, project, () => {
      forms.delete(key);
      doneToast('C’est noté : la tâche repart.');
      onDone();
    }));
  }
  return forms.get(key);
}

function build(ctx, id, project, done) {
  const area = el('textarea', { class: 'input', id: `debloquer-${nextField += 1}`, rows: '2', 'data-role': 'unblock-text' });
  const button = el('button', { type: 'submit', class: 'btn pri', text: 'Envoyer et débloquer' });
  const status = actionStatus();
  let sent = ''; // le message déjà parti : un nouvel essai ne refait que le passage

  /** Un refus des portes arrive en réponse réussie : il se lève comme un échec. */
  async function act(action, body) {
    const result = await ctx.api.taskAction(id, action, body, project);
    if (result?.blocked) throw new Error((result.refusals || []).map((r) => r.reason || r.evidence).join(' ; ') || 'passage refusé');
  }

  async function submit(event) {
    event.preventDefault();
    if (button.disabled) return;
    const text = area.value.trim();
    if (!text) {
      setActionStatus(status, 'Écris d’abord ce qui manque.', 'bad');
      area.focus();
      return;
    }
    button.disabled = true;
    setActionStatus(status, 'Envoi…');
    try {
      if (text !== sent) {
        await act('comment', { text, kind: 'directive' });
        sent = text;
      }
      await act('move', { to: UNBLOCK_TO });
    } catch (error) {
      button.disabled = false;
      setActionStatus(status, sent === text
        ? `Ta réponse est enregistrée, mais la tâche reste bloquée : ${String(error.message).replace(/\.$/, '')}.`
        : failureText(error), 'bad');
      return;
    }
    area.value = ''; // une saisie restée là retiendrait le redessin de la fiche
    done();
  }

  return el('form', { class: 'debloquer', on: { submit } },
    el('label', { for: area.id, text: 'Donne ce qui manque' }), area, button, status);
}
