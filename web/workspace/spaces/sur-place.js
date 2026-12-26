// Le retour d'une action, à côté de son bouton : libellé d'attente, boutons voisins gelés, refus du serveur en clair.

import { failureText, setActionStatus } from '../shell.js';

/** Exécute `action` derrière `button` ; un échec s'affiche dans `status` (`actionStatus`). Rend `true` quand elle a abouti. */
export async function runInline(button, pendingLabel, status, action, siblings = []) {
  const label = button.textContent;
  const frozen = [button, ...siblings].map((b) => [b, b.disabled]);
  for (const [b] of frozen) b.disabled = true;
  button.textContent = pendingLabel;
  button.setAttribute('aria-busy', 'true');
  setActionStatus(status, '');
  try {
    await action();
    return true;
  } catch (error) {
    setActionStatus(status, failureText(error), 'bad');
    return false;
  } finally {
    button.textContent = label;
    button.removeAttribute('aria-busy');
    for (const [b, was] of frozen) b.disabled = was;
  }
}
