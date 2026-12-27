// Les mots de l'assistant : ce qu'il fait, ce qu'il demande, ce que ça a coûté. Des phrases simples, à la première
// personne. Aucun DOM : chaque phrase se teste.

import { tokensText } from '../depenses_logic.js';

/** Au-delà, la question est grosse, et il le dit. */
export const LONG_THOUGHT_S = 12;

/** Par nature d'action : « Je lis X » pendant qu'il la fait, « Je voudrais lire X » quand il demande. */
const VERBS = {
  read: ['Je lis', 'lire'],
  edit: ['Je modifie', 'modifier'],
  create: ['J’écris', 'créer'],
  replace: ['J’écris', 'remplacer tout le contenu de'],
  delete: ['Je supprime', 'supprimer'],
  move: ['Je déplace', 'déplacer'],
  search: ['Je cherche', 'chercher'],
  fetch: ['Je consulte', 'consulter'],
  execute: ['Je lance une commande', 'lancer une commande sur ton ordinateur'],
  think: ['Je confie une partie du travail à un autre assistant', 'confier une partie du travail à un autre assistant'],
};

/** Leur phrase ne dit pas sur quoi elles portent : la commande, ou la consigne, se lit à part. */
const UNNAMED = new Set(['execute', 'think']);

/** Sur quoi porte l'action : un fichier, un site, ce qu'on cherche. Vide si on ne le sait pas. */
function objectOf(call) {
  const given = call.rawInput || {};
  if (call.kind === 'fetch') return given.url ? siteOf(given.url) : quoted(given.query);
  if (call.kind === 'search') return quoted(given.pattern || given.query);
  const diffs = diffsOf(call);
  const paths = [...new Set((diffs.length ? diffs : call.locations || []).map((place) => place.path).filter(Boolean))];
  return paths.length > 1 ? `${paths.length} fichiers` : (paths[0] || '').split(/[\\/]/).at(-1);
}

const diffsOf = (call) => (Array.isArray(call.content) ? call.content.filter((item) => item.type === 'diff') : []);

/** Une écriture ne dit pas d'elle-même si elle retouche, crée ou remplace : `oldText` absent, le fichier n'existait pas. */
function natureOf(call) {
  if (call.replaces) return 'replace';
  const diffs = diffsOf(call);
  return call.kind === 'edit' && diffs.length && diffs.every((diff) => diff.oldText == null) ? 'create' : call.kind;
}

const quoted = (text) => (text ? `« ${text} »` : '');

function siteOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return String(url); }
}

function sentence(call, form) {
  const nature = natureOf(call);
  const verbs = VERBS[nature];
  if (!verbs) return '';
  if (UNNAMED.has(nature)) return verbs[form];
  const bare = { search: 'dans le projet', fetch: 'une page web' };
  return `${verbs[form]} ${objectOf(call) || bare[nature] || 'un fichier'}`;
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

/** `wants` suffit-il à comprendre l'action ? Il lui faut les mots de l'agent, ou un geste connu sur une chose nommée. */
export const isNamed = (call) => Boolean(call.title || (VERBS[natureOf(call)] && !UNNAMED.has(call.kind) && objectOf(call)));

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

/** Ce qui se télécharge pour entendre la personne : son poids, et son nom quand c'est le projet qui l'a choisi. */
function whatComes({ download_mb: size, model, from_project: fromProject }) {
  const weight = size ? `environ ${size} Mo` : 'un modèle dont je ne connais pas le poids';
  return fromProject ? `«\u00a0${model}\u00a0», que demande ce projet : ${weight}` : weight; // espaces insécables : le nom ne se coupe pas
}

/**
 * Où en est la voix, d'après ce qu'en dit le serveur (`voice/config`) : `on` prête, `off` il manque l'accord de la personne,
 * `engine` un module à installer, `preparing` un téléchargement en cours, `failed` un téléchargement raté, `blocked` autre
 * chose, que dit le serveur. `text` l'explique, et dit quoi faire.
 */
export function voiceStage({ available, mode, reason, setup }) {
  if (available) return { stage: 'on', text: 'La voix est activée : clique sur « Parler » et parle-moi comme au téléphone.' };
  if (setup.preparing) return { stage: 'preparing', text: 'Je me prépare à t’entendre : je télécharge de quoi t’écouter, une seule fois. Tu peux m’écrire en attendant.' };
  if (setup.missing === 'engine') {
    return { stage: 'engine', text: 'Pour t’entendre, il me manque un module. Lance cette commande dans un terminal, sur l’ordinateur où tourne Grimoire, puis reviens ici.' };
  }
  if (setup.missing && setup.failure) return { stage: 'failed', text: `Le téléchargement n’a pas marché : ${setup.failure}.` };
  if (setup.missing) return { stage: 'off', text: `Active la voix et parle-moi comme au téléphone. Je télécharge d’abord ${whatComes(setup)}, une seule fois.` };
  if (mode !== 'voice') return { stage: 'off', text: 'Active la voix et parle-moi comme au téléphone.' };
  return { stage: 'blocked', text: `Tu ne peux pas encore me parler à voix haute : ${reason}.` };
}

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

/** Le pilote automatique a tranché à la place de la personne, qui l'avait autorisé. */
export const pilotDecided = (count) => `En ton absence, le pilote automatique a pris ${count > 1 ? `${count} décisions` : 'une décision'}.`;

/** L'assistant propose de changer le pilote automatique : lui ne le peut pas. */
export const pilotGesture = (wish) => `Pour ${wish === 'on' ? 'activer' : 'couper'} le pilote automatique, il me faut ton accord.`;

/** Une question du pilote automatique : de quel travail elle vient, pourquoi il ne répond pas lui-même, et ce qu'il choisirait. */
export function askedFor({ task_title: task, why, kept, recommended }) {
  return [task && `Pour la tâche « ${task} ».`, why, kept && `Je te le demande parce que : ${kept}.`, recommended && `Recommandé : ${recommended}`].filter(Boolean);
}

/** Une autre conversation qui a quelque chose à dire pendant qu'on est sur celle-ci. */
export function sayElsewhere({ project, signal }) {
  const says = { waiting: 'attend ta réponse', answering: 'répond encore', done: 'a répondu', stopped: 's’est arrêté' };
  return `L’assistant de « ${project} » ${says[signal]}.`;
}

export function duration(ms) {
  const seconds = Math.max(0, Math.round(ms / 1000));
  return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${String(seconds % 60).padStart(2, '0')}`;
}

/** Ce qu'une réponse a coûté : durée, jetons, et qui paie, quand on le sait. */
export function bill({ startedAt, endedAt, tokens, cost, paidBy }) {
  const facts = [];
  if (startedAt !== null && endedAt !== null) facts.push(duration(endedAt - startedAt));
  if (tokens) facts.push(`${tokens.toLocaleString('fr-FR')} jetons`);
  if (tokens && paidBy === 'quota') facts.push('compris dans ton abonnement');
  if (paidBy === 'overage') facts.push(`en plus de ton abonnement${cost ? ` : ${money(cost)}` : ''}`);
  if (cost && paidBy === 'api') facts.push(`payé à l’usage : ${money(cost)}`);
  return facts.join(' · ');
}

function money(dollars) {
  return dollars < 0.01 ? 'moins de 0,01 $' : `${dollars.toLocaleString('fr-FR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} $`;
}

const WINDOWS = { five_hour: 'de 5 heures', seven_day: 'de la semaine', seven_day_opus: 'de la semaine pour Opus', seven_day_sonnet: 'de la semaine pour Sonnet' };

/** La limite d'utilisation, seulement quand elle compte : bientôt atteinte ou atteinte. Vide sinon, ou une fois passée. */
export function limitNotice(limits, now = Date.now()) {
  if (!limits || (limits.resets_at && limits.resets_at * 1000 <= now)) return '';
  if (limits.overage) return 'Ton abonnement est épuisé : ce que je fais maintenant se paie en plus.';
  if (!limits.status || limits.status === 'allowed') return '';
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

/** Aucun des assistants du projet n'est là. `found` : le nom de ceux que cette machine a quand même. */
export function nobodyHere(found) {
  if (!found.length) return 'Il me faut un assistant installé sur cette machine, comme Claude Code.';
  return `J’ai trouvé ${found.join(' et ')} sur cette machine : ${found.length > 1 ? 'avec qui veux-tu parler' : 'tu veux lui parler'} ?`;
}

/** « Ce que j'ai fait : 3 actions, dont 1 ratée ». */
export function whatWasDone(count, failed) {
  const actions = count > 1 ? `${count} actions` : '1 action';
  const missed = failed > 1 ? 'ratées' : 'ratée';
  return `Ce que j’ai fait : ${actions}${failed ? `, ${count > 1 ? `dont ${failed} ${missed}` : missed}` : ''}`;
}

/** La ligne du bas au repos : ce qui se passe, et ce que ça a coûté aujourd'hui (rien tant que rien n'a été consommé). */
export function restLine({ voice = false, tokens = 0 }) {
  const idle = `Je ne démarre que quand tu m’écris${voice ? ' ou me parles' : ''}.`;
  return tokens > 0 ? `${idle} Aujourd’hui : ${tokensText(tokens)}.` : idle;
}

/** Une réponse courte se dit en grand ; une longue, en plusieurs passages, une liste ou du code se lisent en colonne. */
export function needsReading(texts) {
  const whole = texts.join('\n\n');
  return whole.length > 320 || texts.length > 3 || /^(#{1,3} |```|[-*] |\d+\. |\|)/m.test(whole);
}
