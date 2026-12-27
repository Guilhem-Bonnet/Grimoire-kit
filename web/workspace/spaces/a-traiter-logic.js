// « À traiter » : les mots de chaque élément et sa raison, sans jargon. Pur, sans DOM (testé par `node --test`).
// Le texte complet du serveur reste dans le détail, avec les détails techniques.

import { awaitsReview, missingWords } from './travail-logic.js';

/** Ces motifs répètent leur section ou leur titre : leur pastille ne dit rien de plus. */
export const ALREADY_SAID = ['à vérifier', 'tâche bloquée', 'projet illisible', 'message non lu'];

/** Chaque type d'élément (`workspace_attention.KINDS`) : son icône, son mot,
 *  le verbe de son action en ligne. Un type inconnu prend `FALLBACK`. */
export const KINDS = {
  breaker: { word: 'lancements bloqués après trop d’échecs', icon: 'stop', tone: 'bad', action: 'Refermer' },
  checkpoint: { word: 'étape à valider', icon: 'gate', tone: 'warn', action: 'Examiner' },
  question: { word: 'question', icon: 'chat', tone: 'warn', action: 'Répondre' },
  proposal: { word: 'proposition', icon: 'agent', tone: 'warn', action: 'Examiner' },
  pr_review: { word: 'PR à revoir', icon: 'pr', tone: '', action: 'Revoir' },
  review_blocked: { word: 'à vérifier', icon: 'scale', tone: 'warn', action: 'Vérifier' },
  task_blocked: { word: 'tâche bloquée', icon: 'stop', tone: 'bad', action: 'Débloquer' },
  directive_unacked: { word: 'message non lu', icon: 'bell', tone: 'warn', action: 'Voir le message' },
  claim_orphaned: { word: 'travail interrompu', icon: 'terminal', tone: '', action: 'Reprendre' },
  service: { word: 'service', icon: 'server', tone: 'bad', action: 'Voir le service' },
  unreadable: { word: 'projet illisible', icon: 'alert', tone: 'bad', action: 'Voir les projets' },
  probe_failed: { word: 'vérification en échec', icon: 'pulse', tone: 'bad', action: 'Voir le détail' },
  kit_behind: { word: 'mise à jour', icon: 'seal', tone: '', action: 'Mettre à jour' },
  service_resolved: { word: 'résolu', icon: 'check', tone: 'ok', action: 'Voir' },
  // Hygiène de la mémoire (P25) : l'action ouvre Savoir › Santé et carte sur le constat.
  memory_quality: { word: 'mémoire en alerte', icon: 'i-mem-entry', tone: 'warn', action: 'Voir la santé' },
  memory_contradiction: { word: 'contradiction', icon: 'i-mem-contradict', tone: 'warn', action: 'Voir la santé' },
  memory_orphan_supersession: { word: 'remplaçant introuvable', icon: 'i-mem-supersede', tone: '', action: 'Voir la santé' },
  memory_parity_drift: { word: 'recherche en retard', icon: 'i-store-graph', tone: '', action: 'Voir la santé' },
  codegraph_stale: { word: 'carte du code périmée', icon: 'code', tone: '', action: 'Voir la santé' },
  shared_aging: { word: 'habitude à reconfirmer', icon: 'i-mem-shared', tone: '', action: 'Voir la santé' },
};
export const HYGIENE = new Set(['memory_quality', 'memory_contradiction', 'memory_orphan_supersession',
  'memory_parity_drift', 'codegraph_stale', 'shared_aging']);
export const FALLBACK = { word: 'élément', icon: 'info', tone: '', action: 'Ouvrir' };

/** Les sections de l'API où quelque chose attend la personne. Les autres peuvent attendre, ou sont déjà réglées. */
export const WAITING_SECTIONS = new Set(['decide', 'review', 'unblock', 'repair']);

/** « 2 choses t’attendent · 3 sans urgence » ; vide quand il n'y a rien. *sections* : celles de l'API, avec leur compte. */
export function summaryWords(sections) {
  const count = (keeps) => sections.filter(keeps).reduce((sum, section) => sum + (section.count || 0), 0);
  const waiting = count(({ id }) => WAITING_SECTIONS.has(id));
  const later = count(({ id }) => id === 'maintain');
  return [
    waiting && (waiting > 1 ? `${waiting} choses t’attendent` : 'Une chose t’attend'),
    later && `${later} sans urgence`,
  ].filter(Boolean).join(' · ');
}

/** Le titre : celui du serveur, sauf quand il nomme une mécanique. */
export function titleWords(item) {
  if (item.kind === 'checkpoint') {
    const name = (item.ref && item.ref.blueprint) || '';
    return !name || name === 'project-upgrade' ? 'Mise à jour de Grimoire' : `Suite de travail « ${name} »`;
  }
  if (item.kind === 'kit_behind') return 'Grimoire n’est pas à jour dans ce projet';
  if (item.kind === 'unreadable') return item.ref?.missing ? 'Ce projet est introuvable' : 'Les tâches de ce projet n’ont pas pu être lues';
  return item.title || '';
}

/** Pourquoi l'élément est là. Ce qui manque avant de clore se dit comme sur la page Travail. */
export function reasonWords(item) {
  const ref = item.ref || {};
  if (item.kind === 'review_blocked' && ref.refusals && ref.refusals.length) {
    if (ref.refusals.every((refusal) => awaitsReview(refusal.evidence))) return 'Le travail est fini, il reste à vérifier.';
    return [...new Set(ref.refusals.map((refusal) => missingWords(refusal.evidence, refusal.reason)))].join('. ');
  }
  if (item.kind === 'claim_orphaned') return 'Plus personne n’y travaille : la session s’est arrêtée en route.';
  if (item.kind === 'checkpoint') return 'Arrêtée à une étape qui demande ton accord.';
  if (item.kind === 'unreadable') return ref.missing ? 'Son dossier a été déplacé ou supprimé.' : 'Grimoire n’arrive pas à lire sa liste.';
  if (item.kind === 'kit_behind' && ref.behind) return `${ref.behind} fichier${ref.behind > 1 ? 's' : ''} à mettre à jour`;
  return item.reason || '';
}
