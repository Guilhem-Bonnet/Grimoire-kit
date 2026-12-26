// Les propositions d'un projet (logique pure, testée par `node --test`). Leurs mots viennent du serveur : `title` et `what`.

/** Le fichier où est un lien cassé, « docs/a.md:12 → cible », ou `null`. */
export function citedFile({ artifact_type: type, artifact_ref: ref }) {
  const [, file, line] = (type === 'repair' && /^(.+):(\d+) → /.exec(ref || '')) || [];
  return file ? { file, line: Number(line) } : null;
}

/** Le détail technique, sur une ligne. */
export const proposalFacts = ({ slug, count, carrier_reason: reason }) => [slug, `vue ${count} fois`, reason].filter(Boolean).join(' · ');

/** Le message préparé pour l'assistant quand accepter ne suffit pas. */
export const proposalRequest = ({ slug, title, what }) => `${title}. ${what} Regarde ce qu’il en est et dis-moi, en mots simples, `
  + `ce que tu conseilles. Ne change rien avant ma réponse. (Proposition ${slug})`;
