// L'humeur de la mascotte dit ce qui se passe : au clavier comme en appel.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { moodOf } from '../../web/workspace/assistant/mascot.js';
import { createThread } from '../../web/workspace/assistant/thread.js';

const quiet = createThread();
const busy = { ...createThread(), busy: true };
const asking = { ...createThread(), busy: true, permissions: [{ id: '1' }] };

test('au clavier : elle attend, écoute quand on écrit, réfléchit quand elle cherche', () => {
  assert.equal(moodOf(quiet), 'idle');
  assert.equal(moodOf(quiet, { typing: true }), 'listen');
  assert.equal(moodOf(busy, { seconds: 2, now: 10000 }), 'think');
  assert.equal(moodOf(busy, { seconds: 40, now: 50000 }), 'ponder');
  assert.equal(moodOf(asking), 'ask');
});

test('en appel : elle tend l’oreille micro ouvert, réfléchit, parle pendant la lecture', () => {
  assert.equal(moodOf(quiet, { call: 'listen', recording: true }), 'hear');
  assert.equal(moodOf(quiet, { call: 'transcribe' }), 'think');
  assert.equal(moodOf(quiet, { call: 'review' }), 'listen');
  assert.equal(moodOf(quiet, { call: 'think' }), 'think', 'le message vient de partir, le fil ne le sait pas encore');
  assert.equal(moodOf(quiet, { call: 'speak', reading: true, recording: true }), 'speak', 'elle parle, même si le micro entend');
  assert.equal(moodOf(asking, { call: 'ask' }), 'ask');
  assert.equal(moodOf(asking, { call: 'ask', reading: true }), 'speak', 'elle dit sa demande');
});

test('une réponse écoutée hors appel la fait parler aussi', () => {
  assert.equal(moodOf(quiet, { reading: true }), 'speak');
});

test('après un échec, elle ne sourit pas, tant que la personne ne lui parle pas', () => {
  const failed = { ...createThread(), exchanges: [{ parts: [{ kind: 'step', id: 'a', call: { status: 'failed' } }], stop: 'end_turn' }] };
  assert.equal(moodOf(failed), 'sorry');
  assert.equal(moodOf(failed, { typing: true }), 'listen');
  assert.equal(moodOf({ ...failed, busy: true }, { seconds: 2, now: 10000 }), 'think');
});
