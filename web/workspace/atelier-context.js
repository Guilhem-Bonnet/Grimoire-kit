// Le dernier chantier ouvert dans l'Atelier : il accompagne le message écrit sur la page « Assistant », qui le dit
// (« On parle de : … ») et permet de l'enlever. L'Atelier le pose, et le retire quand on revient à la liste des chantiers.
// Sans import : les deux pages le partagent sans cycle. Le serveur revalide tout (drapeau, chantier, phase).

let current = null;

/** `{ slug, phase, titre, project }`, ou `null` : plus rien à joindre. */
export function setAtelierContext(value) {
  current = value && value.slug
    ? { slug: String(value.slug), phase: String(value.phase || ''), titre: String(value.titre || value.slug), project: value.project || null }
    : null;
}

/** Le chantier du projet `project` ; celui d'un autre projet ne part jamais. */
export function getAtelierContext(project = null) {
  return current && current.project === (project || null) ? { ...current } : null;
}

// Le plan du chantier ouvert, pour la palette ⌘K (« Aller à : Exigences »). Il ne part jamais au chat : un canal à part.
let outline = null;

/**
 * `{ slug, outline(): [{ id, title, rubriques: [{ name }] }], go(phase, rub) }` tant qu'un document est affiché ; `null` au
 * démontage. `outline` est lu à l'ouverture de la palette, jamais en continu ; `go` mène à la phase (`rub` = -1) ou à sa rubrique.
 */
export function setAtelierOutline(value) {
  outline = value && value.slug ? value : null;
}

export function getAtelierOutline() {
  return outline;
}
