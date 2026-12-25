// « Dépenses » : la logique pure de la page (nombres en français, phrases, tri). Aucun DOM ni réseau : testée par
// `node --test` (tests/js/depenses.test.mjs).

const number = (value, digits = 0) => new Intl.NumberFormat('fr-FR', { maximumFractionDigits: digits }).format(value);

/** « 950 jetons », « 12 000 jetons », « 4,2 millions de jetons », « 1,3 milliard de jetons ». */
export function tokensText(value) {
  const tokens = Math.max(0, Number(value) || 0);
  // Le palier se juge après arrondi : 999 960 000 se dit « 1 milliard », pas « 1 000 millions ».
  for (const [size, name] of [[1e9, 'milliard'], [1e6, 'million']]) {
    const rounded = Math.round((tokens / size) * 10) / 10;
    if (rounded >= 1) return `${number(rounded, 1)} ${name}${rounded >= 2 ? 's' : ''} de jetons`;
  }
  return `${number(tokens)} jeton${tokens >= 2 ? 's' : ''}`;
}

/** *incomplete* : une partie n'a pas été comptée, un zéro ne prouve alors rien. */
export function headline(total, incomplete) {
  if (total > 0) return `Aujourd’hui : ${tokensText(total)}`;
  return incomplete ? 'Rien trouvé pour aujourd’hui.' : 'Rien consommé aujourd’hui.';
}

/** Ce que la personne paie, et à qui : la page ne montre que des jetons. */
export const WHO_PAYS = 'Grimoire est gratuit. Tu paies seulement ton assistant, chez son éditeur : c’est compris dans ton '
  + 'abonnement, ou facturé à l’usage si tu utilises une clé.';

/** Ordre de grandeur (journaux de Claude Code, tarif public de décembre 2026) : 1 million de jetons par heure, 0,4 à 1 $ le million. */
export const SCALE = 'Repère : une heure de travail avec un assistant compte souvent autour d’un million de jetons, '
  + 'soit environ 1 $ au tarif public. Une grosse heure peut compter dix fois plus.';

/** L'unité et ce qu'elle couvre, pour qui n'a jamais entendu parler de jetons. */
export const UNIT = 'Un jeton est un morceau de mot, lu ou écrit par un assistant. Sont comptés : tes conversations avec '
  + 'Claude Code, l’assistant du cockpit et les agents lancés par Grimoire.';

export function cacheLine(cacheRead) {
  return cacheRead > 0 ? `dont ${tokensText(cacheRead).replace(/ de jetons$| jetons?$/, '')} relus en cache, bien moins chers` : '';
}

export const moneyText = (usd) => `${new Intl.NumberFormat('fr-FR', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(usd)} $`;

const about = (usd, status) => {
  if (usd > 0 && usd < 0.01) return 'moins de 0,01 $';
  return `${status === 'exact' ? 'environ' : 'au moins'} ${moneyText(usd)}`;
};

/** La ligne de prix, ou `''` : aucun tarif connu, on n'affiche rien. */
export function priceLine(cost, status) {
  if (cost === null || cost === undefined || status === 'unknown') return '';
  return `Au tarif public : ${about(cost, status)}. Avec un abonnement, tu ne paies pas cette somme, elle sert à comparer.`;
}

export function ignoredLine(count) {
  if (!count) return '';
  return count === 1
    ? 'Au moins : 1 session n’a pas pu être lue.'
    : `Au moins : ${number(count)} sessions n’ont pas pu être lues.`;
}

export const SOURCE_LABELS = {
  conversations: 'Tes conversations',
  assistant: 'L’assistant du cockpit',
  grimoire: 'Agents lancés par Grimoire',
};

/** Les lignes « Qui consomme » : de la plus grande à la plus petite, sans les sources à zéro, trois au plus. */
export function sourceRows(sources) {
  const rows = (sources || []).filter((s) => s.tokens > 0 && SOURCE_LABELS[s.id]).sort((a, b) => b.tokens - a.tokens).slice(0, 3);
  const top = rows.length ? rows[0].tokens : 0;
  return rows.map((s) => ({
    ...s,
    label: SOURCE_LABELS[s.id],
    text: tokensText(s.tokens),
    // Une barre minuscule reste visible.
    width: Math.max(2, Math.round((s.tokens / top) * 100)),
  }));
}

/** L'heure locale de la remise à zéro : « 19 h 00 ». */
export function resetTime(iso, timeZone) {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return '';
  const text = new Intl.DateTimeFormat('fr-FR', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', ...(timeZone ? { timeZone } : {}) }).format(at);
  return text.replace(':', ' h ');
}

// ── La limite ────────────────────────────────────────────────────────────────

export const CHOICES = [
  { value: 'unlimited', label: 'Aucune' },
  { value: '1000000', label: '1 million' },
  { value: '5000000', label: '5 millions' },
  { value: '20000000', label: '20 millions' },
  { value: 'other', label: 'Autre' },
];

/** La case à cocher pour une limite en place : un choix proposé, sinon « Autre ». */
export function choiceFor(limit) {
  const value = String(limit);
  return CHOICES.some((c) => c.value === value) ? value : 'other';
}

/** « 2,5 » (millions) → 2 500 000 ; `null` si ce n'est pas un nombre positif. */
export function parseMillions(text) {
  const raw = String(text).replace(/[\s\u00a0\u202f]/g, '').replace(',', '.');
  if (!/^\d{1,6}(\.\d{1,6})?$/.test(raw)) return null;
  const tokens = Math.round(Number(raw) * 1e6);
  return tokens >= 1 ? tokens : null;
}

export const EFFECT = 'Une fois atteinte, Grimoire ne commence plus de nouvelle tâche tout seul jusqu’à la remise à zéro. '
  + 'Les tâches déjà commencées vont au bout (relecture et reprises comprises). Tes conversations continuent.';

export function limitSentence(cap) {
  const limit = cap.tokens_per_day === 'unlimited' ? 'aucune' : `${tokensText(cap.tokens_per_day)} par jour`;
  return `Limite pour les agents lancés par Grimoire : ${limit}`;
}

/** Ce qui est compté pour la limite (pas le total de la page), et ce qui empêche de le savoir en entier.
 * *kit* : ce que la page attribue aux agents de Grimoire ; au-delà du compte, la limite est en retard. */
export function countedLine(cap, kit = 0) {
  if (cap.tokens_per_day === 'unlimited' || cap.error) return '';
  if (cap.used === null || cap.used === undefined) {
    return 'Compté pour cette limite aujourd’hui : on ne sait pas encore.';
  }
  if (kit > cap.used) {
    const counted = cap.used > 0 ? `n’en a compté que ${tokensText(cap.used)}` : 'n’en a rien compté';
    const tail = cap.reached || cap.holds_on_unknown ? '' : ' : elle peut ne rien retenir';
    return `Les agents de Grimoire ont consommé au moins ${tokensText(kit)}, mais la limite ${counted}${tail}.`;
  }
  const floor = cap.status === 'partial' || cap.status === 'unknown';
  return `Compté pour cette limite aujourd’hui : ${floor ? 'au moins ' : ''}${tokensText(cap.used)}.`;
}

export function capAlert(cap, resets) {
  if (cap.error) return cap.error;
  if (cap.reached) return `Limite atteinte : Grimoire ne commence plus de nouvelle tâche tout seul jusqu’à ${resets}.`;
  if (cap.holds_on_unknown) {
    return 'Une partie de la consommation n’est pas connue : par prudence, Grimoire ne commence pas de nouvelle tâche tout seul pour l’instant.';
  }
  return '';
}

// ── Les lancements ───────────────────────────────────────────────────────────

const sessions = (count) => `${number(count)} session${count > 1 ? 's' : ''}`;

export function runningLine(count, stopped) {
  if (!count) return 'Aucune session ne travaille pour Grimoire en ce moment.';
  if (stopped) return `${sessions(count)} ${count > 1 ? 'sont encore ouvertes' : 'est encore ouverte'} : aucun programme n’est coupé.`;
  return `${sessions(count)} en cours à arrêter.`;
}

/** Ce que le dialogue d'arrêt dit, sans promettre plus que ce que fait la pause : rien n'est tué. */
export function stopLines(count, launches) {
  const lines = [
    count ? `${sessions(count)} ${count > 1 ? 'travaillent' : 'travaille'} pour Grimoire en ce moment.` : runningLine(0),
    'Grimoire ne lancera plus rien tout seul, sur aucun projet de cette machine.',
    'Quand leur outil le permet, les sessions en cours n’ont plus le droit de rien modifier. Sinon elles finissent leur tâche, sans en prendre d’autre.',
    'Tes conversations continuent, sauf celles qui ont pris une tâche : elles ne pourront plus rien modifier.',
  ];
  if (launches && launches.blocked_by === 'machine' && launches.author) {
    lines.push(`Une pause est déjà en place, posée par ${launches.author} : elle sera remplacée.`);
  }
  return lines;
}

/** Ce que la page dit d'un interrupteur : son état, et s'il peut le changer. */
export function switchState(launches) {
  const blockedElsewhere = !launches.allowed && launches.blocked_by !== 'machine';
  return {
    on: launches.allowed,
    label: launches.allowed ? 'Autorisés' : 'Bloqués',
    // Une pause propre au projet ne se lève pas par la machine : elle se règle dans la Flotte.
    disabled: blockedElsewhere,
    elsewhere: blockedElsewhere,
  };
}

export function blockedProjectsLine(count) {
  if (!count) return '';
  return count === 1 ? '1 projet reste bloqué de son côté.' : `${number(count)} projets restent bloqués de leur côté.`;
}
