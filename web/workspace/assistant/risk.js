// Ce qu'une action peut faire de sérieux, en mots simples. Des règles fixes, sans modèle : elles ne coûtent aucun jeton.
// Elles préviennent et ne rassurent jamais : une action sans phrase ici n'est pas pour autant sans danger.

import { factsOf } from '../tool_call.js';

/** `rest` contient-il un de ces mots, tel quel ? */
const has = (rest, ...words) => rest.some((word) => words.includes(word));

/** `curl` envoie au lieu de lire : des données, un fichier, ou une méthode qui écrit. */
const SENDING_OPTION = /^(-[a-zA-Z]*[dFT]|--(data|form|json|upload-file|post)[\w-]*(=.*)?|(-X|--request=)?(POST|PUT|PATCH|DELETE))$/;
const DOWNLOADERS = 'curl wget iwr invoke-webrequest';
const INTERPRETERS = 'sh bash zsh dash fish python python3 node perl ruby php iex invoke-expression source .';

/**
 * Les règles, la plus grave d'abord. Une commande y répond par son programme (`programs`), par son geste (`gestures` :
 * `git push`, quelles que soient les options entre les deux) ou par un essai à elle (`also`) ; `whole` juge la ligne entière.
 * `online` : la phrase dit déjà que la commande sort de l'ordinateur.
 */
const RULES = [
  { says: 'Elle agit avec les droits d’administrateur : elle peut toucher à tout l’ordinateur.', programs: 'sudo doas su pkexec runas' },
  { says: 'Elle peut effacer un disque entier.', programs: 'dd fdisk parted wipefs diskpart format', also: ({ program }) => program.startsWith('mkfs') },
  { says: 'Elle peut éteindre ou redémarrer l’ordinateur.', programs: 'shutdown reboot poweroff halt' },
  {
    says: 'Elle peut télécharger un programme et le lancer.',
    online: true,
    programs: 'npx bunx uvx',
    gestures: { npm: 'exec create init', pnpm: 'dlx create', yarn: 'dlx create', pipx: 'run' },
    whole: (commands) => [DOWNLOADERS, INTERPRETERS].every((programs) => commands.some((command) => follows({ programs }, command))),
  },
  {
    says: 'Elle peut effacer des fichiers, sans passer par la corbeille.',
    programs: 'rm rmdir unlink shred truncate del erase rd remove-item',
    gestures: { git: 'clean rm' },
    also: ({ program, rest }) => (program === 'find' && has(rest, '-delete')) || (program === 'rsync' && rest.some((word) => word.startsWith('--del'))),
  },
  {
    says: 'Elle peut faire perdre du travail qui n’est enregistré nulle part ailleurs.',
    gestures: { git: 'reset restore clean' },
    also: ({ program, gesture, rest }) => program === 'git' && (
      (gesture === 'checkout' && has(rest, '--', '.', '-f', '--force')) || (gesture === 'stash' && has(rest, 'drop', 'clear'))
      || (gesture === 'branch' && has(rest, '-D')) || (gesture === 'push' && rest.some((word) => /^(-f|--force.*)$/.test(word)))),
  },
  { says: 'Elle peut effacer des données.', whole: (_, line) => /\b(drop\s+(table|database|schema)|truncate\s+table|delete\s+from|dropdb)\b/i.test(line) },
  {
    says: 'Elle envoie des données hors de ton ordinateur.',
    online: true,
    programs: 'scp sftp ftp',
    gestures: {
      git: 'push', npm: 'publish', pnpm: 'publish', yarn: 'publish', uv: 'publish', cargo: 'publish', twine: 'upload', docker: 'push',
      gh: 'pr issue release api gist repo',
    },
    also: ({ program, rest }) => (/^(curl|wget)$/.test(program) && rest.some((word) => SENDING_OPTION.test(word)))
      || (program === 'rsync' && rest.some((word) => /^[^/\\]+:/.test(word))),
  },
  {
    says: 'Elle peut agir sur un autre ordinateur ou un service en ligne.',
    online: true,
    programs: 'ssh kubectl helm terraform tofu ansible-playbook aws gcloud az vercel netlify firebase heroku fly flyctl wrangler',
  },
  {
    says: 'Elle arrête des programmes.',
    programs: 'kill pkill killall taskkill stop-process',
    gestures: { systemctl: 'stop disable restart mask' },
    also: ({ program, rest }) => /^(docker|podman)(-compose)?$/.test(program) && has(rest, 'stop', 'rm', 'rmi', 'kill', 'down', 'prune'),
  },
  { says: 'Elle change qui a le droit de lire ou de modifier des fichiers.', programs: 'chmod chown icacls takeown setfacl' },
  {
    says: 'Elle installe des logiciels venus d’Internet.',
    online: true,
    gestures: {
      ...Object.fromEntries('pip pip3 pipx apt apt-get dnf yum brew zypper snap flatpak winget choco scoop cargo go gem conda'.split(' ').map((name) => [name, 'install'])),
      npm: 'install i add ci', pnpm: 'install i add', yarn: 'install add', bun: 'install add', uv: 'add sync', apk: 'add', poetry: 'install add', composer: 'install require',
    },
    also: ({ program, gesture, rest }) => (program === 'yarn' && !gesture) || (program === 'pacman' && rest.some((word) => word.startsWith('-S'))),
  },
];

/** Dit seulement si aucune phrase ne parle déjà d'Internet. */
const ONLINE = { says: 'Elle communique avec Internet.', programs: `${DOWNLOADERS} http https`, gestures: { git: 'clone fetch pull' } };

/** Dit seulement si rien d'autre ne s'est dit : le programme lancé peut tout faire, et la ligne ne le montre pas. */
const UNREAD = {
  says: 'Elle lance un programme : ce qu’il fait ne se lit pas dans cette ligne.',
  programs: `${INTERPRETERS} deno bun make just powershell pwsh`,
  gestures: { npm: 'run test start', pnpm: 'run test start', yarn: 'run test start', uv: 'run', cargo: 'run', go: 'run' },
  also: ({ first }) => /^\.{0,2}[\\/]|\.(sh|bash|ps1|bat|cmd|py|js)$/i.test(first),
};

function follows({ programs = '', gestures = {}, also }, command) {
  return programs.split(' ').includes(command.program) || (gestures[command.program] || '').split(' ').includes(command.gesture) || Boolean(also?.(command));
}

/** Ce qui lance une autre commande : elle se cherche alors dans les mots qui suivent. */
const WRAPPERS = new Set(('sudo doas su pkexec runas env xargs nice ionice timeout time nohup exec command watch parallel find ssh docker podman wsl cmd '
  + 'then do else if while until ! uv poetry pipx start').split(' '));
const WRAPPED_WORDS = 60;

/** `program` : le nom seul, sans dossier ni extension. `gesture` : son premier mot qui n'est pas une option. */
function commandOf([first, ...rest]) {
  const program = first.replace(/^\\/, '').split(/[\\/]/).at(-1).toLowerCase().replace(/\.(exe|cmd|bat)$/, '');
  if (/^(python3?|py)$/.test(program) && rest[0] === '-m' && rest[1]) return commandOf(rest.slice(1)); // `python -m pip`
  if (program === 'uv' && rest[0] === 'pip' && rest[1]) return commandOf(rest);
  if (program === 'uv' && rest[0] === 'tool' && rest[1] === 'run') return commandOf(['uvx', ...rest.slice(2)]);
  return { first, program, rest, gesture: rest.find((word) => !word.startsWith('-')) };
}

/** Les commandes que lance `line`, y compris derrière `sudo`, dans un `bash -c "…"` ou un `$(…)`. */
function commandsOf(line) {
  return line.split(/\$\(|-c\s+(?=["'])|[\n;&|(){}`]+/).flatMap((part) => {
    const words = part.replace(/["']/g, '').split(/\s+/).filter(Boolean);
    while (words.length && /^\w+=/.test(words[0])) words.shift(); // `X=1 commande`
    if (!words.length) return [];
    const command = commandOf(words);
    const wrapped = WRAPPERS.has(command.program) ? words.slice(1, WRAPPED_WORDS) : [];
    return [command, ...wrapped.map((_, rank) => commandOf(words.slice(rank + 1)))];
  });
}

/** Les phrases qui préviennent, pour une ligne de commande. */
export function commandRisks(line) {
  const commands = commandsOf(line);
  const meets = (rule) => commands.some((command) => follows(rule, command));
  const met = RULES.filter((rule) => meets(rule) || rule.whole?.(commands, line));
  if (!met.some(({ online }) => online) && meets(ONLINE)) met.push(ONLINE);
  if (!met.length && meets(UNREAD)) met.push(UNREAD);
  return met.map(({ says }) => says);
}

/** Un fichier qui contient d'habitude un mot de passe, un jeton ou une clé. */
const SECRET = new RegExp([
  String.raw`(^|[\\/\s"'=])(\.env(\.(?!example|sample|template)[\w-]+)?|\.netrc|\.npmrc|\.pypirc|\.git-credentials|id_(rsa|dsa|ecdsa|ed25519)|credentials(\.json)?|\.aws|\.ssh|\.gnupg|\.kube)(?=$|[\\/\s"'])`,
  String.raw`\.(pem|pfx|p12|kdbx)(?=$|[\s"'])`,
].join('|'), 'i');

/** Tout ce qu'il faut savoir avant de répondre à `call`, le plus grave d'abord ; vide si aucune règle n'en dit rien. */
export function risksOf(call) {
  const { command } = factsOf(call);
  const line = command || (call.kind === 'execute' ? call.title || '' : '');
  const places = (call.locations || []).map((place) => place.path || '').join(' ');
  return [
    ...(line ? commandRisks(line) : []),
    ...(call.outside ? ['C’est en dehors de ton projet.'] : []),
    ...(SECRET.test(`${line} ${places}`) ? ['Ce fichier contient d’habitude des mots de passe ou des clés.'] : []),
  ];
}
