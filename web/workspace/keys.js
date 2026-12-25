// Le code écrit les raccourcis comme sur un Mac (« ⇧⌘L »). Ailleurs, la page dit les touches du clavier : « Ctrl Maj L ».

const MAC = /Mac|iPhone|iPad/.test(globalThis.navigator?.platform || '');

export const keysText = (text, mac = MAC) => (mac ? text : text.replaceAll('⇧⌘', 'Ctrl Maj ').replaceAll('⌘', 'Ctrl '));

/** Les raccourcis écrits dans `index.html`. */
export function translateKeys(page) {
  for (const node of page.querySelectorAll('.kbd')) node.textContent = keysText(node.textContent);
  for (const node of page.querySelectorAll('[title*="⌘"]')) node.title = keysText(node.title);
}
