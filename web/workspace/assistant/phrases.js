// Les mots de l'assistant : ce qu'il fait, ce qu'il demande, ce que ça a coûté. Des phrases simples, à la première
// personne. Aucun DOM : chaque phrase se teste.

import { VOICE_OFF } from '../voice.js';

/** Au-delà, la question est grosse, et il le dit. */
export const LONG_THOUGHT_S = 12;

/** Par nature d'action : « Je lis X » pendant qu'il la fait, « Je voudrais lire X » quand il demande. */
const VERBS = {
  read: ['Je lis', 'lire'],
  edit: ['Je modifie', 'modifier'],
  delete: ['Je supprime', 'supprimer'],
  move: ['Je déplace', 'déplacer'],
  search: ['Je cherche', 'chercher'],
  fetch: ['Je consulte', 'consulter'],
  execute: ['Je lance une commande', 'lancer cette commande'],
  think: ['Je confie une partie du travail à un autre assistant', 'confier une partie du travail à un autre assistant'],
};

/** Sur quoi porte l'action : un fichier, un site, ce qu'on cherche. Vide si on ne le sait pas. */
function objectOf(call) {
  const given = call.rawInput || {};
  if (call.kind === 'fetch') return given.url ? siteOf(given.url) : quoted(given.query);
  if (call.kind === 'search') return quoted(given.pattern || given.query);
  const path = call.locations && call.locations[0] ? call.locations[0].path : '';
  return path ? path.split('/').at(-1) : '';
}

const quoted = (text) => (text ? `« ${text} »` : '');

function siteOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return String(url); }
}

function sentence(call, form) {
  const verbs = VERBS[call.kind];
  if (!verbs) return '';
  const object = objectOf(call);
  if (call.kind === 'execute' || call.kind === 'think') return verbs[form];
  const bare = { read: 'un fichier', edit: 'un fichier', delete: 'un fichier', move: 'un fichier', search: 'dans le projet', fetch: 'une page web' };
  return `${verbs[form]} ${object || bare[call.kind]}`;
}

/** « Je lis notes.md » : ce qu'il est en train de faire. */
export function doing(call) {
  return sentence(call, 0) || `J'utilise un outil : ${call.title || 'sans nom'}`;
}

/** « Je voudrais modifier notes.md » : ce qu'il demande de pouvoir faire. Une demande déjà en question se pose telle quelle. */
export function wants(call) {
  const action = sentence(call, 1);
  if (action) return `Je voudrais ${action}`;
  return /\?\s*$/.test(call.title) ? call.title : `Je voudrais utiliser un outil : ${call.title || 'sans nom'}`;
}

/** Avant ses premiers mots : il arrive, il relit, il réfléchit. */
export function preparing(agent, seconds) {
  if (agent === 'resuming') return 'Je relis notre conversation…';
  if (agent !== 'ready') return 'J’arrive…';
  return seconds >= LONG_THOUGHT_S ? 'C’est une grosse question, je prends le temps d’y réfléchir…' : 'Je réfléchis…';
}

const CALL = {
  transcribe: 'Je transcris', think: 'Je réfléchis', speak: 'Je te réponds', ask: 'J’attends ta réponse',
};

/** Ce qui se passe dans l'appel. `left` : les secondes avant que le message parte ; `again` : je n'ai rien compris. */
export function onCall({ mode, left = 0, again = false, micOpen = false }) {
  if (left) return `J’envoie dans ${left} s`;
  if (mode !== 'listen') return CALL[mode] || '';
  if (!micOpen) return 'J’ouvre le micro'; // le navigateur demande peut-être la permission
  return again ? 'Je n’ai pas compris. Je t’écoute' : 'Je t’écoute';
}

const HUNG_UP = {
  focus: 'J’ai raccroché quand tu as quitté la fenêtre : le micro ne reste pas ouvert sans toi.',
  silence: 'J’ai raccroché : je n’entendais plus rien.',
  dialog: 'J’ai raccroché quand une fenêtre s’est ouverte : rien ne part derrière elle.',
};

/** Pourquoi l'appel s'est fini, quand ce n'est pas la personne qui a raccroché. */
export const hungUp = (reason) => HUNG_UP[reason] || '';

/** Pourquoi « Parler » n'est pas proposé. `reason` vient du serveur : elle dit aussi quoi faire sur cette machine. */
export const noVoice = (reason) => `Tu ne peux pas encore me parler à voix haute : ${reason}.${reason === VOICE_OFF
  ? ' Pour l’activer, demande-moi de le faire, ou écris « interaction.mode: voice » dans son fichier project-context.yaml.' : ''}`;

const STOPS = {
  cancelled: 'Tu m’as arrêté.',
  interrupted: 'J’ai été coupé avant la fin. Redis-moi « continue » pour que je reprenne.',
  max_tokens: 'J’ai atteint la longueur maximale d’une réponse. Dis-moi « continue » pour la suite.',
  max_turn_requests: 'J’ai fait beaucoup d’étapes d’un coup, je m’arrête là. Dis-moi « continue » pour la suite.',
  refusal: 'Je ne peux pas répondre à cette demande.',
  error: 'Je me suis arrêté sur une erreur.',
  noted: 'C’est noté.',
  left: 'J’ai laissé ton message aux agents. Leur réponse s’affichera ici.',
};

/** Pourquoi la réponse s'est arrêtée ; vide si elle est complète. */
export const stopped = (reason) => STOPS[reason] || '';

/** Le pilote a tranché à la place de la personne, qui l'avait autorisé. */
export const pilotDecided = (count) => (count > 1 ? `En ton absence, le pilote a pris ${count} décisions.` : 'En ton absence, le pilote a pris une décision.');

/** L'assistant propose de changer le pilote : lui ne le peut pas. */
export const pilotGesture = (wish) => (wish === 'on' ? 'Pour activer le pilote, il me faut ton accord.' : 'Pour couper le pilote, il me faut ton accord.');

export function duration(ms) {
  const seconds = Math.max(0, Math.round(ms / 1000));
  return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${String(seconds % 60).padStart(2, '0')}`;
}

/** Ce qu'une réponse a coûté : durée, jetons, et qui paie (`billing` : `quota`, `api` ou vide si on l'ignore). */
export function bill(exchange, billing) {
  const facts = [];
  if (exchange.startedAt !== null && exchange.endedAt !== null) facts.push(duration(exchange.endedAt - exchange.startedAt));
  if (exchange.tokens) facts.push(`${exchange.tokens.toLocaleString('fr-FR')} jetons`);
  if (exchange.tokens && billing === 'quota') facts.push('compris dans ton abonnement');
  if (exchange.cost && billing === 'api') facts.push(`payé à l’usage : ${money(exchange.cost)}`);
  return facts.join(' · ');
}

function money(dollars) {
  return dollars < 0.01 ? 'moins de 0,01 $' : `${dollars.toLocaleString('fr-FR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} $`;
}

const WINDOWS = { five_hour: 'de 5 heures', seven_day: 'de la semaine', seven_day_opus: 'de la semaine pour Opus', seven_day_sonnet: 'de la semaine pour Sonnet' };

/** La limite d'utilisation, seulement quand elle compte : bientôt atteinte ou atteinte. Vide sinon. */
export function limitNotice(limits) {
  if (!limits || !limits.status || limits.status === 'allowed') return '';
  const name = `limite ${WINDOWS[limits.window] || 'd’utilisation'}`;
  const back = limits.resets_at ? `, retour ${momentOf(limits.resets_at)}` : '';
  if (limits.status === 'rejected') return `Tu as atteint ta ${name}${back}.`;
  const used = limits.utilization ? ` : ${Math.round(limits.utilization * 100)} % utilisés` : '';
  return `Tu approches de ta ${name}${used}${back}.`;
}

function momentOf(epochSeconds) {
  const at = new Date(epochSeconds * 1000);
  const time = at.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
  return at.toDateString() === new Date().toDateString() ? `à ${time}` : `${at.toLocaleDateString('fr-FR', { weekday: 'long' })} à ${time}`;
}

/** « claude-opus-5-6[1m] » devient « Opus 5.6 » ; un nom inconnu reste tel quel. */
export function modelName(id) {
  const found = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?!\d)/.exec(id || '');
  if (!found) return id || '';
  const [, family, major, minor] = found;
  return `${family[0].toUpperCase()}${family.slice(1)} ${major}${minor ? `.${minor}` : ''}`;
}

/** Une réponse courte se dit en grand ; une longue, une liste ou du code se lisent en colonne. */
export function needsReading(texts) {
  const whole = texts.join('\n\n');
  return whole.length > 320 || /^(#{1,3} |```|[-*] |\d+\. |\|)/m.test(whole);
}
