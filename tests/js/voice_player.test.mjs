// La lecture d'un message parlé : une seule à la fois, et toujours possible à couper.
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { createPlayer } from '../../web/workspace/voice_outbox.js';

const sounds = []; // ce que la page a joué
const spoken = []; // ce que le navigateur a dit de sa propre voix

class Sound {
  constructor() { this.cut = false; sounds.push(this); }
  async play() { /* le son commence */ }
  pause() { this.cut = true; this.onpause(); }
}

beforeEach(() => {
  sounds.length = 0;
  spoken.length = 0;
  globalThis.window = {
    Audio: Sound,
    SpeechSynthesisUtterance: class { constructor(text) { this.text = text; } },
    speechSynthesis: { speak: (utterance) => spoken.push(utterance.text), cancel() {} },
  };
});

/** Un lecteur, et le journal de ce qu'il raconte. `answer(id)` : ce que le serveur rend. */
function player(answer = (id) => ({ message: { id }, audio: 'UklGRg==', text: 'bonjour' })) {
  const told = [];
  const made = createPlayer({
    api: { voiceOutboxPlay: async (id) => answer(id) },
    onPlay: (sound) => told.push(sound ? 'son' : 'voix du navigateur'), onStop: (id) => told.push(`fin ${id}`),
  });
  return { ...made, told };
}

test('une lecture en remplace une autre, qui se tait d’abord', async () => {
  const { play, playing, told } = player();
  await play('v1');
  await play('v2');
  assert.equal(sounds[0].cut, true);
  assert.equal(playing(), 'v2');
  assert.deepEqual(told, ['son', 'fin v1', 'son']);
});

test('la fin de la lecture se dit une fois', async () => {
  const { play, playing, told } = player();
  await play('v1');
  sounds[0].onended();
  await Promise.resolve();
  assert.equal(playing(), null);
  assert.deepEqual(told, ['son', 'fin v1']);
});

test('coupée avant que la voix soit prête, elle ne commence pas', async () => {
  let ready;
  const { asked, play, playing, stop, told } = player(() => new Promise((resolve) => { ready = resolve; }));
  const reading = play('v1');
  await Promise.resolve();
  assert.equal(playing(), null, 'pas encore de son');
  assert.equal(asked(), 'v1', 'mais la page peut dire qu’il se prépare');
  stop();
  assert.equal(asked(), null);
  ready({ message: { id: 'v1' }, audio: 'UklGRg==' });
  assert.equal(await reading, null);
  assert.equal(sounds.length, 0);
  assert.deepEqual(told, []);
});

test('un échec remonte à la page, et la lecture suivante marche', async () => {
  let broken = true;
  const { play, playing } = player((id) => { if (broken) throw new Error('moteur absent'); return { message: { id }, audio: 'UklGRg==' }; });
  await assert.rejects(play('v1'), /moteur absent/);
  assert.equal(playing(), null);
  broken = false;
  assert.deepEqual(await play('v1'), { id: 'v1' });
});

test('sans son du serveur, le navigateur parle de sa propre voix', async () => {
  const { play, told } = player((id) => ({ message: { id }, audio: null, text: 'bonjour' }));
  await play('v1');
  assert.deepEqual(spoken, ['bonjour']);
  assert.deepEqual(told, ['voix du navigateur']);
});
