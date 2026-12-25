// L'appel de la page « Assistant » : la boucle du mode conversation, qui envoie seule et garde la ligne pendant une demande.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  CUT_IN_GAP_MS, CUT_IN_LEVEL, CUT_IN_MS, END_SILENCE_MS, NO_SPEECH_MS, REVIEW_MAX_MS, SEND_AFTER_MS, THINK_MAX_MS,
  initial, secondsLeft, step,
} from '../../web/workspace/conversation_logic.js';

/** Joue une suite d'événements ; rend le modèle final et tous les effets, dans l'ordre. */
function run(events, from = initial()) {
  let model = from;
  const effects = [];
  for (const event of events) {
    const out = step(model, event);
    model = out.model;
    effects.push(...out.effects);
  }
  return { model, effects };
}

const names = (effects) => effects.map((effect) => effect.do);
const dial = (more = {}) => ({ type: 'start', now: 0, call: true, ...more });
/** Un appel où « bonjour » vient d'être reconnu, à `now` = 1000. */
const heard = () => run([dial(), { type: 'transcribed', now: 1000, text: 'bonjour' }]).model;
/** Un appel où la réponse `v1` se lit, à `now` = 1000. */
const answering = () => run([dial({ into: 'think' }), { type: 'turn-ended', now: 1000, voice: 'v1' }]).model;
/** Une voix de `from` à `to`, relevée tous les dixièmes de seconde. */
function voice(from, to, level = 0.4) {
  const events = [];
  for (let now = from; now <= to; now += 100) events.push({ type: 'level', now, level });
  return events;
}

test('ce qui a été dit part seul après trois secondes, une seule fois', () => {
  const early = run([{ type: 'tick', now: 1000 + SEND_AFTER_MS - 1 }], heard());
  assert.equal(early.model.mode, 'review');
  assert.deepEqual(early.effects, []);
  const gone = run([{ type: 'tick', now: 1000 + SEND_AFTER_MS }, { type: 'sent', now: 4001 }, { type: 'tick', now: 9000 }], early.model);
  assert.equal(gone.model.mode, 'think');
  assert.deepEqual(gone.effects, [{ do: 'send' }]);
});

test('le compte à rebours dit 3, 2, 1, et ne descend jamais à 0', () => {
  assert.equal(SEND_AFTER_MS, 3000);
  const model = heard();
  assert.deepEqual([1000, 1999, 2000, 3000, 3999, 4600].map((now) => secondsLeft(model, now)), [3, 3, 2, 1, 1, 1]);
  assert.equal(secondsLeft(run([{ type: 'wait', now: 1500 }], model).model, 1600), 0, 'retenu, rien ne va partir');
  assert.equal(secondsLeft(initial(), 0), 0);
});

test('sans l’appel (chat, Atelier), le texte dicté attend toujours l’envoi de la personne', () => {
  const { model, effects } = run([
    { type: 'start', now: 0 }, { type: 'transcribed', now: 1000, text: 'bonjour' }, { type: 'tick', now: 1000 + SEND_AFTER_MS },
    { type: 'tick', now: 30000 }, { type: 'wait', now: 30001 }, { type: 'talk', now: 30002 }, { type: 'unsent', now: 30003 },
  ]);
  assert.equal(model.mode, 'review');
  assert.equal(secondsLeft(model, 1500), 0);
  assert.deepEqual(names(effects), ['record', 'abort-recording']);
});

test('« Attends » garde le texte ; chaque correction redonne du temps, l’oubli raccroche', () => {
  const held = run([{ type: 'wait', now: 2000 }, { type: 'tick', now: 20000 }], heard());
  assert.equal(held.model.mode, 'review');
  assert.deepEqual(held.effects, []);
  const typing = run([{ type: 'wait', now: 50000 }, { type: 'tick', now: 2000 + REVIEW_MAX_MS }], held.model);
  assert.equal(typing.model.mode, 'review');
  const forgotten = run([{ type: 'tick', now: 50000 + REVIEW_MAX_MS }], typing.model);
  assert.deepEqual(forgotten.effects, [{ do: 'close', reason: 'silence' }]);
});

test('reparler complète le texte retenu, puis le compte à rebours recommence', () => {
  const { model, effects } = run([
    { type: 'wait', now: 2000 }, { type: 'talk', now: 5000 }, { type: 'transcribed', now: 8000, text: 'et bonsoir' }, { type: 'tick', now: 10999 },
  ], heard());
  assert.deepEqual(names(effects), ['hush', 'record', 'abort-recording'], 'une réponse qui se lisait se tait d’abord');
  assert.equal(secondsLeft(model, 8000), 3);
  assert.deepEqual(names(run([{ type: 'tick', now: 11000 }], model).effects), ['send']);
});

test('une demande ferme le micro et garde l’appel ; il reprend quand elle est tranchée', () => {
  const asked = run([dial(), { type: 'permission', now: 500 }]);
  assert.equal(asked.model.mode, 'ask');
  assert.deepEqual(names(asked.effects), ['record', 'abort-recording', 'hush']);
  const deaf = run([...voice(600, 3000, 1), { type: 'tick', now: 5000 }, { type: 'transcribed', now: 5001, text: '' }, { type: 'play-ended', now: 5002 }], asked.model);
  assert.equal(deaf.model.mode, 'ask', 'rien de ce qui se dit ne répond à la place d’un clic');
  assert.deepEqual(deaf.effects, []);
  const answered = run([{ type: 'answered', now: 6000 }], deaf.model);
  assert.equal(answered.model.mode, 'think');
  assert.deepEqual(answered.effects, [{ do: 'hush' }]);
});

test('l’annonce d’une demande se dit une fois, même si elle arrive après elle', () => {
  const { effects } = run([
    dial({ into: 'think' }), { type: 'permission', now: 1 }, { type: 'permission', now: 2, voice: 'v2' }, { type: 'permission', now: 3, voice: 'v2' },
    { type: 'answered', now: 4 }, { type: 'permission', now: 5, voice: 'v3' },
  ]);
  assert.deepEqual(effects.filter((effect) => effect.do === 'read'), [{ do: 'read', id: 'v2' }, { do: 'read', id: 'v3' }]);
});

test('une demande retient le texte dicté : ni lui ni la voix ne la tranchent', () => {
  const counting = run([{ type: 'permission', now: 2000 }, { type: 'tick', now: 9000 }], heard());
  assert.equal(counting.model.mode, 'review');
  assert.equal(counting.model.held, true);
  assert.deepEqual(counting.effects, []);
  const transcribing = run([
    dial(), ...voice(500, 1500), { type: 'tick', now: 1500 + END_SILENCE_MS }, { type: 'permission', now: 3000 }, { type: 'transcribed', now: 3500, text: 'oui' },
    { type: 'tick', now: 9000 },
  ]);
  assert.equal(transcribing.model.mode, 'review', 'le texte est là, il attend la personne');
  assert.ok(!names(transcribing.effects).includes('send'));
});

test('l’appel commence où en est la conversation : à l’écoute, pendant une réponse, ou devant une demande', () => {
  assert.deepEqual(run([dial()]).effects, [{ do: 'record' }]);
  const answer = run([dial({ into: 'think' }), { type: 'turn-ended', now: 5, voice: 'v1' }]);
  assert.deepEqual(answer.effects, [{ do: 'read', id: 'v1' }]);
  const asked = run([dial({ into: 'ask', voice: 'v1' }), { type: 'permission', now: 5, voice: 'v1' }]);
  assert.equal(asked.model.mode, 'ask');
  assert.deepEqual(asked.effects, [{ do: 'read', id: 'v1' }], 'le micro ne s’ouvre pas');
});

test('parler coupe la lecture ; la phrase est ce qui se dit ensuite', () => {
  const cut = run(voice(2000, 2000 + CUT_IN_MS), answering());
  assert.equal(cut.model.mode, 'listen');
  assert.deepEqual(cut.effects, [{ do: 'hush' }, { do: 'record' }]);
  const said = run([...voice(2500, 3000), { type: 'tick', now: 3000 + END_SILENCE_MS }], cut.model);
  assert.deepEqual(said.effects, [{ do: 'finish' }]);
  const justStop = run([{ type: 'level', now: 2500, level: 1 }, { type: 'tick', now: 2500 + END_SILENCE_MS }, { type: 'tick', now: 9000 }], cut.model);
  assert.equal(justStop.model.mode, 'listen');
  assert.deepEqual(justStop.effects, [], 'un « stop », ou son propre écho, n’est pas un message');
});

test('ni l’écho ni une toux ne coupent la lecture ; deux syllabes séparées, si', () => {
  const echo = run(voice(2000, 9000, CUT_IN_LEVEL - 0.01), answering());
  assert.equal(echo.model.mode, 'speak');
  const cough = run([...voice(2000, 2200), { type: 'level', now: 2300 + CUT_IN_GAP_MS, level: 0 }, ...voice(3000, 3300)], answering());
  assert.equal(cough.model.mode, 'speak');
  const syllables = run([...voice(2000, 2200), { type: 'level', now: 2300, level: 0 }, ...voice(2400, 2500)], answering());
  assert.equal(syllables.model.mode, 'listen');
  const elsewhere = run([{ type: 'start', now: 0, read: true }, ...voice(100, 3000, 1)]);
  assert.equal(elsewhere.model.mode, 'speak', 'hors appel, la lecture ne se coupe pas à la voix');
});

test('un message qui n’est pas parti revient à la personne', () => {
  const { model } = run([{ type: 'tick', now: 4000 }, { type: 'unsent', now: 4100 }, { type: 'tick', now: 9000 }], heard());
  assert.equal(model.mode, 'review');
  assert.equal(model.held, true);
});

test('réécouter une réponse ferme le micro le temps de la lecture', () => {
  const { model, effects } = run([dial(), { type: 'replay', now: 10, id: 'v1' }, { type: 'play-ended', now: 900 }]);
  assert.equal(model.mode, 'listen');
  assert.deepEqual(effects, [{ do: 'record' }, { do: 'abort-recording' }, { do: 'read', id: 'v1' }, { do: 'record' }]);
});

test('le temps de répondre au navigateur, qui demande l’accès au micro, n’est pas un silence', () => {
  const open = run([dial(), { type: 'mic', now: 14000 }, { type: 'tick', now: NO_SPEECH_MS }]);
  assert.equal(open.model.mode, 'listen');
  assert.equal(run([{ type: 'tick', now: 14000 + NO_SPEECH_MS }], open.model).model.mode, 'off');
});

test('une demande laissée sans réponse finit par raccrocher', () => {
  const { effects } = run([dial(), { type: 'permission', now: 0 }, { type: 'tick', now: THINK_MAX_MS }]);
  assert.deepEqual(effects.at(-1), { do: 'close', reason: 'silence' });
});

test('un texte arrivé pendant l’écoute referme le micro : rien de la suite n’est gardé', () => {
  const late = run([{ type: 'transcribed', now: 500, text: 'bonjour' }], run([dial()]).model);
  assert.equal(late.model.mode, 'review');
  assert.deepEqual(names(late.effects), ['abort-recording']);
});

