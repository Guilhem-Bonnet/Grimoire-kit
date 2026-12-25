// Un raccourci se lit avec les touches du clavier de la personne.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { keysText } from '../../web/workspace/keys.js';

test('hors d’un Mac, « ⌘ » devient « Ctrl »', () => {
  assert.equal(keysText('⌘K', false), 'Ctrl K');
  assert.equal(keysText('⌘1 à ⌘6', false), 'Ctrl 1 à Ctrl 6');
  assert.equal(keysText('Plein écran (⇧⌘F)', false), 'Plein écran (Ctrl Maj F)');
  assert.equal(keysText('J / K', false), 'J / K');
});

test('sur un Mac, rien ne change', () => {
  assert.equal(keysText('⇧⌘L', true), '⇧⌘L');
});
