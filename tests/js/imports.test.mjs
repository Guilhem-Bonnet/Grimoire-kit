// Un nom importé qui n'existe pas empêche toute la page de s'ouvrir, et rien ne le dit avant de l'ouvrir.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../../web/workspace');
const names = (list = '') => list.split(',').map((part) => part.trim().split(/\s+as\s+/)).filter(([name]) => name);

function exported(path) {
  const text = readFileSync(path, 'utf8');
  const declared = [...text.matchAll(/^export\s+(?:async\s+)?(?:const|let|class|function\*?)\s+([\w$]+)/gm)].map((found) => found[1]);
  const listed = [...text.matchAll(/^export\s*\{([^}]*)\}/gm)].flatMap((found) => names(found[1]).map((name) => name.at(-1)));
  return new Set([...declared, ...listed]);
}

test('chaque nom importé d’un module du cockpit y existe', () => {
  const files = readdirSync(ROOT, { recursive: true }).filter((file) => file.endsWith('.js') && !file.includes('vendor')).map((file) => join(ROOT, file));
  const missing = [];
  let checked = 0;
  for (const file of files) {
    for (const [, list, from] of readFileSync(file, 'utf8').matchAll(/^import\s*\{([^}]*)\}\s*from\s*'(\.[^']+)'/gm)) {
      const known = exported(resolve(dirname(file), from));
      for (const [name] of names(list)) {
        checked += 1;
        if (!known.has(name)) missing.push(`${file.slice(ROOT.length + 1)} : ${name} (${from})`);
      }
    }
  }
  assert.ok(checked > 500, 'les imports ne sont plus reconnus');
  assert.deepEqual(missing, []);
});
