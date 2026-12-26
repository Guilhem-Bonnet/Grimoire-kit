// « Nouveau projet » : où ranger le dossier, sans DOM (testé par `node --test`).

/** Le dossier qui contient déjà la plupart des projets, séparateur compris ; sinon « Projets », dans le dossier personnel. */
export function usualFolder(projects) {
  const counts = new Map();
  for (const { path = '' } of projects) {
    const parent = path.slice(0, Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\')) + 1);
    if (parent.length > 1) counts.set(parent, (counts.get(parent) || 0) + 1);
  }
  return [...counts].sort(([, one], [, other]) => other - one)[0]?.[0] || '~/Projets/';
}

/** « Site de la boulangerie » devient « site-de-la-boulangerie », un nom de dossier sans surprise partout. */
export const folderName = (name) => name.toLowerCase().replace(/œ/g, 'oe').replace(/æ/g, 'ae')
  .normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');

/** « Il sera rangé dans « Projets », dossier « boulangerie ». » ; un chemin qui finit par son séparateur n'a pas encore de dossier. */
export function folderSentence(path) {
  const parts = path.split(/[\\/]/).filter(Boolean);
  const own = /[\\/]$/.test(path) ? '' : parts.pop();
  return `Il sera rangé dans « ${parts.pop()} »${own ? `, dossier « ${own} »` : ''}.`;
}
