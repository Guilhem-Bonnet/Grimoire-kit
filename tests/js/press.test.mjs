// Un clic ne se perd pas quand la page se redessine : le dessin attend que le doigt se lève.

import assert from 'node:assert/strict';
import test from 'node:test';

import { pressWatch } from '../../web/workspace/press.js';

const press = (button = 0) => Object.assign(new Event('pointerdown'), { button });
const settled = async (promise) => {
  let done = false;
  promise.then(() => { done = true; });
  await new Promise((resolve) => { setTimeout(resolve, 5); });
  return done;
};

test('sans appui, rien n’attend', async () => {
  assert.equal(await settled(pressWatch(new EventTarget())()), true);
});

test('un appui retient, son relâchement libère après le clic', async () => {
  const page = new EventTarget();
  const released = pressWatch(page);
  page.dispatchEvent(press());
  const wait = released();
  assert.equal(await settled(wait), false);
  page.dispatchEvent(new Event('pointerup'));
  let order = '';
  wait.then(() => { order += 'dessin'; });
  await Promise.resolve();
  order += 'clic ';
  await wait;
  assert.equal(order, 'clic dessin');
  assert.equal(await settled(released()), true);
});

test('un clic droit ne retient rien', async () => {
  const page = new EventTarget();
  const released = pressWatch(page);
  page.dispatchEvent(press(2));
  assert.equal(await settled(released()), true);
});

test('un relâchement jamais vu ne bloque pas la page', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const page = new EventTarget();
  const released = pressWatch(page);
  page.dispatchEvent(press());
  let free = false;
  const wait = released().then(() => { free = true; });
  t.mock.timers.tick(1499);
  await Promise.resolve();
  assert.equal(free, false);
  t.mock.timers.tick(1);
  await wait;
  assert.equal(free, true);
});
