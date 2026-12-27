// Ce que fera une action de l'agent, en entier : rien n'est résumé ni masqué, car on n'autorise que ce qu'on lit.
// Aucun DOM ici : le chat met ces faits en forme, un test les vérifie.

/** Les lignes identiques gardées de chaque côté d'une modification, pour s'y retrouver. */
const CONTEXT = 3;

/**
 * `{ title, diffs, texts, command, others, places }` : les mots de l'agent, les textes modifiés, les textes joints, la commande
 * exacte, tout autre paramètre en JSON, et le chemin entier des fichiers touchés. `said` : ce que l'écran dit déjà de l'action.
 * Un fait n'est omis que s'il est déjà à l'écran mot pour mot ; certains agents n'écrivent leur commande que dans le titre.
 */
export function factsOf(call, said = call.title || '') {
  const items = Array.isArray(call.content) ? call.content : [];
  const diffs = items.filter((item) => item.type === 'diff');
  const texts = items.flatMap((item) => {
    if (item.type === 'content' && item.content && item.content.type === 'text') return [item.content.text];
    return item.type === 'terminal' ? [`terminal ${item.terminalId || ''}`] : [];
  });
  const raw = call.rawInput;
  const structured = raw != null && typeof raw === 'object' && !Array.isArray(raw);
  const given = structured ? { ...raw } : {};
  const visible = new Set(diffs.flatMap((diff) => [diff.oldText, diff.newText]));
  for (const key of ['old_string', 'new_string', 'content']) if (visible.has(given[key])) delete given[key];
  if (diffs.some((diff) => diff.path && String(given.file_path).endsWith(diff.path))) delete given.file_path;
  if (given.description === call.title) delete given.description;
  const key = ['command', 'cmd'].find((name) => typed(given[name]));
  let command = key ? typed(given[key]) : '';
  if (key) delete given[key];
  let title = hides(said, call.title) || command === call.title ? '' : call.title;
  if (title && call.kind === 'execute' && !command && !given.command) [command, title] = [title, ''];
  const others = written(structured ? given : raw);
  const words = [said, title, command, others].flatMap((text) => (text || '').split(/[\s"«»,]+/));
  const seen = (path) => diffs.some((diff) => diff.path === path) || words.some((word) => word === path || word.endsWith(`/${path}`));
  const places = (call.locations || []).map((place) => place.path).filter((path) => path && !seen(path));
  return { title, diffs, texts, command, others, places };
}

/** Une commande telle qu'on la taperait : donnée en liste, ses mots qui portent un espace ou un signe vont entre apostrophes. */
function typed(command) {
  if (typeof command === 'string') return command;
  if (!Array.isArray(command) || !command.every((word) => typeof word === 'string')) return '';
  return command.map((word) => (/^[\w@%+=:,./-]+$/.test(word) ? word : `'${word.replaceAll("'", "'\\''")}'`)).join(' ');
}

/** Des paramètres tels qu'ils sont, en JSON ; vide s'il n'y en a pas. */
const written = (rest) => (rest == null || (typeof rest === 'object' && !Object.keys(rest).length) ? '' : JSON.stringify(rest, null, 2));

/** `title` est-il déjà dans `said`, à la casse près ? Un titre absent n'a rien à dire. */
const hides = (said, title) => !title || said.toLowerCase().includes(title.toLowerCase());

/**
 * Ce qu'une modification change, ligne par ligne : `{ sign, text }`, signe `-`, `+`, ` ` (inchangée) ou `…` (un compte de
 * lignes inchangées). Un nouveau fichier n'a que des `+`.
 */
export function changedLines({ oldText, newText }) {
  const fresh = String(newText ?? '').split('\n');
  if (!oldText) return signed('+', fresh);
  const old = String(oldText).split('\n');
  const most = Math.min(old.length, fresh.length);
  let head = 0;
  while (head < most && old[head] === fresh[head]) head += 1;
  let tail = 0;
  while (tail < most - head && old.at(-1 - tail) === fresh.at(-1 - tail)) tail += 1;
  const before = old.slice(0, head);
  const after = old.slice(old.length - tail);
  return [
    ...counted(before.length - CONTEXT), ...signed(' ', before.slice(-CONTEXT)),
    ...signed('-', old.slice(head, old.length - tail)), ...signed('+', fresh.slice(head, fresh.length - tail)),
    ...signed(' ', after.slice(0, CONTEXT)), ...counted(after.length - CONTEXT),
  ];
}

const signed = (sign, lines) => lines.map((text) => ({ sign, text }));
const counted = (lines) => (lines > 0 ? [{ sign: '…', text: lines > 1 ? `${lines} lignes inchangées` : '1 ligne inchangée' }] : []);

/** Décision envoyée au serveur, par nature d'option. */
const DECISIONS = { allow_once: 'allow_once', allow_always: 'allow_always', reject_once: 'reject', reject_always: 'reject' };
/** Un refus qui demande d'abord une explication : l'assistant qui sait l'entendre le propose sous ce nom. */
const EXPLAIN = 'explain';
/** Ceux-là disent tout par leur nature : leurs mots ne dépendent pas de la langue de l'agent. */
const NAMES = { allow_once: 'Autoriser une fois', reject: 'Refuser', [EXPLAIN]: 'Explique-moi d’abord' };

/**
 * Les réponses possibles à une demande, `{ decision, name }` : une seule par décision (le serveur retient la première de sa
 * nature, un second bouton mentirait), et toujours de quoi refuser. Avec nos mots plutôt que ceux de l'agent, sauf pour un
 * accord durable, dont lui seul sait dire l'étendue.
 */
export function answersTo(options) {
  const decisionOf = ({ kind, option_id: id }) => (id === EXPLAIN && DECISIONS[kind] === 'reject' ? EXPLAIN : DECISIONS[kind]);
  const known = options.map((option) => ({ decision: decisionOf(option), name: option.name })).filter(({ decision }) => decision);
  const answers = known.filter((answer, rank) => rank === known.findIndex((other) => other.decision === answer.decision));
  if (!answers.some((answer) => answer.decision === 'reject')) answers.push({ decision: 'reject', name: NAMES.reject });
  return answers.map(({ decision, name }) => ({ decision, name: plainName(decision, name) }));
}

/** Les mots du kit, gardés tels quels ; un « oui » qui refuserait, ou un « non » qui accorderait, n'en est pas. */
const OURS = { allow_once: /^oui\b/i, allow_always: /^(toujours|oui)\b/i, reject: /^non\b/i };

function plainName(decision, name) {
  if (OURS[decision]?.test(name)) return name;
  return NAMES[decision] || `Toujours autoriser (« ${name} »)`;
}
