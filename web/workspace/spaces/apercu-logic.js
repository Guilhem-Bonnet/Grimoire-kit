// Vue d'ensemble d'un projet : les phrases du haut de page (logique pure, testée par `node --test`).

import { appliedPause, clockText } from './pilotage-logic.js';

const plural = (n, one, many) => `${n} ${n > 1 ? many : one}`;

/** Les colonnes du tableau (`sheet.taskCounts`) dans les mots de la page Travail. */
export function tasksOf(counts) {
  const n = (column) => (counts && counts[column]) || 0;
  return { todo: n('proposed') + n('ready'), inProgress: n('in_progress'), blocked: n('blocked'), review: n('review') };
}

/** La phrase d'état : une seule, la plus importante d'abord. `tasks` : `{ inProgress, blocked }`. */
export function phraseEtat(pilotage, tasks) {
  if (!pilotage) return 'Impossible de savoir si tout va bien : la lecture a échoué.';
  const { breaker, pause, timer } = pilotage;
  if (breaker && breaker.open) {
    return breaker.failures > 0 ? `Bloqué après ${plural(breaker.failures, 'échec', 'échecs')} de suite.` : 'Les lancements sont bloqués.';
  }
  const flag = appliedPause(pause);
  if (flag) {
    const at = clockText(flag.since);
    return at ? `En pause depuis ${at}.` : 'En pause.';
  }
  const { inProgress = 0, blocked = 0 } = tasks || {};
  if (blocked) return blocked > 1 ? `${blocked} tâches sont bloquées.` : 'Une tâche est bloquée.';
  if (inProgress) return `${plural(inProgress, 'tâche', 'tâches')} en cours.`;
  return timer && timer.installed
    ? 'Tout va bien. Des tâches se lancent toutes seules.'
    : 'Tout va bien. Rien ne se lance tout seul : Grimoire attend tes demandes.';
}

/** « 2 à faire, 1 en cours, 1 à vérifier » ; vide quand il n'y a rien. */
export function phraseTaches(tasks) {
  const { todo = 0, inProgress = 0, blocked = 0, review = 0 } = tasks || {};
  return [
    [todo, 'à faire'], [inProgress, 'en cours'], [blocked, blocked > 1 ? 'bloquées' : 'bloquée'], [review, 'à vérifier'],
  ].filter(([n]) => n).map(([n, word]) => `${n} ${word}`).join(', ');
}

/** Ce que Grimoire a à dire de lui-même ; `action` : il y a une mise à jour à regarder. */
export function kitPhrase(kit, { pending = false } = {}) {
  if (!kit) return { text: 'Impossible de lire l’état de Grimoire ici.' };
  if (!kit.scaffolded) return { text: 'Grimoire n’est pas installé dans ce projet.' };
  if (pending) return { text: 'Une mise à jour attend ta décision.' };
  if (!kit.upToDate) return { text: 'Une mise à jour est disponible.', action: true };
  return { text: 'Grimoire est à jour.' };
}

// ── Statut du kit : aligné (contenu à jour) ≠ installé (CLI qui tourne) ─────
//
// `kit.upToDate` dit qu'aucun fichier livré n'a de révision plus récente au
// catalogue — l'invariant qui compte pour l'utilisateur. `kit.aligned` est la
// version qui a écrit ce contenu, `kit.installed` la version du CLI qui vient
// de répondre : deux nombres différents pour une même raison saine (un fichier
// n'a pas changé depuis 3.36.0 alors que le CLI est passé en 3.38.0, cf.
// project_health.py:kit_alignment). Affirmer « à jour » à côté de deux
// versions différentes se lit comme une contradiction (#288) ; « aligné »
// reste vrai dans les deux cas, « à jour » n'est employé que quand les deux
// versions coïncident réellement.
export function kitStatus(kit) {
  if (!kit || !kit.scaffolded) {
    return { word: kit ? 'non initialisé' : 'indisponible', dot: kit ? 'warn' : null };
  }
  if (!kit.upToDate) {
    return { word: `en retard (${kit.behind})`, dot: 'warn' };
  }
  if (kit.aligned && kit.installed && kit.aligned !== kit.installed) {
    return { word: 'aligné', dot: 'ok' };
  }
  return { word: 'à jour', dot: 'ok' };
}

// ── Trois versions du kit, quand elles diffèrent (issue #510 point 4c) ─────
//
// `kit.aligned` (contenu du projet) et `kit.installed` (CLI qui vient de
// répondre, ici le serveur cockpit) ne disent rien de l'outil qui gouverne
// vraiment le projet au quotidien — un pipx séparé peut être plus vieux sans
// qu'aucun des deux autres chiffres ne le montre. `kit.projectTool` (server
// side : `.venv/bin/grimoire` ou `project-context.yaml` `tool:`) porte cette
// troisième version, ou `null` quand le projet ne déclare rien de vérifiable.
export function projectToolLine(kit) {
  if (!kit || !kit.aligned) return null;
  const known = [kit.aligned, kit.installed, kit.projectTool].filter(Boolean);
  const distinct = new Set(known);
  // Deux déclencheurs, l'un suffit : `aligned` et `installed` divergent déjà
  // (le cas générique — un projet pas encore aligné sur le serveur cockpit),
  // ou l'outil déclaré par le projet ajoute une 3e valeur distincte (le cas
  // réel de l'issue : cockpit et projet d'accord sur le kit, pipx en retard
  // sans que rien d'autre ne le montre). Sans l'un des deux, rien à ajouter —
  // afficher « inconnu » sur chaque projet sans `.venv` dédié serait du bruit.
  const alreadyDivergent = Boolean(kit.installed) && kit.aligned !== kit.installed;
  const toolAddsDivergence = Boolean(kit.projectTool) && distinct.size > 1;
  if (!alreadyDivergent && !toolAddsDivergence) return null;
  const toolWord = kit.projectTool
    ? kit.projectTool
    : 'inconnu, vérifiez `grimoire --version` dans le projet';
  return `outil du projet : ${toolWord}`;
}
