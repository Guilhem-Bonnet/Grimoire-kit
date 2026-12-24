// Ce que fera une action de l'agent, en entier : rien n'est résumé ni masqué, car on n'autorise que ce qu'on lit.
// Aucun DOM ici : le chat met ces faits en forme, un test les vérifie.

/**
 * `{ diffs, texts, command, others }` : textes modifiés, textes joints, commande exacte, et tout autre paramètre en JSON.
 * Un paramètre n'est retiré de `others` que s'il est déjà à l'écran mot pour mot.
 */
export function factsOf(call) {
  const items = Array.isArray(call.content) ? call.content : [];
  const diffs = items.filter((item) => item.type === 'diff');
  const texts = items.flatMap((item) => {
    if (item.type === 'content' && item.content && item.content.type === 'text') return [item.content.text];
    return item.type === 'terminal' ? [`terminal ${item.terminalId || ''}`] : [];
  });
  const raw = call.rawInput;
  if (raw == null) return { diffs, texts, command: '', others: '' };
  if (typeof raw !== 'object' || Array.isArray(raw)) return { diffs, texts, command: '', others: JSON.stringify(raw, null, 2) };

  const given = { ...raw };
  const visible = new Set(diffs.flatMap((diff) => [diff.oldText, diff.newText]));
  for (const key of ['old_string', 'new_string', 'content']) if (visible.has(given[key])) delete given[key];
  if (diffs.some((diff) => diff.path && String(given.file_path).endsWith(diff.path))) delete given.file_path;
  if (given.description === call.title) delete given.description;
  const command = typeof given.command === 'string' ? given.command : '';
  if (command) delete given.command;
  return { diffs, texts, command, others: Object.keys(given).length ? JSON.stringify(given, null, 2) : '' };
}

/** Décision envoyée au serveur, par nature d'option. */
const DECISIONS = { allow_once: 'allow_once', allow_always: 'allow_always', reject_once: 'reject', reject_always: 'reject' };

/**
 * Les réponses possibles à une demande, `{ decision, name }` : une seule par décision (le serveur retient la première de sa
 * nature, un second bouton mentirait), et toujours de quoi refuser.
 */
export function answersTo(options) {
  const known = options.filter((option) => DECISIONS[option.kind]).map(({ kind, name }) => ({ decision: DECISIONS[kind], name }));
  const answers = known.filter((answer, rank) => rank === known.findIndex((other) => other.decision === answer.decision));
  if (!answers.some((answer) => answer.decision === 'reject')) answers.push({ decision: 'reject', name: 'Refuser' });
  return answers;
}
