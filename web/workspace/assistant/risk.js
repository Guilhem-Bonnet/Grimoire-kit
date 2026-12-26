// Ce qu'une action peut faire de sérieux, en mots simples. Des règles fixes, sans modèle : elles ne coûtent aucun jeton.
// Elles préviennent et ne rassurent jamais. Un programme que l'on ne connaît pas est dit tel : seules les commandes de
// `QUIET`, qui lisent ou rangent, passent sans un mot.

import { factsOf } from '../tool_call.js';
import { PREFIXES, commandsOf } from './shell_line.js';

/** `rest` contient-il un de ces mots, tel quel ? */
const has = (rest, ...words) => rest.some((word) => words.includes(word));
const named = (names, name) => Boolean(name) && names.split(' ').includes(name);

const DOWNLOADERS = 'curl wget iwr irm invoke-webrequest invoke-restmethod';
const SHELLS = 'sh bash zsh dash ksh fish iex invoke-expression eval source';
const CLOUDS = 'kubectl helm terraform tofu ansible-playbook aws gcloud az vercel netlify firebase heroku fly flyctl wrangler';

/** `curl` envoie au lieu de lire : des données, un fichier, ou une méthode qui écrit. */
const SENDING = /^(-[a-zA-Z]*[dFT]|-d.*|--(data|form|json|upload-file)[\w-]*(=.*)?|(-X|--request=)?(POST|PUT|PATCH|DELETE))$/;
const GH_WRITES = 'create edit comment merge close reopen review upload fork set ready rename archive delete lock run rerun cancel sync'.split(' ');
const HOST = String.raw`(localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|\[::1\])(?=[:/?]|$)`;

/** Une adresse de cet ordinateur, et aucune autre : rien n'en sort. */
const stays = ({ rest }) => rest.some((word) => new RegExp(`^(\\w+://)?${HOST}`, 'i').test(word))
  && !rest.some((word) => new RegExp(`^\\w+://(?!${HOST})`, 'i').test(word));

/** Lance-t-elle un programme pris dans un fichier ou dans ce qu'on lui envoie ? `python -c "…"` lance ce qui est écrit là. */
const runsWhatItReads = ({ first, program, rest, sure }) => named(SHELLS, program)
  || (named('python node perl ruby php deno bun', program) && (!has(rest, '-c', '-e') || rest.some((word) => word.includes('$'))))
  || (sure && /^(~|\.{0,2})[\\/]/.test(first) && !QUIET.has(program));

const GIT_LOSES = {
  checkout: (rest) => has(rest, '--', '.', '-f', '--force') || (!has(rest, '-b', '-B', '-t', '--track', '--orphan') && rest.filter((word) => !word.startsWith('-')).length > 2),
  switch: (rest) => has(rest, '-f', '--force', '--discard-changes'),
  stash: (rest) => has(rest, 'drop', 'clear'),
  branch: (rest) => has(rest, '-D', '--force'),
  reflog: (rest) => has(rest, 'expire', 'delete'),
  push: (rest) => has(rest, '-f', '-d', '--delete', '--mirror', '--prune') || rest.some((word) => /^(--force|[+:]\w)/.test(word)),
  worktree: (rest) => has(rest, 'remove') && has(rest, '-f', '--force'),
};

/**
 * Les règles, la plus grave d'abord. Une commande y répond par son programme (`programs`), par son geste (`gestures` :
 * `git push`, quelles que soient les options entre les deux) ou par un essai à elle (`also`) ; `whole` juge la ligne entière.
 * `online` : la phrase dit déjà que la commande sort de l'ordinateur.
 */
const RULES = [
  { says: 'Elle agit avec les droits d’administrateur : elle peut toucher à tout l’ordinateur.', programs: 'sudo doas su pkexec runas run0' },
  {
    says: 'Elle peut effacer un disque entier.',
    programs: 'dd fdisk parted wipefs blkdiscard diskpart format-volume',
    also: ({ program, rest }) => program.startsWith('mkfs') || (program === 'format' && rest.some((word) => /^[a-z]:/i.test(word))),
  },
  { says: 'Elle peut éteindre ou redémarrer l’ordinateur.', programs: 'shutdown reboot poweroff halt stop-computer restart-computer' },
  {
    says: 'Elle peut télécharger un programme et le lancer.',
    online: true,
    programs: 'npx bunx uvx',
    gestures: { npm: 'exec create init', pnpm: 'dlx create', yarn: 'dlx create', pipx: 'run', docker: 'run', podman: 'run' },
    whole: (commands) => commands.some((command) => named(DOWNLOADERS, command.program) && !stays(command)) && commands.some(runsWhatItReads),
  },
  {
    says: 'Elle peut effacer des fichiers, sans passer par la corbeille.',
    programs: 'rm rmdir unlink shred truncate del erase rd remove-item',
    gestures: { git: 'clean rm' },
    also: ({ program, rest }) => (program === 'find' && has(rest, '-delete')) || (program === 'rsync' && rest.some((word) => word.startsWith('--del'))),
  },
  {
    says: 'Elle peut faire perdre du travail qui n’est enregistré nulle part ailleurs.',
    gestures: { git: 'reset restore clean filter-branch update-ref' },
    also: ({ program, gesture, rest }) => program === 'git' && Boolean(GIT_LOSES[gesture]?.(rest)),
  },
  {
    says: 'Elle peut effacer des données.',
    programs: 'dropdb',
    also: ({ program, rest }) => (/^(docker|podman)(-compose)?$/.test(program) && (has(rest, 'rm', 'rmi', 'prune') || (has(rest, 'down') && has(rest, '-v', '--volumes'))))
      || (named(CLOUDS, program) && rest.some((word) => /^(delete|destroy|rm|rb|remove|terminate|uninstall|purge)\b/.test(word)))
      || (program === 'gh' && has(rest, 'delete', 'DELETE', '-XDELETE')),
    whole: (commands, line) => commands.some(({ sure, program }) => sure && !QUIET.has(program))
      && /\b(drop\s+(table|database|schema)|truncate\s+table|delete\s+from|dropDatabase|flushall|flushdb|db:(drop|reset))\b/i.test(line),
  },
  {
    says: 'Elle envoie des données hors de ton ordinateur.',
    online: true,
    programs: 'scp sftp ftp rclone',
    gestures: { git: 'push', npm: 'publish', pnpm: 'publish', yarn: 'publish', uv: 'publish', cargo: 'publish', twine: 'upload', docker: 'push', podman: 'push' },
    also: (command) => sendsAway(command) && !stays(command),
  },
  { says: 'Elle peut agir sur un autre ordinateur ou un service en ligne.', online: true, programs: `ssh ${CLOUDS}` },
  {
    says: 'Elle arrête des programmes.',
    programs: 'kill pkill killall taskkill stop-process',
    gestures: { systemctl: 'stop disable restart mask' },
    also: ({ program, rest }) => /^(docker|podman)(-compose)?$/.test(program) && has(rest, 'stop', 'kill', 'down', 'restart'),
  },
  { says: 'Elle change qui a le droit de lire ou de modifier des fichiers.', programs: 'chmod chown icacls takeown setfacl' },
  {
    says: 'Elle installe des logiciels venus d’Internet.',
    online: true,
    gestures: {
      ...Object.fromEntries('pip pipx apt apt-get dnf yum brew zypper snap flatpak winget choco scoop cargo go gem conda bundle'.split(' ').map((name) => [name, 'install'])),
      npm: 'install i add ci update', pnpm: 'install i add update', yarn: 'install add upgrade', bun: 'install add', uv: 'add sync', apk: 'add', poetry: 'install add', composer: 'install require update',
    },
    also: ({ program, gesture, rest }) => (program === 'yarn' && !gesture) || (program === 'pacman' && rest.some((word) => word.startsWith('-S'))) || (program === 'uv' && gesture === 'tool' && has(rest, 'install')),
  },
  {
    says: 'Elle écrit dans des fichiers, et peut remplacer ce qu’ils contiennent.',
    programs: 'mv cp tee ln tar unzip patch move copy ren move-item copy-item rename-item set-content add-content clear-content out-file',
    also: ({ program, rest, writes }) => writes || (/^(sed|perl)$/.test(program) && rest.some((word) => /^(-[a-zA-Z]*i|--in-place)/.test(word))),
  },
];

function sendsAway({ program, gesture, action, rest }) {
  if (program === 'gh') return GH_WRITES.includes(action) || (gesture === 'api' && rest.some((word) => /^(-[fFX]|--(raw-)?field|--input|--method)/.test(word)));
  if (program === 'rsync') return rest.some((word) => /^[^/\\]+:/.test(word));
  if (!named(DOWNLOADERS, program)) return false;
  // Une valeur calculée part avec l'adresse : `curl "https://…?k=$(cat .env)"`.
  return rest.some((word) => word.includes('$') || /^(--post|--body|--method|-body|-infile|-method)/i.test(word) || (program === 'curl' && SENDING.test(word)));
}

/** Dit seulement si aucune phrase ne parle déjà d'Internet. */
const ONLINE = {
  says: 'Elle communique avec Internet.',
  gestures: { git: 'clone fetch pull ls-remote', docker: 'pull', podman: 'pull' },
  also: (command) => named(`${DOWNLOADERS} http https gh nc ncat`, command.program) && !stays(command),
};

/** Dit d'un programme dont aucune règle ne parle : il peut tout faire, et la ligne ne le montre pas. */
const UNREAD = {
  says: 'Elle lance un programme : ce qu’il fait ne se lit pas dans cette ligne.',
  also: (command) => {
    const { sure, program, gesture, rest, scripts } = command;
    if (!sure || !program || QUIET.has(program) || scripts.length || has(rest, '--version', '--help', '-V')) return false;
    if (named(QUIET_GESTURES[program] || '', gesture)) return false;
    return ![...RULES, ONLINE].some((rule) => follows(rule, { ...command, writes: false })); // remplir un fichier ne dit rien du programme
  },
};

/** Elles lisent, affichent, ou ne créent que du vide. Tout programme absent d'ici est tenu pour inconnu. */
const QUIET = new Set([
  ...PREFIXES,
  ...`ls cat head tail less more wc sort uniq cut tr grep egrep fgrep rg ag ack find fd tree stat file du df pwd cd pushd popd echo printf
    date cal whoami id uname hostname uptime printenv export unset set read which whereis type test [ [[ ] true false : sleep wait ps top
    lsof ss netstat free jq yq diff cmp comm md5sum sha1sum sha256sum basename dirname realpath readlink seq clear history mkdir touch awk
    sed column nl tac rev fold xxd hexdump od strings man help for case esac fi done return exit break continue local shift { } curl wget
    dir cls where findstr get-childitem get-content get-location set-location select-string write-output write-host get-process test-path
    measure-object select-object where-object sort-object format-table format-list out-string convertto-json convertfrom-json`.split(/\s+/),
]);
const QUIET_GESTURES = {
  git: `status log show diff add commit branch tag stash switch checkout merge rebase cherry-pick revert remote describe blame grep init mv config
    worktree reflog shortlog notes apply am format-patch ls-files ls-tree rev-parse rev-list cat-file merge-base for-each-ref name-rev symbolic-ref`.replace(/\s+/g, ' '),
  docker: 'ps images logs inspect version info top stats', podman: 'ps images logs inspect version info top stats',
  'docker-compose': 'ps images logs top config ls', 'podman-compose': 'ps images logs top config ls',
  npm: 'ls list view outdated', pnpm: 'ls list view outdated', yarn: 'list info', pip: 'list show freeze', pipx: 'list', uv: 'tree', systemctl: 'status list-units',
};

function follows({ programs = '', gestures = {}, also }, command) {
  return named(programs, command.program) || named(gestures[command.program] || '', command.gesture) || Boolean(also?.(command));
}

/** Au-delà, la fin d'une commande n'est pas lue, et cela se dit : une ligne démesurée ne fige pas la page. */
const LONGEST = 50000;

/** Toutes les phrases que cette page peut dire d'une commande. */
export const PHRASES = [...RULES, ONLINE, UNREAD].map(({ says }) => says);

/** Les phrases qui préviennent, pour une ligne de commande. */
export function commandRisks(given) {
  const line = given.slice(0, LONGEST);
  const commands = commandsOf(line);
  const meets = (rule) => commands.some((command) => follows(rule, command));
  const whole = RULES.filter((rule) => rule.whole?.(commands, line));
  const met = RULES.filter((rule) => whole.includes(rule) || meets(rule));
  if (!met.some(({ online }) => online) && meets(ONLINE)) met.push(ONLINE);
  if (given.length > LONGEST || (!whole.length && meets(UNREAD))) met.push(UNREAD);
  return met.map(({ says }) => says);
}

/** Un fichier qui contient d'habitude un mot de passe, un jeton ou une clé. */
const SECRET = new RegExp([
  String.raw`(^|[\\/\s"'=<(@])(\.env(\.(?!example|sample|template)[\w-]+)?|\.netrc|\.npmrc|\.pypirc|\.git-credentials|id_(rsa|dsa|ecdsa|ed25519)|\.?credentials(\.json)?|\.aws|\.ssh|\.gnupg|\.kube)(?=$|[\\/\s"';|&<>()*])`,
  String.raw`\.(pem|pfx|p12|kdbx)(?=$|[\s"';|&<>()*])|gh/hosts\.yml|(^|[\\/\s"'=<(@.])secrets?\.(ya?ml|json|toml)\b`,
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
