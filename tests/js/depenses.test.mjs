// « Dépenses » : nombres en français, phrases, tri.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import {
  EFFECT, blockedProjectsLine, cacheLine, capAlert, choiceFor, countedLine, headline, ignoredLine, limitSentence, parseMillions,
  priceLine, resetTime, runningLine, sourceRows, stopLines, switchState, tokensText,
} from '../../web/workspace/depenses_logic.js';

// `Intl` sépare les milliers par une espace fine insécable : on la lit comme une espace.
const plain = (text) => text.replace(/[\u00a0\u202f]/g, ' ');

test('les jetons se disent en français', () => {
  assert.equal(plain(tokensText(0)), '0 jeton');
  assert.equal(plain(tokensText(950)), '950 jetons');
  assert.equal(plain(tokensText(12000)), '12 000 jetons');
  assert.equal(plain(tokensText(1_000_000)), '1 million de jetons');
  assert.equal(plain(tokensText(4_200_000)), '4,2 millions de jetons');
  assert.equal(plain(tokensText(999_960_000)), '1 milliard de jetons');
  assert.equal(plain(tokensText(2_340_000_000)), '2,3 milliards de jetons');
});

test('la tête de page et le cache', () => {
  assert.equal(plain(headline(4_200_000)), 'Aujourd’hui : 4,2 millions de jetons');
  assert.equal(headline(0), 'Rien consommé aujourd’hui.');
  assert.equal(plain(cacheLine(3_900_000)), 'dont 3,9 millions relus en cache, bien moins chers');
  assert.equal(plain(cacheLine(800)), 'dont 800 relus en cache, bien moins chers');
  assert.equal(cacheLine(0), '');
});

test('le prix : environ, au moins, ou rien', () => {
  assert.equal(
    plain(priceLine(3.1, 'exact')),
    'Au tarif public : environ 3,10 $. Avec un abonnement, tu ne paies pas cette somme, elle sert à comparer.',
  );
  assert.match(plain(priceLine(3.1, 'lower_bound')), /au moins 3,10 \$/);
  assert.match(plain(priceLine(0.001, 'exact')), /moins de 0,01 \$/);
  assert.equal(priceLine(null, 'unknown'), '');
});

test('les sessions illisibles se disent', () => {
  assert.equal(ignoredLine(0), '');
  assert.equal(ignoredLine(1), 'Au moins : 1 session n’a pas pu être lue.');
  assert.equal(ignoredLine(2), 'Au moins : 2 sessions n’ont pas pu être lues.');
});

test('qui consomme : trié, sans zéro, avec un nom', () => {
  const rows = sourceRows([
    { id: 'conversations', tokens: 10 }, { id: 'grimoire', tokens: 1000 }, { id: 'assistant', tokens: 0 },
  ]);
  assert.deepEqual(rows.map((r) => [r.label, r.width]), [['Agents lancés par Grimoire', 100], ['Tes conversations', 2]]);
  assert.deepEqual(sourceRows([]), []);
});

test('l’heure de remise à zéro est locale', () => {
  assert.equal(resetTime('2026-12-26T00:00:00+00:00', 'America/Toronto'), '19 h 00');
  assert.equal(resetTime('2026-12-26T00:00:00+00:00', 'UTC'), '00 h 00');
  assert.equal(resetTime('pas une date'), '');
});

test('la limite : choix, saisie, phrases', () => {
  assert.equal(choiceFor('unlimited'), 'unlimited');
  assert.equal(choiceFor(5000000), '5000000');
  assert.equal(choiceFor(1234567), 'other');
  assert.equal(parseMillions('2,5'), 2_500_000);
  assert.equal(parseMillions(' 12 '), 12_000_000);
  for (const bad of ['', '0', '-1', 'deux', '1e9', '0,0000001']) assert.equal(parseMillions(bad), null, bad);
  assert.equal(limitSentence({ tokens_per_day: 'unlimited' }), 'Limite pour les agents lancés par Grimoire : aucune');
  assert.equal(
    plain(limitSentence({ tokens_per_day: 1_000_000 })),
    'Limite pour les agents lancés par Grimoire : 1 million de jetons par jour',
  );
});

test('ce qui compte pour la limite, et quand elle retient', () => {
  const cap = { tokens_per_day: 1000, used: 500, status: 'lower_bound', reached: false, holds_on_unknown: false, error: '' };
  assert.equal(countedLine(cap), 'Compté pour cette limite aujourd’hui : 500 jetons.');
  assert.match(countedLine({ ...cap, status: 'partial' }), /au moins 500 jetons/);
  assert.match(countedLine({ ...cap, used: null, status: 'unknown' }), /on ne sait pas encore/);
  assert.equal(countedLine({ ...cap, tokens_per_day: 'unlimited' }), '');
  assert.equal(capAlert(cap, '19 h 00'), '');
  assert.equal(
    capAlert({ ...cap, reached: true }, '19 h 00'),
    'Limite atteinte : Grimoire ne commence plus de nouvelle tâche tout seul jusqu’à 19 h 00.',
  );
  assert.match(capAlert({ ...cap, holds_on_unknown: true }, '19 h 00'), /par prudence/);
  assert.equal(capAlert({ ...cap, error: 'illisible' }, '19 h 00'), 'illisible');
});

test('l’arrêt dit combien, sans promettre ce que la pause ne fait pas', () => {
  assert.equal(runningLine(0), 'Aucune session ne travaille pour Grimoire en ce moment.');
  assert.equal(runningLine(2), '2 sessions en cours à arrêter.');
  assert.equal(runningLine(1, true), '1 session est encore ouverte : aucun programme n’est coupé.');
  const said = stopLines(2, { blocked_by: '' }).join(' ');
  assert.match(said, /2 sessions travaillent.*ne lancera plus rien tout seul.*sauf celles qui ont pris une tâche/);
  assert.match(stopLines(1, { blocked_by: 'machine', author: 'le cockpit' }).join(' '), /déjà en place, posée par le cockpit/);
});

test('la limite ne dit que ce qu’elle retient', () => {
  assert.match(EFFECT, /ne commence plus de nouvelle tâche tout seul.*déjà commencées vont au bout/);
});

test('un compteur en retard sur les agents de Grimoire se dit', () => {
  const cap = { tokens_per_day: 1_000_000, used: 0, status: 'lower_bound', error: '' };
  assert.equal(
    plain(countedLine(cap, 1_200_000)),
    'Les agents de Grimoire ont consommé au moins 1,2 million de jetons, mais la limite n’en a rien compté : elle peut ne rien retenir.',
  );
  // Limite qui retient déjà : les deux nombres restent, sans dire qu'elle ne retient rien.
  for (const holding of [{ reached: true }, { holds_on_unknown: true }]) {
    const said = plain(countedLine({ ...cap, used: 1_100_000, ...holding }, 1_500_000));
    assert.match(said, /1,5 million de jetons, mais la limite n’en a compté que 1,1 million de jetons\.$/);
  }
  assert.match(plain(countedLine({ ...cap, used: 500 }, 1_200_000)), /n’en a compté que 500 jetons/);
  assert.equal(plain(countedLine({ ...cap, used: 500 }, 500)), 'Compté pour cette limite aujourd’hui : 500 jetons.');
});

test('rien trouvé n’est pas rien consommé', () => {
  assert.equal(headline(0, true), 'Rien trouvé pour aujourd’hui.');
});

test('l’interrupteur ne ment pas sur ce qu’il peut lever', () => {
  assert.deepEqual(switchState({ allowed: true, blocked_by: '' }), { on: true, label: 'Autorisés', disabled: false, elsewhere: false });
  assert.equal(switchState({ allowed: false, blocked_by: 'machine' }).disabled, false);
  assert.equal(switchState({ allowed: false, blocked_by: 'project' }).disabled, true);
  assert.equal(blockedProjectsLine(0), '');
  assert.equal(blockedProjectsLine(2), '2 projets restent bloqués de leur côté.');
});

test('aucun mot de spécialiste à l’écran', () => {
  const sources = ['web/workspace/depenses_logic.js', 'web/workspace/spaces/depenses.js']
    .map((path) => readFileSync(new URL(`../../${path}`, import.meta.url), 'utf8'))
    .join('\n');
  // Seuls les textes affichés : les chaînes qui portent une espace.
  const shown = [...sources.matchAll(/'([^'\n]* [^'\n]*)'|`([^`]* [^`]*)`/g)]
    .map((m) => (m[1] ?? m[2]).replace(/\$\{[^}]*\}/g, ''))
    .join('\n');
  assert.doesNotMatch(shown, /\b(quota|admission|disjoncteur|réservoir|tick|ledger|WIP|provider)\b/i);
});
