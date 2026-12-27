// « À traiter » : chaque élément dit pourquoi il est là, sans nom de mécanique.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { FALLBACK, KINDS, reasonWords, summaryWords, titleWords } from '../../web/workspace/spaces/a-traiter-logic.js';

test('ce qui manque avant de clore se dit comme sur la page Travail, sans code ni commande', () => {
  const item = {
    kind: 'review_blocked', title: 'Relire le menu', reason: 'review.receipt_missing — aucun reçu de revue',
    ref: { refusals: [
      { evidence: 'review.receipt_missing', reason: 'aucun reçu de revue', remedy: 'grimoire task review X' },
      { evidence: 'inconnue', reason: 'la liste est vide' },
    ] },
  };
  assert.equal(reasonWords(item), 'Il manque une relecture. La liste est vide');
  item.ref.refusals.pop();
  assert.equal(reasonWords(item), 'Le travail est fini, il reste à vérifier.');
  assert.equal(titleWords(item), 'Relire le menu');
});

test('deux contrôles qui demandent la même chose ne le disent qu’une fois', () => {
  const refusals = ['review.receipt_missing', 'review_gate', 'evidence_gate'].map((evidence) => ({ evidence, reason: '' }));
  assert.equal(reasonWords({ kind: 'review_blocked', ref: { refusals } }),
    'Il manque une relecture. Les preuves ne couvrent pas tout ce qui est attendu');
});

test('un refus sans liste garde la raison du serveur', () => {
  assert.equal(reasonWords({ kind: 'review_blocked', reason: 'verdict illisible', ref: {} }), 'verdict illisible');
  assert.equal(reasonWords({ kind: 'task_blocked', reason: 'Il manque la photo' }), 'Il manque la photo');
  assert.equal(reasonWords({ kind: 'question' }), '');
});

test('une mise à jour arrêtée, une session perdue, un projet en retard se comprennent', () => {
  const stopped = { kind: 'checkpoint', title: 'project-upgrade : checkpoint « destructive »', ref: { blueprint: 'project-upgrade' } };
  assert.equal(titleWords(stopped), 'Mise à jour de Grimoire');
  assert.equal(reasonWords(stopped), 'Arrêtée à une étape qui demande ton accord.');
  assert.equal(titleWords({ kind: 'checkpoint', ref: { blueprint: 'revue-hebdo' } }), 'Suite de travail « revue-hebdo »');
  assert.equal(reasonWords({ kind: 'claim_orphaned', reason: 'claim expiré' }), 'Plus personne n’y travaille : la session s’est arrêtée en route.');
  assert.equal(titleWords({ kind: 'kit_behind', title: 'kit en retard' }), 'Grimoire n’est pas à jour dans ce projet');
  assert.equal(reasonWords({ kind: 'kit_behind', ref: { behind: 1 } }), '1 fichier à mettre à jour');
  assert.equal(reasonWords({ kind: 'kit_behind', ref: { behind: 12 } }), '12 fichiers à mettre à jour');
});

test('un projet disparu ne se dit pas comme un projet illisible', () => {
  const gone = { kind: 'unreadable', title: 'projet illisible', reason: 'dossier introuvable : /x', ref: { missing: true } };
  assert.equal(titleWords(gone), 'Ce projet est introuvable');
  assert.equal(reasonWords(gone), 'Son dossier a été déplacé ou supprimé.');
  const mute = { ...gone, ref: { missing: false } };
  assert.equal(titleWords(mute), 'Les tâches de ce projet n’ont pas pu être lues');
  assert.equal(reasonWords(mute), 'Grimoire n’arrive pas à lire sa liste.');
});

test('le sous-titre compte ce qui attend la personne, sans classer', () => {
  const sections = (counts) => Object.entries(counts).map(([id, count]) => ({ id, count }));
  assert.equal(summaryWords(sections({ decide: 2, review: 1, unblock: 1, repair: 1, maintain: 3 })), '5 choses t’attendent · 3 sans urgence');
  assert.equal(summaryWords(sections({ unblock: 1 })), 'Une chose t’attend');
  assert.equal(summaryWords(sections({ maintain: 2, resolved: 4 })), '2 sans urgence');
  assert.equal(summaryWords([]), '');
});

test('aucun mot de mécanique dans les libellés', () => {
  for (const { word, action } of [...Object.values(KINDS), FALLBACK]) {
    assert.doesNotMatch(`${word} ${action}`, /checkpoint|claim|sonde|kit|gate|run/i);
  }
});
