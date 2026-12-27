// Lire une ligne de commande comme un shell la découpe, sans rien lancer : quels programmes, avec quels mots.
// Ce qui ne se lit pas jusqu'au bout devient le programme inconnu `?` : mieux vaut prévenir pour rien que se taire à tort.

const setOf = (names) => new Set(names.split(' '));

/** Placés devant une commande, ils la lancent telle quelle. */
export const PREFIXES = setOf('sudo doas pkexec runas run0 env xargs nice ionice timeout time nohup setsid stdbuf exec eval command watch');
/** Ils lancent une commande nommée quelque part dans leurs mots. */
const LAUNCHERS = setOf('su ssh wsl cmd busybox parallel uv poetry pipx docker podman');
/** Ils lancent le texte qui suit leur `-c`, ou celui qu'on leur envoie. */
const SHELLS = setOf('sh bash zsh dash ksh fish cmd powershell pwsh');
/** Ils lancent tout texte de plusieurs mots : `ssh serveur "rm x"`. */
const TEXT_RUNNERS = setOf('su ssh eval watch trap parallel wsl powershell pwsh');
/** Des mots de la grammaire du shell : la commande commence après eux. */
const GRAMMAR = setOf('if then elif else while until do !');
/** L'option de `find` et de `fd` après laquelle vient une commande. */
const FOUND = /^(-(exec|ok)(dir)?|-[xX]|--exec(-batch)?)$/;
/** Les options dont la valeur suit, avant le geste : `git -C site push`. */
const TAKES_VALUE = /^(-[CcoHR]|--(git-dir|work-tree|prefix|cwd|directory|project|proxy|context|repo|workspace))$/;
/** De même pour ce qui lance une commande : `sudo -u root apt install x`. */
const LAUNCHER_TAKES_VALUE = /^-[ugUsIa]$/;
/** Une sortie qui ne remplit aucun fichier : `>/dev/null`, `2>&1`. */
const NOWHERE = /^(&(\d+-?|-)|\/dev\/(null|stdout|stderr|tty)|\$null|nul)$/i;
/** Un programme rangé ailleurs que ceux de l'ordinateur n'est pas la commande connue du même nom : `./test`. */
const SYSTEM_PLACE = /^(\/(usr|bin|sbin|opt)\/|[a-z]:[\\/](windows|program files)\b)/i;
/** Les signes que `$'…'` écrit autrement. */
const ESCAPES = { n: '\n', r: '\r', t: '\t' };

/** Au-delà de ces mesures, que personne n'écrit à la main, on renonce à lire, et cela se dit. */
const DEEPEST = 30;
const LAUNCHED_WORDS = 60;
const SCRIPTS_IN_SCRIPTS = 4;
const UNREADABLE = { words: ['?'], fills: [], given: [] };

/**
 * Les commandes de `text`, chacune en `{ words, fills, given }` : ses mots sans leurs guillemets, les fichiers qu'elle remplit
 * (`> notes.md`), les textes qu'on lui donne (`<<FIN`). Un `$(…)` est une commande de plus, et laisse un `$` dans le mot qui le
 * porte. `asText` : `text` n'est lui-même qu'un texte, dont seuls les `$(…)` sont lancés.
 */
function read(text, { depth = 0, asText = false } = {}) {
  const found = [];
  let at = 0;
  let lost = false;

  const within = (reading) => {
    depth += 1;
    const got = depth > DEEPEST ? giveUp() : reading();
    depth -= 1;
    return got;
  };
  const giveUp = () => { lost = true; at = text.length; return ''; };

  /** Un `$` ou un accent grave : `$(commande)`, `$((calcul))`, `${nom:-autre}`, `$nom`. */
  const dollar = () => {
    const [mark] = /^(`|\$\(\(|\$[({]?)/.exec(text.slice(at, at + 3));
    at += mark.length;
    if (mark === '`') within(() => commands('`'));
    if (mark === '$(') within(() => commands(')'));
    if (mark === '$((') within(calculation);
    return mark === '${' ? `\${${within(() => quoted('}'))}}` : '$';
  };

  /** `((…))` : des nombres et des parenthèses, où seul un `$(…)` lance quelque chose. */
  const calculation = () => {
    for (let open = 2; open; ) {
      if (at >= text.length) return giveUp();
      if (/[$`]/.test(text[at])) { dollar(); continue; }
      if (text[at] === '(') open += 1;
      if (text[at] === ')') open -= 1;
      at += 1;
      if (open === 1 && text[at] !== ')') lost = true; // `((commande) ; autre)` : ce n'était pas un calcul
    }
    return '';
  };

  /** Un texte jusqu'à `closing`, où seuls comptent la barre, le `$` et l'accent grave. */
  const quoted = (closing) => {
    let got = '';
    while (text[at] !== closing) {
      if (at >= text.length) return giveUp();
      if (/[$`]/.test(text[at])) { got += dollar(); continue; }
      if (text[at] === '\\' && /[$`"\\\n]/.test(text[at + 1] || '')) at += 1;
      got += text[at];
      at += 1;
    }
    at += 1;
    return got;
  };

  /** Un texte entre apostrophes ; dans `$'…'`, la barre y garde un sens. */
  const literal = (escapes) => {
    let got = '';
    while (text[at] !== "'") {
      if (at >= text.length) return giveUp();
      if (escapes && text[at] === '\\') {
        at += 1;
        if (/[\dxuU]/.test(text[at] || '')) lost = true; // des lettres écrites en chiffres
        got += ESCAPES[text[at]] ?? text[at] ?? '';
      } else got += text[at];
      at += 1;
    }
    at += 1;
    return got;
  };

  /** `\;` vaut `;`. La barre de `C:\Outils` reste ; en fin de ligne, elle continue la commande. */
  const escaped = () => {
    const inPath = /[\w:.]/.test(text[at - 1] || '') && /[\w.]/.test(text[at + 1] || '');
    at += text[at + 1] === '\r' ? 3 : 2;
    return text[at - 1] === '\n' ? '' : `${inPath ? '\\' : ''}${text[at - 1] ?? ''}`;
  };

  /** Un mot sans ses guillemets, jusqu'au premier signe de `stops` ; vide s'il n'y en a pas ici. */
  const word = (closing, stops = /[\s;|&()<>]/) => {
    let got = '';
    while (at < text.length && !stops.test(text[at]) && !(closing === '`' && text[at] === '`')) {
      const [mark] = /^(\$?'|\$?"|[$`\\])?/.exec(text.slice(at, at + 2));
      if (/['"]/.test(mark)) at += mark.length;
      if (/'/.test(mark)) got += literal(mark.length > 1);
      else if (/"/.test(mark)) got += quoted('"');
      else if (mark === '\\') got += escaped();
      else if (mark) got += dollar();
      else { got += text[at]; at += 1; }
    }
    return got;
  };

  /** Les motifs d'un `case` ne sont pas des commandes : passer le prochain, sauf si c'est la fin. */
  const pattern = () => {
    while (/\s/.test(text[at] || '')) at += 1;
    if (text.startsWith('esac', at)) return;
    const end = text.indexOf(')', at);
    if (end < 0) giveUp(); else at = end + 1;
  };

  /** Lit des commandes jusqu'à `closing`, ou jusqu'au bout. */
  const commands = (closing) => {
    const waiting = []; // les `<<FIN` dont le texte commence à la ligne suivante
    let command = { words: [], fills: [], given: [] };
    let open = 0; // les parenthèses ouvertes ici
    let testing = false; // dans `[[ … ]]`, `>` et `&&` comparent
    const end = () => {
      if (command.words.length || command.fills.length) found.push(command);
      command = { words: [], fills: [], given: [] };
    };

    /** `> fichier`, `2>&1`, `< entrée`, `<<FIN`, `<<< "texte"`, `<(commande)`. */
    const redirect = () => {
      const [mark] = /^(<<<|<<-?|<[&>]?|&>>?|>[>|&]?)/.exec(text.slice(at, at + 3));
      at += mark.length;
      if (text[at] === '(') { at += 1; command.words.push('$'); within(() => commands(')')); return; }
      while (/[ \t]/.test(text[at] || '')) at += 1;
      const exact = /['"\\]/.test(text[at] || ''); // `<<'FIN'` : rien n'y est lancé
      const target = word(closing);
      if (/^<<-?$/.test(mark)) waiting.push({ owner: command, last: target, exact });
      else if (mark === '<<<') command.given.push(target);
      else if (/^([>&]|<>)/.test(mark) && !NOWHERE.test(mark === '>&' ? `&${target}` : target)) command.fills.push(target);
    };

    /** Les textes attendus, chacun jusqu'à la ligne qui ne contient que sa fin. */
    const takeTexts = () => {
      for (const { owner, last, exact } of waiting.splice(0)) {
        const from = at;
        let line = null;
        let to = at;
        while (line !== last) {
          if (at >= text.length) { giveUp(); to = at; break; }
          to = at;
          const next = text.indexOf('\n', at);
          at = next < 0 ? text.length : next + 1;
          line = text.slice(to, at).trim();
        }
        const body = text.slice(from, to);
        owner.given.push(body);
        if (!exact) for (const inner of read(body, { depth: depth + 1, asText: true })) found.push(inner);
      }
    };

    while (at < text.length && !(text[at] === closing && (closing === '`' || !(testing || open)))) {
      const two = text.slice(at, at + 2);
      if (two[0] === '\n') { at += 1; end(); takeTexts(); }
      else if (/\s/.test(two[0])) at += 1;
      else if (testing) testing = word(closing, /\s/) !== ']]';
      else if (two[0] === '#') while (at < text.length && text[at] !== '\n') at += 1;
      else if (two === '((') { at += 2; within(calculation); }
      else if (/^([<>]|&>)/.test(two)) redirect();
      else if (two === ';;') { at += 2; end(); pattern(); }
      else if (/^([;|&()]|[{}]([\s;|&)]|$))/.test(two)) {
        if (two[0] === '(') open += 1;
        if (two[0] === ')' && open) open -= 1;
        at += 1;
        end();
      } else {
        const got = word(closing);
        if (/^\d$/.test(got) && /[<>]/.test(text[at] || '')) continue; // `2>` : le numéro de la sortie
        if (!command.words.length && GRAMMAR.has(got)) continue;
        command.words.push(got);
        testing = got === '[[' && command.words.length === 1;
        if (got === 'in' && command.words[0] === 'case' && command.words.length === 3) { end(); pattern(); }
      }
    }
    if (testing || waiting.length || (closing && at >= text.length)) lost = true;
    at += 1;
    end();
  };

  if (depth > DEEPEST) return [UNREADABLE];
  if (asText) while (at < text.length) { if (/[$`]/.test(text[at])) dollar(); else at += text[at] === '\\' ? 2 : 1; }
  else commands();
  return lost ? [...found, UNREADABLE] : found;
}

/** La commande que celle-ci désigne en deux mots : `python -m pip`, `uv pip`, `docker compose` ; sinon rien. */
function renamed(program, rest) {
  if (/^(docker|podman)$/.test(program) && rest[0] === 'compose') return [`${program}-compose`, ...rest.slice(1)];
  if (/^(python|py)$/.test(program) && rest[0] === '-m' && rest[1]) return rest.slice(1);
  if (program === 'uv' && rest[0] === 'pip' && rest[1]) return rest;
  if (program === 'uv' && rest[0] === 'tool' && rest[1] === 'run') return ['uvx', ...rest.slice(2)];
  return null;
}

/**
 * `program` : le nom seul, en minuscules, sans dossier, extension ni version ; `elsewhere` : il n'est pas de l'ordinateur.
 * `gesture` et `action` : ses deux premiers mots qui ne sont pas des options (`gh pr create`).
 */
function commandOf([first, ...rest], turns = 3) {
  const name = first.split(/[\\/]/).at(-1).toLowerCase().replace(/\.(exe|cmd|bat)$/, '').replace(/^(python|pip|node|ruby|perl|php)[\d.]+$/, '$1');
  const program = first === '.' && rest.length ? 'source' : name;
  const other = turns && renamed(program, rest);
  if (other) return commandOf(other, turns - 1);
  const isName = (word, rank) => !/^[-+]/.test(word) && !TAKES_VALUE.test(rest[rank - 1] || '');
  const at = rest.findIndex(isName);
  const next = rest.findIndex((word, rank) => rank > at && isName(word, rank));
  return {
    program, elsewhere: /[\\/]/.test(first) && !SYSTEM_PLACE.test(first), rest, gesture: rest[at] || '', action: rest[next] || '', fills: [], given: [],
  };
}

/** Les mots où `command` nomme celle qu'elle lance ; vide si elle n'en lance pas. */
function launchedWords({ program, rest }) {
  if (program === 'find' || program === 'fd') return rest.slice(rest.findIndex((word) => FOUND.test(word)) + 1 || rest.length);
  if (/^(docker|podman)$/.test(program) && !rest.some((word) => word === 'exec' || word === 'run')) return [];
  if (program === 'command' && /^-[vV]$/.test(rest[0] || '')) return []; // elle dit seulement où est le programme
  return PREFIXES.has(program) || LAUNCHERS.has(program) ? rest : [];
}

/** Les textes que ce programme lance comme des commandes. `all` : il ne lance rien d'autre. */
function scriptsOf({ program, rest, given }) {
  const option = /^p(owershell|wsh)$/.test(program) ? /^-c(ommand)?$/i : /^(-[a-z]*c|\/c)$/i;
  const said = SHELLS.has(program) ? rest.filter((word, rank) => rank && option.test(rest[rank - 1])) : [];
  if (said.length) return { scripts: said, all: true };
  const several = TEXT_RUNNERS.has(program) ? rest.filter((word) => /\s/.test(word)) : [];
  const sent = TEXT_RUNNERS.has(program) || (SHELLS.has(program) && rest.every((word) => word.startsWith('-'))) ? given : [];
  const scripts = [...several, ...sent];
  return { scripts, all: scripts.length > 0 && (sent.length > 0 || !SHELLS.has(program)) };
}

/** La commande de `words`, puis tout ce qu'elle lance : `sudo nice -n 19 rm x` en compte trois à coup sûr. */
function chainOf(words) {
  const starts = new Set([0]); // où commence, à coup sûr, une commande
  let last = 0;
  let first = 0; // le premier mot lancé
  while (starts.size < LAUNCHED_WORDS) {
    const command = commandOf(words.slice(last));
    const launched = launchedWords(command);
    const next = launched.findIndex((word, rank) => !/^([-+\d]|\{\}|\w+=)/.test(word) && !LAUNCHER_TAKES_VALUE.test(launched[rank - 1] || ''));
    if (next < 0) break;
    last = words.length - launched.length + next;
    first ||= last;
    if (LAUNCHERS.has(command.program)) break; // `docker exec -it api rm x` : elle commence plus loin, on ne sait pas où
    if (TEXT_RUNNERS.has(command.program) && /\s/.test(words[last])) break; // `watch "rm x"` : un texte, lu à part
    starts.add(last);
  }
  const until = first && first + LAUNCHED_WORDS;
  const ranks = [...words.keys()].filter((rank) => starts.has(rank) || (rank >= first && rank < until && words[rank] !== '.'));
  const chain = ranks.map((rank) => ({ ...commandOf(words.slice(rank)), sure: starts.has(rank) }));
  const cut = starts.size === LAUNCHED_WORDS || (!starts.has(last) && words.length > until);
  return cut ? [...chain, { ...commandOf(UNREADABLE.words), sure: true }] : chain;
}

/**
 * Tout ce que lance `source`, y compris derrière `sudo`, dans un `bash -c "…"` ou un `$(…)`. `sure` : c'est bien un programme ;
 * sans lui, c'est un mot qui pourrait en être un. `shown` : tout ce qu'il lance se lit dans la ligne, et suit ici.
 */
export function commandsOf(source, level = 0) {
  return read(level > SCRIPTS_IN_SCRIPTS ? UNREADABLE.words[0] : source).flatMap(({ words, fills, given }) => {
    const start = words.findIndex((word) => !/^\w+\+?=/.test(word)); // `X=1 commande`
    if (start < 0) return fills.length ? [{ ...commandOf(['']), fills, sure: true }] : [];
    const [own, ...launched] = chainOf(words.slice(start));
    const all = [{ ...own, fills }, ...launched].map((command) => {
      const { scripts, all: shown } = scriptsOf({ ...command, given });
      return { ...command, scripts, shown };
    });
    const scripts = new Set(all.flatMap((command) => command.scripts));
    return [...all, ...[...scripts].flatMap((text) => commandsOf(text, level + 1))];
  });
}
