// Page Projets : ses mots, sans DOM (testés par `node --test`).

import { WAITING_SECTIONS } from './a-traiter-logic.js';

/** Ce qui attend dans un projet : au singulier, au pluriel, et sa couleur. */
const WAITING = {
  breaker: ['arrêt après des échecs', 'arrêts après des échecs', 'bad'],
  checkpoint: ['étape à valider', 'étapes à valider', 'warn'],
  question: ['question', 'questions', 'warn'],
  requirement_recette: ['résultat à accepter', 'résultats à accepter', 'warn'],
  proposal: ['proposition', 'propositions', 'warn'],
  review_blocked: ['tâche à vérifier', 'tâches à vérifier', 'warn'],
  pr_review: ['PR à revoir', 'PR à revoir', 'warn'],
  task_blocked: ['tâche bloquée', 'tâches bloquées', 'bad'],
  claim_orphaned: ['travail interrompu', 'travaux interrompus', 'warn'],
  service: ['service en échec', 'services en échec', 'bad'],
  unreadable: ['lecture impossible', 'lectures impossibles', 'bad'],
  probe_failed: ['vérification en échec', 'vérifications en échec', 'bad'],
};
const OTHER = ['chose à voir', 'choses à voir', 'warn'];

export const nameOf = ({ name, slug }) => name || slug;

/** `slug` → ce qui attend la personne dans ce projet, compté comme sur la page « À traiter ». */
export function waitingBySlug({ sections = [] }) {
  const map = new Map();
  for (const item of sections.filter(({ id }) => WAITING_SECTIONS.has(id)).flatMap(({ items = [] }) => items)) {
    const slug = item.project?.slug;
    if (slug) map.set(slug, [...(map.get(slug) || []), item]);
  }
  return map;
}

/** Une étiquette par sorte de chose, avec son compte ; ce qui est cassé d'abord. */
export function waitingWords(items) {
  const counts = new Map();
  for (const { kind } of items) counts.set(kind, (counts.get(kind) || 0) + 1);
  return [...counts].map(([kind, n]) => {
    const [one, many, tone] = WAITING[kind] || OTHER;
    return { tone, label: `${n} ${n > 1 ? many : one}` };
  }).sort((a, b) => (b.tone === 'bad') - (a.tone === 'bad'));
}

/** Où en est Grimoire dans un projet : `main` en mots simples, `detail` technique, `behind` quand une mise à jour l'attend. */
export function grimoireWords({ entry, health }) {
  const kit = health?.kit;
  if (!entry.exists) return { main: '—' };
  if (!entry.managed) return { main: 'pas installé' };
  if (!kit) return { main: 'lecture impossible' };
  if (!kit.scaffolded) return { main: 'pas installé' };
  const version = kit.aligned || kit.installed || 'version inconnue';
  if (kit.upToDate) return { main: 'à jour', detail: version };
  if (!kit.catalogAvailable) return { main: 'version non vérifiée', detail: version };
  return { main: 'mise à jour disponible', detail: `${version} · ${kit.behind} fichier${kit.behind > 1 ? 's' : ''} d’écart`, behind: true };
}

/** « il y a 3 h » ; « aucun » quand on n'a jamais eu de signe. */
export function relativeAge(minutes) {
  if (minutes == null) return 'aucun';
  if (minutes < 1) return 'à l’instant';
  if (minutes < 60) return `il y a ${Math.round(minutes)} min`;
  if (minutes < 60 * 24) return `il y a ${Math.round(minutes / 60)} h`;
  return `il y a ${Math.round(minutes / 60 / 24)} j`;
}

/** « 3 projets. Boulangerie attend quelque chose de toi. » `asking` : le nom de ceux qui attendent, nul tant qu'on ne sait pas. */
export function fleetSentence(count, asking, { failed = false } = {}) {
  const projects = `${count} projet${count > 1 ? 's' : ''}.`;
  if (failed) return `${projects} Ce qui t’attend n’a pas pu être lu.`;
  if (!asking) return `${projects} Lecture de ce qui t’attend…`;
  if (!asking.length) return `${projects} Rien ne t’attend.`;
  return `${projects} ${asking.length > 1 ? `${asking.length} attendent` : `${asking[0]} attend`} quelque chose de toi.`;
}
