---
audience: référence
---

# Retirer Grimoire d'un projet

```bash
grimoire uninstall              # montre ce qui partirait, puis demande oui ou non
grimoire uninstall mon-projet   # un autre dossier
grimoire uninstall --yes        # sans demander
grimoire uninstall --with-data  # retire aussi tes données
```

Sans terminal et sans `--yes`, tu n'as que l'aperçu : rien n'est touché.

## Ce qui part

- Les fichiers que le kit a posés et que tu n'as pas modifiés, y compris les modèles que personne n'a
  remplis (journal des décisions, gabarits de preuve).
- Dans un fichier que tu partages avec lui (`CLAUDE.md`, `AGENTS.md`, `.claude/settings.json`,
  `.mcp.json`, `.gitignore`…), sa part. Un fichier JSON qui ne contient plus rien d'utile est supprimé,
  même s'il existait avant.
- Le projet sort de la liste du cockpit.

## Ce qui reste

- Tes données : les réglages du projet (`project-context.yaml`), et tout ce que toi ou tes agents avez
  écrit : la mémoire, les tâches, les preuves, l'historique des sessions, le brief et le cahier des
  charges, tes agents maison, tes plans. L'aperçu les nomme, avec leur dossier. `--with-data` les retire
  aussi.
- Dans `.claude/settings.json`, les règles `deny` et `ask` : elles te protègent, et elles sont nommées.
  Un fichier qui n'aurait plus que les règles du kit part en entier (il reste dans l'archive).
- Les fichiers du kit que tu as modifiés, ou posés par une ancienne version sans moyen de le savoir.
  Ils sont nommés un par un.
- Les liens symboliques : ils ne sont jamais suivis. S'ils mènent à une part de Grimoire, la commande le
  dit : retire-la à la main avant d'enlever l'outil.

`grimoire up` met le projet sous contrôle (`_grimoire/standard/`). La question est alors posée même avec
`--yes`, et seule une personne, dans un terminal, peut y répondre : un agent ne retire pas ses garde-fous.

## À faire avant, si tu t'en es servi

- le minuteur : `grimoire orchestrate uninstall-timer` ;
- les hooks de stigmergie : `grimoire stigmergy uninstall-hooks` ;
- une extension : `grimoire ext remove <nom>` ;
- les hooks Git posés par `grimoire hooks install` : à supprimer à la main dans `.git/hooks`.

## Revenir en arrière

Tout ce qui part, ou change, est d'abord copié dans `_archive/<date>-pre-<version>/grimoire-state.tar.gz`.
Git ignore ce dossier : il ne part pas dans un commit par mégarde.
Pour tout remettre :

```bash
tar -xzf _archive/<date>-pre-<version>/grimoire-state.tar.gz
```

## Retirer l'outil

La commande finit en te donnant la bonne : `uv tool uninstall grimoire-kit`,
`pipx uninstall grimoire-kit` ou `pip uninstall grimoire-kit`.
