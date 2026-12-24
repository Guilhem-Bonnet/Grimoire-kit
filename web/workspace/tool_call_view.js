// Une action de l'agent à l'écran, en entier : le texte modifié, la commande exacte, et tout autre paramètre.

import { factsOf } from './tool_call.js';

function line(tag, className, text, role) {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  if (role) node.dataset.role = role;
  return node;
}

function diffBox({ path, oldText, newText }) {
  const box = document.createElement('pre');
  box.className = 'chat-diff';
  box.setAttribute('aria-label', `Modification de ${path}`);
  box.append(line('div', 'chat-diff-path', path));
  if (oldText) for (const old of String(oldText).split('\n')) box.append(line('div', 'is-del', `- ${old}`));
  for (const fresh of String(newText ?? '').split('\n')) box.append(line('div', 'is-add', `+ ${fresh}`));
  return box;
}

export function callDetails(call) {
  const { diffs, texts, command, others } = factsOf(call);
  const shown = [...diffs.map(diffBox), ...texts.map((text) => line('pre', 'chat-tool-text', text, 'text'))];
  if (command) shown.push(line('pre', 'chat-tool-text', command, 'command'));
  if (others) shown.push(line('pre', 'chat-tool-text', others));
  return shown;
}
