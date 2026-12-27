// Ce que la page Travail dit d'une tâche, en mots simples. Pur, sans DOM : les
// mêmes phrases pour tout le monde, que les détails techniques soient affichés
// ou non (ils ajoutent des informations, ils ne changent pas les mots).

const SIMPLE_VIEWS = new Set(['board4', 'liste']);
/** Une vue de spécialiste n'a son onglet que si elle est ouverte (lien profond). */
export const isTechnicalView = (id, active) => !SIMPLE_VIEWS.has(id) && id !== active;

export const urgentPriority = (task) => ['high', 'critical'].includes(task.effective_priority);

/** « il y a 2 h » ; vide quand la date manque ou ne se lit pas. */
export function sinceWords(iso, now = Date.now()) {
  const ms = now - Date.parse(iso || '');
  if (Number.isNaN(ms)) return '';
  const minutes = Math.round(ms / 60000);
  if (minutes < 1) return 'à l’instant';
  if (minutes < 60) return `il y a ${minutes} min`;
  const hours = Math.round(minutes / 60);
  return hours < 48 ? `il y a ${hours} h` : `il y a ${Math.round(hours / 24)} j`;
}

function clockWords(iso) {
  const at = new Date(iso || '');
  if (Number.isNaN(at.getTime())) return '';
  return `${at.getHours()} h ${String(at.getMinutes()).padStart(2, '0')}`;
}

// Ce qui manque avant de clore, dit sans jargon ; la raison complète du contrôle reste au survol et dans le détail.
const MISSING = {
  'review.receipt_missing': 'Il manque une relecture',
  'review.receipt_stale': 'La relecture est à refaire : le travail a changé depuis',
  'review.receipt_unchecked': 'Relue. Ce projet est trop gros pour vérifier ici que rien n’a changé depuis',
  'review.not_ready': 'La relecture demande des corrections',
  review_gate: 'Il manque une relecture',
  evidence_pack: 'Il manque les preuves du travail',
  evidence_gate: 'Les preuves ne couvrent pas tout ce qui est attendu',
  acceptance_criteria: 'Il manque la liste de ce qui est attendu',
};
/** Personne n'a encore vérifié : la colonne « À vérifier » le dit déjà. */
export const awaitsReview = (gate) => gate === 'review.receipt_missing' || gate === 'review_gate';

export function missingWords(gate, reason) {
  const text = MISSING[gate] || reason || '';
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Un long titre ne garde ici que ses premiers mots : la liste dépliée le donne en entier. */
const firstWords = (title) => (title.length <= 32 ? title : `${title.slice(0, 32).replace(/[\s,;:]+\S*$/, '')}…`);

/** « Bloquée : Photo du pain » : une seule se nomme, plusieurs se comptent d'abord. */
export function blockedWords(titles) {
  if (titles.length === 1) return `Bloquée : ${titles[0]}`;
  const more = titles.length - 3; // trois noms, le compte pour le reste
  return `${titles.length} bloquées : ${titles.slice(0, 3).map(firstWords).join(', ')}${more > 0 ? `, et ${more} autre${more > 1 ? 's' : ''}` : ''}`;
}

/**
 * Ce que l'assistant peut faire pour une tâche, là où elle en est : le nom du bouton, et le message que la personne relit
 * avant de l'envoyer. `withId` : avec les détails techniques, le message porte aussi son numéro. `null` : la tâche est finie.
 */
export function assistantStep({ id, title, board }, { withId = false } = {}) {
  const task = `la tâche « ${title} »${withId ? ` (${id})` : ''}`;
  if (board === 'proposed' || board === 'ready') {
    return { label: 'Confier à l’assistant', message: `Fais ${task}. Dis-moi d’abord en deux phrases comment tu vas t’y prendre.` };
  }
  if (board === 'in_progress') return { label: 'Demander où ça en est', message: `Où en est ${task} ? Réponds en deux phrases.` };
  if (board === 'blocked') {
    return { label: 'En parler à l’assistant', message: `Pourquoi ${task} est-elle bloquée, et que faut-il pour la débloquer ? Explique-moi simplement.` };
  }
  if (board !== 'review') return null;
  return {
    label: 'Demander à l’assistant',
    message: `Vérifie ${task} : ce qui est attendu est-il fait ? Dis-le-moi simplement et, si c’est bon, range la preuve pour que je puisse accepter.`,
  };
}

// Les noms sous lesquels l'assistant ouvre une tâche.
const ASSISTANT_OWNERS = new Set(['assistant', 'mcp-agent']);

/** « Demandée par X, il y a 2 h » : le nom est celui écrit dans la tâche, rien n'est deviné. */
export function requesterName(task) {
  const owner = task.owner || '';
  return ASSISTANT_OWNERS.has(owner) ? 'l’assistant' : owner;
}

export function requester(task, now = Date.now()) {
  const name = requesterName(task);
  const when = sinceWords(task.created_at, now);
  if (name) return `Demandée par ${name}${when ? `, ${when}` : ''}`;
  return when ? `Demandée ${when}` : '';
}

const say = (text, extra = {}) => ({ role: 'presence', tone: '', icon: 'i-session-unknown', text, since: '', ...extra });

function waitingSituation(waiting) {
  const extra = { role: 'waiting', icon: 'hourglass', tone: 'warn' };
  if (waiting.reason === 'human' && waiting.question) {
    return say(`Attend ta réponse : ${waiting.question.text}`, { ...extra, icon: 'user' });
  }
  if (waiting.reason === 'ci') return say('Attend les vérifications automatiques', extra);
  if (waiting.reason === 'paused') return say('En pause', extra);
  const at = clockWords(waiting.until);
  return say(at ? `Interrompue, reprend vers ${at}` : 'Interrompue, reprendra dès que possible', extra);
}

function presenceSituation(presence, now, board) {
  const sign = presence.sign_at || '';
  if (presence.state === 'working') {
    return say(sign ? 'En cours, dernière activité' : 'En cours', { tone: 'acc', icon: 'i-session-live', since: sign });
  }
  if (presence.state === 'silent') {
    const since = sinceWords(sign, now).replace(/^il y a /, 'depuis ');
    return say(since ? `Sans nouvelles ${since}` : 'Sans nouvelles', { icon: 'i-session-idle' });
  }
  if (presence.state === 'resume') {
    const at = clockWords(presence.retry_at);
    return say(at ? `Interrompue, reprend vers ${at}` : 'Interrompue, reprendra dès que possible', { tone: 'warn', icon: 'i-session-resume' });
  }
  const place = presence.queue_position != null ? `, numéro ${presence.queue_position} dans la file` : '';
  return say(`${BOARD_WORD[board] ? 'Pas encore commencée' : 'Personne n’y travaille'}${place}`);
}

/** Ce qui se passe, en une phrase. `since` : une date à afficher à la suite, tenue à jour par la coque. */
export function situation(task, now = Date.now()) {
  if (task.board === 'archived') return say('Annulée', { icon: 'archive' });
  if (task.board === 'accepted' || task.board === 'released') {
    const when = sinceWords(task.in_state_since, now);
    return say(when ? `Terminée ${when}` : 'Terminée', { icon: 'i-session-done' });
  }
  if (task.status === 'waiting' && task.waiting) return waitingSituation(task.waiting);
  if (task.board === 'blocked') {
    return say(`Bloquée : ${task.blocked_reason || 'raison non écrite'}`, { role: 'blocked', tone: 'bad', icon: 'alert' });
  }
  if (task.board === 'review') return say('Fini, il reste à vérifier', { icon: 'microscope' });
  return presenceSituation(task.presence || {}, now, task.board);
}

/** Là où repart une tâche débloquée. */
export const UNBLOCK_TO = 'ready';

/** Les noms des huit colonnes du ledger. */
export const COLUMN_LABEL = {
  proposed: 'Proposée', ready: 'Prête', in_progress: 'En cours', blocked: 'Bloquée',
  // `archived` ne reçoit que des tâches annulées (`_TO_BOARD` : CANCELLED → archived).
  review: 'À vérifier', accepted: 'Acceptée', released: 'Publiée', archived: 'Annulée',
};
const BOARD_WORD = { proposed: 'À faire', ready: 'À faire', accepted: 'Fait', released: 'Fait' };
/** Acceptée, publiée ou annulée : plus personne n'y travaille. */
export const isOver = (board) => BOARD_WORD[board] === 'Fait' || board === 'archived';

/** Ce que la carte dit d'un message laissé sur la tâche, et le détail au survol. `null` : il n'y a rien à en attendre. */
export function messageWords({ board, directives_pending: unread = 0, directives_unacknowledged: unanswered = 0 }) {
  if (isOver(board)) return null;
  if (unread > 0 && BOARD_WORD[board] === 'À faire') {
    return {
      text: unread > 1 ? `Tes ${unread} messages seront lus au départ` : 'Ton message sera lu au départ',
      title: 'Personne n’a encore pris cette tâche : qui la prendra le lira d’abord.',
    };
  }
  if (unread > 0) {
    return { text: `Ton message attend d’être lu (${unread})`, title: 'Il est enregistré, mais l’assistant ne l’a pas encore reçu.' };
  }
  if (!(unanswered > 0)) return null;
  return { text: `Ton message est arrivé, sans réponse (${unanswered})`, title: 'L’assistant l’a reçu, il n’y a pas encore répondu.' };
}

/** [le mot du tableau, la colonne fine qu'ajoutent les détails techniques ('' si elle ne précise rien)]. */
export function stateWords(board) {
  const fine = COLUMN_LABEL[board] || board;
  return BOARD_WORD[board] ? [BOARD_WORD[board], fine] : [fine, ''];
}

// Les cinq présences d'une carte ouverte, dans l'ordre du cahier de vivacité
// (§2) : un glyphe (la forme), un mot, un ton qui ne fait que doubler la forme.
// « Bloquée » garde ses lignes d'attente (glyphe `user`/`hourglass`) : elle n'a
// pas de ligne de présence en plus.
export const PRESENCE_UI = {
  working: { word: 'Dernier signe récent', icon: 'i-session-live', tone: 'acc' },
  silent: { word: 'Sans nouvelles', icon: 'i-session-idle', tone: '' },
  resume: { word: 'Interrompue', icon: 'i-session-resume', tone: 'warn' },
  blocked: { word: 'Bloquée', icon: 'hourglass', tone: 'warn' },
  none: { word: 'Personne n’y travaille', icon: 'i-session-unknown', tone: '' },
};
export const PRESENCE_ORDER = ['working', 'silent', 'resume', 'blocked', 'none'];
