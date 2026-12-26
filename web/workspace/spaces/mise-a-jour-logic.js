// Mettre à jour un projet : les phrases de l'écran (logique pure, testée par `node --test`).

const plural = (n, one, many) => `${n} ${n > 1 ? many : one}`;

/** Les étapes d'une mise à jour. L'identité (`id`) est celle du blueprint `project-upgrade`, le libellé est pour la personne. */
const STEP_LABELS = {
  backup: 'Sauvegarde', preview: 'Aperçu', orphans: 'Anciens agents', apply: 'Nouveaux fichiers',
  overrides: 'Tes copies d’agents', memory: 'Mémoire du projet', 'needs-hosts': 'Assistants',
  verify: 'Vérification', destructive: 'Fichiers à retirer',
};

const STEP_STATES = {
  fait: ['faite', 'ok'],
  proposition: ['une proposition t’attend', 'acc'],
  sauté: ['pas atteinte', ''],
  erreur: ['en échec', 'bad'],
  'checkpoint en attente': ['attend ta décision', 'warn'],
};

/** Une étape du déroulé. Un aperçu ne joue que les premières : les autres n'ont pas « manqué ». */
export function stepView({ id, status }, { dryRun = false } = {}) {
  const [word, tone] = STEP_STATES[status] || [status, ''];
  return { label: STEP_LABELS[id] || id, word: dryRun && status === 'sauté' ? 'pas jouée dans l’aperçu' : word, tone };
}

/** « 3.139.0 → 3.140.0 », ou la seule version connue. */
export function versionChange(kit) {
  const { upVersion, installed } = kit || {};
  return upVersion && installed && upVersion !== installed ? `${upVersion} → ${installed}` : installed || '';
}

/**
 * L'aperçu n'écrirait rien : la phrase à dire et le bouton qui reste (`optional` : seulement avec les détails techniques).
 * `null` quand il y a de quoi confirmer ; une version neuve se note, même sans fichier.
 */
export function emptyPreview(kit, changes, waiting) {
  if (changes.categories.length || changes.assistants?.length || versionChange(kit).includes('→')) return null;
  return waiting
    ? { phrase: 'Aucun fichier ne change, mais la mise à jour précédente attend ta réponse.', again: 'La reprendre', optional: false }
    : { phrase: 'Rien à faire : Grimoire est déjà à jour dans ce projet.', again: 'Relancer quand même', optional: true };
}

const sentence = (words) => (/[.!?…]$/.test(words) ? words : `${words}.`);

/** Ce que l'aperçu a donné. */
export function previewPhrase(report) {
  return report.ok
    ? 'Rien n’est encore écrit, et une sauvegarde est prête. Voici ce qui va changer.'
    : sentence(`L’aperçu a échoué${report.error ? ` : ${report.error}` : ''}`);
}

/** La mise à jour est faite, mais des fichiers à retirer attendent une réponse. */
export const waitsForAnswer = (result) => result.state === 'upgraded-checkpoint-pending';

/** Ce que la mise à jour a donné : `lines`, une phrase par fait, et `toRemove`, les fichiers sur lesquels répondre. */
export function resultView(result) {
  const waiting = waitsForAnswer(result);
  const lines = [];
  if (!result.ok) lines.push(sentence(`La mise à jour n’est pas allée au bout${result.error ? ` : ${result.error}` : ''}`));
  else lines.push('C’est fait : Grimoire est à jour dans ce projet.');
  if (result.moved?.length) {
    lines.push(`${plural(result.moved.length, 'ancien fichier de Grimoire rangé', 'anciens fichiers de Grimoire rangés')} avec la sauvegarde.`);
  }
  if (result.proposals?.length) {
    lines.push(`${plural(result.proposals.length, 'proposition t’attend', 'propositions t’attendent')} plus bas.`);
  }
  const toRemove = waiting ? (result.removals || []).map((item) => item.replace(/^orphan:/, '')) : [];
  if (toRemove.length) {
    lines.push(toRemove.length > 1
      ? 'Ces fichiers ne servent plus. Rien n’est supprimé sans ta réponse :'
      : 'Ce fichier ne sert plus. Rien n’est supprimé sans ta réponse :');
  }
  if (waiting && result.removalsError) {
    lines.push(`Impossible de lister ce qui ne sert plus (${result.removalsError}). Corrige, puis relance la mise à jour.`);
  }
  return { lines, toRemove };
}

/** Le message préparé pour l'assistant quand une mise à jour attend une réponse. */
export const reviewRequest = (runId) => `La mise à jour de Grimoire attend ma décision (${runId}). Dis-moi en mots simples ce qui `
  + 'serait supprimé, et ce que tu conseilles. N’applique rien avant ma réponse.';
