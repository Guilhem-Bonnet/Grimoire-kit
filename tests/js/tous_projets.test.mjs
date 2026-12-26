// « Tous les projets » : ce qui t'attend dans chacun, où en est Grimoire, lequel choisir, où ranger le suivant.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { choiceName, openable } from '../../web/workspace/project_choice.js';
import { fleetSentence, grimoireWords, relativeAge, waitingBySlug, waitingWords } from '../../web/workspace/spaces/flotte-logic.js';
import { folderName, folderSentence, usualFolder } from '../../web/workspace/spaces/nouveau-projet-logic.js';
import { isAsleep, rowSentence } from '../../web/workspace/spaces/pilotage-logic.js';

const item = (kind, slug) => ({ kind, project: { slug } });

test('la phrase d’en-tête dit combien de projets, et qui attend la personne', () => {
  assert.equal(fleetSentence(3), '3 projets. Lecture de ce qui t’attend…');
  assert.equal(fleetSentence(1, []), '1 projet. Rien ne t’attend.');
  assert.equal(fleetSentence(3, ['Boulangerie']), '3 projets. Boulangerie attend quelque chose de toi.');
  assert.equal(fleetSentence(3, ['Boulangerie', 'Voyages']), '3 projets. 2 attendent quelque chose de toi.');
  assert.equal(fleetSentence(3, null, { failed: true }), '3 projets. Ce qui t’attend n’a pas pu être lu.');
});

test('ce qui attend se compte comme sur la page « À traiter » : ni l’entretien, ni ce qui est réglé', () => {
  const waiting = waitingBySlug({ sections: [
    { id: 'decide', items: [item('question', 'a'), item('question', 'a'), item('requirement_recette', 'a')] },
    { id: 'unblock', items: [item('task_blocked', 'a')] },
    { id: 'review', items: [item('pr_review', 'b')] },
    { id: 'maintain', items: [item('kit_behind', 'c')] },
    { id: 'resolved', items: [item('service_resolved', 'c')] },
  ] });
  assert.deepEqual([...waiting.keys()], ['a', 'b']);
  assert.deepEqual(waitingWords(waiting.get('a')).map(({ label }) => label), ['1 tâche bloquée', '2 questions', '1 résultat à accepter']);
  assert.deepEqual(waitingWords(waiting.get('b')), [{ tone: 'warn', label: '1 PR à revoir' }]);
});

test('une sorte de chose que la page ne connaît pas encore se voit quand même', () => {
  assert.deepEqual(waitingWords([item('nouveau', 'a'), item('nouveau', 'a')]), [{ tone: 'warn', label: '2 choses à voir' }]);
});

test('où en est Grimoire : des mots simples, la version en détail', () => {
  const words = (kit, entry = {}) => grimoireWords({ entry: { exists: true, managed: true, ...entry }, health: kit && { kit } });
  const kit = { scaffolded: true, catalogAvailable: true, aligned: '3.62.0', upToDate: true, behind: 0 };
  assert.deepEqual(words(kit), { main: 'à jour', detail: '3.62.0' });
  assert.deepEqual(words({ ...kit, upToDate: false, behind: 24 }), { main: 'mise à jour disponible', detail: '3.62.0 · 24 fichiers d’écart', behind: true });
  assert.equal(words({ ...kit, upToDate: false, catalogAvailable: false }).main, 'version non vérifiée');
  assert.equal(words({ ...kit, scaffolded: false }).main, 'pas installé');
  assert.equal(words(null, { managed: false }).main, 'pas installé');
  assert.equal(words(null).main, 'lecture impossible');
  assert.equal(words(null, { exists: false }).main, '—');
});

test('le dernier signe de vie, à l’échelle qui parle', () => {
  assert.deepEqual([null, 0.2, 12, 180, 60 * 24 * 3].map(relativeAge), ['aucun', 'à l’instant', 'il y a 12 min', 'il y a 3 h', 'il y a 3 j']);
});

test('« Quel projet ? » ne propose pas un dossier disparu, et distingue deux projets du même nom', () => {
  const projects = [{ slug: 'site', name: 'Site', path: '/a/site' }, { slug: 'site-2', name: 'Site', path: '/b/site' }, { slug: 'photos', exists: true }];
  assert.deepEqual(projects.map((project) => choiceName(project, projects)), ['Site (/a/site)', 'Site (/b/site)', 'photos']);
  assert.deepEqual(openable([...projects, { slug: 'parti', exists: false }, { slug: 'muet', missing: true }]), projects);
});

test('« Nouveau projet » propose de le ranger avec les autres', () => {
  assert.equal(usualFolder([{ path: '/home/moi/Projets/a' }, { path: '/srv/b' }, { path: '/home/moi/Projets/c' }]), '/home/moi/Projets/');
  assert.equal(usualFolder([{ path: 'C:\\Users\\moi\\Projets\\a' }]), 'C:\\Users\\moi\\Projets\\');
  assert.equal(usualFolder([]), '~/Projets/');
  assert.equal(usualFolder([{ path: '/seul' }, {}]), '~/Projets/', 'jamais à la racine du disque');
});

test('le nom du dossier vient du nom du projet, sans accent ni espace', () => {
  assert.equal(folderName('Site de la boulangerie'), 'site-de-la-boulangerie');
  assert.equal(folderName('  L’Œuvre d’été n°2 ! '), 'l-oeuvre-d-ete-n-2');
  assert.equal(folderName('../..'), '');
});

test('« ce que Grimoire lance tout seul » : rien, tant que ni minuteur, ni pilote, ni mandat', () => {
  const authority = { autopilot: { active: false }, mandate: { active: false } };
  const row = { state: 'actif', sentence: 'phrase du serveur', timer: { installed: false }, authority };
  assert.equal(rowSentence(row), 'Rien ne s’y lance tout seul.');
  for (const change of [
    { timer: { installed: true } }, { authority: { ...authority, mandate: { active: true } } }, { authority: { ...authority, autopilot: { active: true } } },
    { authority: { error: 'illisible' } }, { authority: undefined },
  ]) {
    assert.equal(isAsleep({ ...row, ...change }), false, JSON.stringify(change));
  }
  assert.equal(rowSentence({ ...row, timer: { installed: true } }), 'Des tâches peuvent s’y lancer toutes seules.');
  assert.equal(rowSentence({ ...row, state: 'pause' }), 'phrase du serveur');
});

test('où le projet sera rangé se dit en une phrase, sans chemin', () => {
  const say = 'Il sera rangé dans « Projets », dossier « site-de-la-boulangerie ».';
  assert.equal(folderSentence('~/Projets/site-de-la-boulangerie'), say);
  assert.equal(folderSentence('/home/moi/Projets/site-de-la-boulangerie'), say);
  assert.equal(folderSentence('C:\\Users\\moi\\Projets\\site-de-la-boulangerie'), say);
  assert.equal(folderSentence('~/Projets/'), 'Il sera rangé dans « Projets ».');
  assert.equal(folderSentence('D:\\Projets\\'), 'Il sera rangé dans « Projets ».');
});
