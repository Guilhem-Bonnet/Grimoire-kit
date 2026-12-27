// Ce qu'une action peut faire de sérieux, en mots simples. Des règles fixes, sans modèle : elles ne coûtent aucun jeton.
// Elles préviennent et ne rassurent jamais. Un programme que l'on ne connaît pas est dit tel : seules les commandes de
// `QUIET`, qui lisent ou rangent, passent sans un mot.

import { factsOf } from '../tool_call.js';
import { PREFIXES, commandsOf } from './shell_line.js';

/** `rest` contient-il un de ces mots, tel quel ? Ou un mot de cette forme ? */
const has = (rest, ...words) => rest.some((word) => words.includes(word));
const any = (rest, shape) => rest.some((word) => shape.test(word));
const named = (names, name) => Boolean(name) && ` ${names} `.includes(` ${name} `);

const DOWNLOADERS = 'curl wget iwr irm invoke-webrequest invoke-restmethod';
const SHELLS = 'sh bash zsh dash ksh fish iex invoke-expression eval source';
const INTERPRETERS = 'python node perl ruby php deno bun';
const CLOUDS = 'kubectl helm terraform tofu ansible-playbook aws gcloud az vercel netlify firebase heroku fly flyctl wrangler';

/** `curl` envoie au lieu de lire : des données, un fichier, ou une méthode qui écrit. */
const SENDING = /^(-[a-zA-Z]*[dFT]|-d.*|--(data|form|json|upload-file)[\w-]*(=.*)?|(-X|--request=)?(POST|PUT|PATCH|DELETE))$/;
const GH_WRITES = 'create edit comment merge close reopen review upload fork set ready rename archive delete lock run rerun cancel sync'.split(' ');

/** L'adresse d'un programme de cet ordinateur ; dans `localhost:x@ailleurs.fr`, ce n'est qu'un nom de compte. */
const HERE = /^(\w+:\/\/)?(localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|\[::1\])(?=[:/?]|$)(?![^/?#]*@)/i;
/** Les options dont la valeur suit : tout autre mot est une adresse. */
const WEB_TAKES_VALUE = {
  curl: /^(-[a-zA-Z]*[odHuXFTAbcCeEKmPrUwyYz]|--(output|data|json|header|user|request|form|upload-file|cookie|referer|write-out|max-time|connect-timeout|retry)[\w-]*)$/,
  wget: /^(-[a-zA-Z]*[aioOPtTUw]|--(output|header|user|password|timeout|tries|method|post|body|directory)[\w-]*)$/,
};
/** Elle change le chemin de ce qui part : `curl --proxy ailleurs.fr`. */
const DETOUR = /^(-[a-zA-Z]*x|--(proxy|preproxy|socks|resolve|connect-to))/;

/** Toutes ses adresses sont-elles de cet ordinateur ? Rien n'en sort alors. */
function stays({ program, rest }) {
  const valued = WEB_TAKES_VALUE[program] || /^-(outfile|method|body|headers|contenttype|timeoutsec)$/i;
  const isAddress = named(DOWNLOADERS, program)
    ? (word, rank) => !word.startsWith('-') && !valued.test(rest[rank - 1] || '')
    : (word) => /^\w+:\/\//.test(word) || HERE.test(word);
  const addresses = rest.filter(isAddress);
  return addresses.length > 0 && addresses.every((word) => HERE.test(word)) && !any(rest, DETOUR);
}

/** Lance-t-elle un programme pris dans un fichier ou dans ce qu'on lui envoie ? `python -c "…"` lance ce qui est écrit là. */
const runsWhatItReads = ({ elsewhere, program, rest, sure }) => named(SHELLS, program)
  || (named(INTERPRETERS, program) ? !has(rest, '-c', '-e') || any(rest, /\$/) : sure && elsewhere);

/** Ce qui, après le geste, fait perdre du travail : `git checkout -- notes.md`. */
const GIT_LOSES = {
  restore: (after) => !has(after, '--staged', '-S') || any(after, /^(--worktree|-[a-zA-Z]*W)/),
  checkout: (after) => {
    const names = after.filter((word) => !word.startsWith('-'));
    const creates = has(after, '-b', '-t', '--track', '--orphan');
    return any(after, /^(--|\.|--force|-B|-[a-zA-Z]*f[a-zA-Z]*)$/) || (!creates && (names.length > 1 || any(names, /(\.[a-z]\w*|[\\/])$/i)));
  },
  switch: (after) => any(after, /^(-[a-zA-Z]*f[a-zA-Z]*|-C|--force|--force-create|--discard-changes)$/),
  stash: (after) => has(after, 'drop', 'clear'),
  branch: (after) => any(after, /^(-[a-zA-Z]*[Df][a-zA-Z]*|--force)$/),
  reflog: (after) => has(after, 'expire', 'delete'),
  push: (after) => any(after, /^(-[a-zA-Z]*[fd][a-zA-Z]*|--(delete|mirror|prune)|--force.*|[+:]\w.*)$/),
  worktree: (after) => has(after, 'remove') && any(after, /^(-f+|--force)$/),
};

const ERASES = 'Elle peut effacer des fichiers, sans passer par la corbeille.';

/** Un disque entier, et non un fichier : `/dev/sda`. */
const DISK = /^\/dev\/(sd|hd|vd|xvd|nvme|mmcblk|r?disk)/;

/** Elle montre ce que contient une archive, sans rien en sortir. */
const listsArchive = ({ program, rest }) => (program === 'tar' && (/^[a-zA-Z]*t/.test(rest[0] || '') || any(rest, /^(-[a-zA-Z]*t|--list$)/)))
  || (program === 'unzip' && any(rest, /^-[a-zA-Z]*[lptvZ]/));

/** L'option qui lui fait remplir un fichier : `sort -o`, `curl -O`, `sed -i`. */
const SAVES = {
  sed: /^(-[a-zA-Z]*i|--in-place)/, perl: /^-[a-zA-Z]*i/, yq: /^(-[a-zA-Z]*i|--inplace)/, sort: /^(-[a-zA-Z]*o|--output)/,
  curl: /^(-[a-zA-Z]*[oO]|--output|--remote-name)/, wget: /./, iwr: /^-outfile/i, 'invoke-webrequest': /^-outfile/i,
};
/** … sauf si elle n'en garde rien : `curl -o /dev/null`, `wget -qO-`. */
const SAVES_NOWHERE = /(^| )(--spider|(-[a-zA-Z]*o|--output(-document)?)[ =]?(-|\/dev\/(null|stdout)|nul))( |$)/i;
const saves = ({ program, rest }) => any(rest, SAVES[program] || /(?!)/) && !SAVES_NOWHERE.test(rest.join(' '));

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
    also: ({ program, rest, fills }) => program.startsWith('mkfs') || (program === 'format' && any(rest, /^[a-z]:/i))
      || any(fills, DISK) || (named('cp mv tee', program) && any(rest, DISK)),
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
    says: ERASES,
    programs: 'rm rmdir unlink shred truncate del erase rd remove-item',
    gestures: { git: 'clean rm' },
    also: ({ program, rest }) => (program === 'find' && has(rest, '-delete')) || (program === 'rsync' && any(rest, /^--del/)),
  },
  {
    says: 'Elle peut faire perdre du travail qui n’est enregistré nulle part ailleurs.',
    gestures: { git: 'reset clean filter-branch update-ref' },
    also: ({ program, gesture, rest }) => program === 'git' && Boolean(GIT_LOSES[gesture]?.(rest.slice(rest.indexOf(gesture) + 1))),
  },
  {
    says: 'Elle peut effacer des données.',
    programs: 'dropdb',
    also: ({ program, rest }) => (/^(docker|podman)(-compose)?$/.test(program) && (has(rest, 'rm', 'rmi', 'prune') || (has(rest, 'down') && has(rest, '-v', '--volumes'))))
      || (named(CLOUDS, program) && any(rest, /^(delete|destroy|rm|rb|remove|terminate|uninstall|purge)\b/))
      || (program === 'gh' && has(rest, 'delete')) || (named(`gh ${DOWNLOADERS}`, program) && any(rest, /^(-X|--(request|method)=)?DELETE$/i)),
    whole: (commands, line) => commands.some((command) => command.sure && !isQuiet(command))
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
    also: ({ program, gesture, rest }) => (program === 'yarn' && !gesture) || (program === 'pacman' && any(rest, /^-S/)) || (program === 'uv' && gesture === 'tool' && has(rest, 'install')),
  },
  {
    says: 'Elle écrit dans des fichiers, et peut remplacer ce qu’ils contiennent.',
    programs: 'mv cp tee ln patch move copy ren move-item copy-item rename-item set-content add-content clear-content out-file',
    also: (command) => command.fills.length > 0 || saves(command) || (named('tar unzip', command.program) && !listsArchive(command)),
  },
];

function sendsAway({ program, gesture, action, rest }) {
  if (program === 'gh') return GH_WRITES.includes(action) || (gesture === 'api' && any(rest, /^(-[fFX]|--(raw-)?field|--input|--method)/));
  if (program === 'rsync') return any(rest, /^[^/\\]+:/);
  if (!named(DOWNLOADERS, program)) return false;
  // Une valeur calculée part avec l'adresse : `curl "https://…?k=$(cat .env)"`.
  return any(rest, /\$|^(--post|--body|--method|-body|-infile|-method)/i) || (program === 'curl' && any(rest, SENDING));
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
    if (!command.sure || !command.program || command.shown || isQuiet(command) || onlyAsks(command)) return false;
    return ![...RULES, ONLINE].some((rule) => follows(rule, { ...command, fills: [] })); // remplir un fichier ne dit rien du programme
  },
};

/** Elle demande seulement sa version ou son aide à un programme installé : `node --version`, `cargo build --help`. */
const onlyAsks = (command) => /^(--version|--help|-V)$/.test(command.rest.at(-1) || '') && !command.elsewhere
  && (command.rest.length === 1 || !runsWhatItReads(command));

/** Rien à en dire : elle ne fait que lire ou ranger. Un programme du même nom pris dans un dossier à soi reste inconnu. */
const isQuiet = (command) => !command.elsewhere && !any(command.rest, NOT_QUIET_WITH[command.program] || /(?!)/)
  && (QUIET.has(command.program) || named(QUIET_GESTURES[command.program] || '', command.gesture) || listsArchive(command));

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
  git: `status log show diff add commit branch tag stash switch checkout restore merge rebase cherry-pick revert remote describe blame grep init mv config
    worktree reflog shortlog notes apply am format-patch ls-files ls-tree rev-parse rev-list cat-file merge-base for-each-ref name-rev symbolic-ref`.replace(/\s+/g, ' '),
  docker: 'ps images logs inspect version info top stats', podman: 'ps images logs inspect version info top stats',
  'docker-compose': 'ps images logs top config ls', 'podman-compose': 'ps images logs top config ls',
  npm: 'ls list view outdated', pnpm: 'ls list view outdated', yarn: 'list info', pip: 'list show freeze', pipx: 'list', uv: 'tree', systemctl: 'status list-units',
};

/** Avec ces mots, une commande de la liste sait aussi lancer un programme ou remplir un fichier. */
const NOT_QUIET_WITH = {
  awk: /system\s*\(|\|\s*"|"\s*\||>\s*"|^-[fi]/, sed: /(^|[\d$/;}])\s*[ewW]( |$)|\/[gIip\d]*[ew](?=$|[\s;}])/, env: /^(-S|--split-string)/, find: /^-f(print|ls)/,
  sort: /^--compress/, rg: /^--pre\b/, man: /^-[PH]/, tree: /^-o/, xxd: /^-r/, history: /^-[acdrw]/, less: /^\+/,
  git: /^(--exec|--output|--open|-O|alias\.|core\.(pager|editor|hookspath|fsmonitor|sshcommand)|(filter|diff|credential)\.)/i,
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
  const { command, others } = factsOf(call);
  const line = command || (call.kind === 'execute' ? call.title || '' : '');
  const places = (call.locations || []).map((place) => place.path || '').join(' ');
  const says = new Set(line ? commandRisks(line) : []);
  if (line && !command && others) says.add(UNREAD.says); // le titre tient lieu de commande, et le reste dit peut-être autre chose
  if (call.kind === 'delete') says.add(ERASES);
  if (call.outside) says.add('C’est en dehors de ton projet.');
  if (SECRET.test(`${line} ${places}`)) says.add('Ce fichier contient d’habitude des mots de passe ou des clés.');
  return [...says];
}
