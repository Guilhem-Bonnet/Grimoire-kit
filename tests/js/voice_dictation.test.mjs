import assert from 'node:assert/strict';
import { test } from 'node:test';

// Un DOM minimal : createVoiceInput ne touche qu'à quelques méthodes des éléments.
function element() {
  const listeners = {};
  return {
    hidden: false, disabled: false, textContent: '', value: '', isConnected: true,
    setAttribute() {}, append() {}, remove() {}, focus() {},
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
    fire(type) { for (const fn of listeners[type] || []) fn({}); },
  };
}
globalThis.document = { createElement: () => element() };

const { createVoiceInput, stillDictated } = await import('../../web/workspace/voice.js');

/** Monte la saisie avec une transcription simulée, puis dicte `said` : rien n'enregistre vraiment. */
async function dictate(said, before = '', token = '') {
  const input = element();
  input.value = before;
  const recorded = [new Float32Array(1600)];
  const fakeContext = {
    sampleRate: 16000,
    createMediaStreamSource: () => ({ connect() {}, disconnect() {} }),
    createScriptProcessor: () => {
      const node = { connect() {}, disconnect() {} };
      queueMicrotask(() => node.onaudioprocess && node.onaudioprocess({ inputBuffer: { getChannelData: () => recorded[0] } }));
      return node;
    },
    close: async () => {},
  };
  globalThis.window = { AudioContext: function AudioContext() { return fakeContext; } };
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [] }) } },
  });
  const buttons = [];
  globalThis.document = { createElement: () => { const b = element(); buttons.push(b); return b; } };
  const api = { voiceConfig: async () => ({ available: true, max_seconds: 5 }), voiceTranscribe: async () => ({ text: said, dictation_token: token }) };
  const voice = createVoiceInput({ api, input, slot: element(), note() {}, setStatus() {} });
  await voice.refresh();
  const button = buttons[0];
  button.fire('click'); // start
  await new Promise((r) => setTimeout(r, 5));
  button.fire('click'); // stop -> transcription
  await new Promise((r) => setTimeout(r, 5));
  return { voice, input };
}

test('stillDictated : une correction partielle garde la dictée, une réécriture complète la fait tomber', () => {
  const parts = ['ouvre la tâche douze'];
  assert.equal(stillDictated('ouvre la tâche 12', parts), true);
  assert.equal(stillDictated('Ouvre LA tâche douze !', parts), true);
  assert.equal(stillDictated('ferme tout', parts), false);
  assert.equal(stillDictated('', parts), false);
  assert.equal(stillDictated('ouvre', []), false);
});

test('la dictée survit à un envoi échoué et n’est consommée qu’après un envoi réussi', async () => {
  const { voice, input } = await dictate('ouvre la tâche douze');
  assert.equal(input.value, 'ouvre la tâche douze');
  assert.equal(voice.dictationPending(input.value), true);
  // envoi refusé : le texte revient à la saisie, la mention doit le suivre
  const text = input.value;
  input.value = '';
  input.value = text;
  assert.equal(voice.dictationPending(input.value), true);
  voice.commitDictation(); // envoi réussi
  assert.equal(voice.dictationPending(input.value), false);
});

test('un texte dicté puis entièrement retapé au clavier part sans mention', async () => {
  const { voice, input } = await dictate('supprime la branche');
  input.value = 'garder';
  input.fire('input');
  assert.equal(voice.dictationPending(), false);
  input.value = 'supprime la branche'; // retaper les mêmes mots ne rend pas la dictée
  input.fire('input');
  assert.equal(voice.dictationPending(), false);
});

test('une correction partielle au clavier garde la mention', async () => {
  const { voice, input } = await dictate('ouvre la tâche douze');
  input.value = 'ouvre la tâche 12';
  input.fire('input');
  assert.equal(voice.dictationPending(), true);
});

test('tokensToSend : les jetons partent avec une dictée encore présente, jamais sinon', async () => {
  const { tokensToSend, MAX_DICTATION_TOKENS } = await import('../../web/workspace/voice.js');
  assert.deepEqual(tokensToSend(true, ['a', 'b']), ['a', 'b']);
  assert.deepEqual(tokensToSend(false, ['a']), []);
  assert.deepEqual(tokensToSend(true, []), []);
  assert.deepEqual(tokensToSend(true, undefined), []);
  assert.deepEqual(tokensToSend(true, ['a', '', null, 3, 'b']), ['a', 'b']);
  const many = Array.from({ length: MAX_DICTATION_TOKENS + 3 }, (_, i) => `t${i}`);
  assert.equal(tokensToSend(true, many).length, MAX_DICTATION_TOKENS);
  assert.equal(tokensToSend(true, many).at(-1), many.at(-1));
});

test('la saisie garde le jeton du serveur avec la dictée et le perd avec elle', async () => {
  const { voice, input } = await dictate('ouvre la tâche douze', '', 'jeton-opaque');
  assert.deepEqual(voice.dictationTokens(input.value), ['jeton-opaque']);
  input.value = 'garder';
  input.fire('input');
  assert.deepEqual(voice.dictationTokens(), []);
  const again = await dictate('ouvre la tâche douze', '', 'jeton-deux');
  again.voice.commitDictation();
  assert.deepEqual(again.voice.dictationTokens(again.input.value), []);
});

/**
 * Une saisie dont le micro ne s'ouvre qu'à `allow()`, ou se refuse à `refuse(error)`. `mic.asked` compte les demandes,
 * `mic.tracks` ce qui a été ouvert, `hear(level)` fait entendre un son, `sizes` ce qui est parti à la transcription.
 */
async function prompted() {
  const mic = { asked: 0, tracks: [] };
  const sizes = [];
  const notes = [];
  let node;
  const answer = {};
  const answered = new Promise((resolve, reject) => { answer.allow = resolve; answer.refuse = reject; });
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: { mediaDevices: { async getUserMedia() {
      mic.asked += 1;
      await answered;
      const track = { open: true, stop() { this.open = false; } };
      mic.tracks.push(track);
      return { getTracks: () => [track] };
    } } },
  });
  globalThis.window = { AudioContext: function AudioContext() {
    return {
      sampleRate: 16000, close: async () => {},
      createMediaStreamSource: () => ({ connect() {}, disconnect() {} }),
      createScriptProcessor: () => { node = { connect() {}, disconnect() {} }; return node; },
    };
  } };
  const api = {
    voiceConfig: async () => ({ available: true, mode: 'voice', max_seconds: 5 }),
    async voiceTranscribe(audio) { sizes.push(atob(audio).length); return { text: 'bonjour' }; },
  };
  const voice = createVoiceInput({ api, input: element(), slot: element(), note: (text) => notes.push(text), setStatus() {} });
  await voice.refresh();
  const hear = (level) => node.onaudioprocess({ inputBuffer: { getChannelData: () => new Float32Array(1600).fill(level) } });
  return { voice, mic, sizes, notes, hear, ...answer };
}

test('couper pendant que le navigateur demande l’accès : le micro accordé ensuite se referme aussitôt', async () => {
  const { voice, mic, allow } = await prompted();
  const opening = voice.start();
  voice.abort();
  allow();
  assert.equal(await opening, null, 'ni ouvert, ni refusé : coupé entre-temps');
  assert.equal(voice.isRecording(), false);
  assert.deepEqual(mic.tracks.map((track) => track.open), [false]);
});

test('deux gestes pendant l’invite n’ouvrent qu’un micro', async () => {
  const { voice, mic, allow } = await prompted();
  const both = [voice.start({ keep: false }), voice.start()];
  allow();
  assert.deepEqual(await Promise.all(both), [true, true]);
  assert.equal(mic.asked, 1);
  voice.abort();
  assert.deepEqual(mic.tracks.map((track) => track.open), [false]);
});

test('un micro refusé se dit, et se redemande au geste suivant', async () => {
  const { voice, mic, notes, refuse } = await prompted();
  const opening = voice.start();
  refuse(new Error('Permission denied'));
  assert.equal(await opening, false);
  assert.deepEqual(notes, ['Micro refusé ou absent : Permission denied']);
  await voice.start();
  assert.equal(mic.asked, 2);
});

test('entendre sans garder : seul ce qui suit le vrai départ part à la transcription', async () => {
  const { voice, sizes, allow, hear } = await prompted();
  allow();
  await voice.start({ keep: false });
  hear(0.5);
  hear(0.5);
  assert.equal(voice.isRecording(), true, 'le micro est ouvert, et ça se voit');
  await voice.start();
  hear(0.5);
  await voice.stop();
  assert.deepEqual(sizes, [44 + 1600 * 2], 'un seul des trois sons');
});

test('pourquoi on ne peut pas parler : la raison du serveur, ou ce qui a empêché de la lire', async () => {
  const reason = async (voiceConfig) => {
    const voice = createVoiceInput({ api: { voiceConfig }, input: element(), slot: element(), note() {}, setStatus() {} });
    await voice.refresh();
    return voice.unavailableReason();
  };
  assert.equal(await reason(async () => ({ available: false, reason: 'le mode vocal est éteint' })), 'le mode vocal est éteint');
  assert.equal(await reason(async () => { throw new Error('ouvre un projet'); }), 'ouvre un projet');
  assert.equal(await reason(async () => ({ available: true, mode: 'voice' })), '');
});

test('activer la voix fait apparaître « Dicter », la désactiver le retire, sans relire la page', async () => {
  const buttons = [];
  globalThis.document = { createElement: () => { const b = element(); buttons.push(b); return b; } };
  let on = false;
  const named = [];
  const config = () => ({ available: on, mode: on ? 'voice' : 'text', reason: '', setup: { chosen: on, model: on ? '' : 'small' } });
  const api = { voiceConfig: async () => config(), voiceChoose: async (choice, model) => { on = choice; named.push(model); return config(); } };
  const voice = createVoiceInput({ api, input: element(), slot: element(), note() {}, setStatus() {} });
  assert.equal(voice.config(), null, 'le serveur n’a encore rien dit');
  await voice.refresh();
  assert.deepEqual([buttons[0].hidden, voice.available()], [true, false]);
  await voice.choose(true);
  assert.deepEqual([buttons[0].hidden, voice.available(), voice.config().setup.chosen], [false, true, true]);
  await voice.choose(false);
  assert.deepEqual([buttons[0].hidden, voice.available()], [true, false]);
  assert.deepEqual(named, ['small', ''], 'le clic redit le modèle que la page a nommé');
});
