// Une action de l'agent à l'écran, en entier : le texte modifié, la commande exacte, et tout autre paramètre.

import { changedLines, factsOf } from './tool_call.js';

const LINE_CLASS = { '-': 'is-del', '+': 'is-add', ' ': 'is-same', '…': 'is-count' };

function line(tag, className, text, role) {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  if (role) node.dataset.role = role;
  return node;
}

function diffBox(diff) {
  const box = document.createElement('pre');
  box.className = 'chat-diff';
  box.setAttribute('aria-label', `Modification de ${diff.path}`);
  box.append(line('div', 'chat-diff-path', diff.path));
  for (const { sign, text } of changedLines(diff)) box.append(line('div', LINE_CLASS[sign], `${sign} ${text}`));
  return box;
}

/** `said` : ce que l'écran dit déjà de l'action ; par défaut, son titre. */
export function callDetails(call, said) {
  const { title, diffs, texts, command, others } = factsOf(call, said);
  const shown = title ? [line('p', 'chat-tool-own-words', title, 'title')] : [];
  if (call.replaces && diffs.some((diff) => diff.oldText == null)) {
    shown.push(line('p', 'chat-tool-own-words', 'Ce fichier existe déjà et tout son contenu sera remplacé. Je ne peux pas te montrer l’ancien.', 'warning'));
  }
  shown.push(...diffs.map(diffBox), ...texts.map((text) => line('pre', 'chat-tool-text', text, 'text')));
  if (command) shown.push(line('pre', 'chat-tool-text', command, 'command'));
  if (others) shown.push(line('pre', 'chat-tool-text', others));
  return shown;
}
