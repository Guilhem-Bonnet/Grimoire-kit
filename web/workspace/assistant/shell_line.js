// Lire une ligne de commande comme un shell la découpe, sans rien lancer : quels programmes, avec quels mots.

const setOf = (names) => new Set(names.split(' '));

/** Placés devant une commande, ils la lancent telle quelle. */
export const PREFIXES = setOf('sudo doas pkexec runas run0 env xargs nice ionice timeout time nohup setsid stdbuf exec command watch then do else elif if while until !');
/** Ils lancent une commande nommée quelque part dans leurs mots. */
const LAUNCHERS = setOf('su ssh wsl cmd busybox parallel uv poetry pipx docker podman');
/** Ils lisent une commande dans un texte entre guillemets : `bash -c "…"`. */
const SHELLS = setOf('sh bash zsh dash ksh fish su ssh eval watch trap parallel wsl cmd powershell pwsh');
/** L'option d'un shell suivie du texte qu'il lance : `bash -lc "…"`. */
const TEXT_FOLLOWS = /^(-[a-z]*c|\/c|-command)$/i;
/** L'option de `find` et de `fd` après laquelle vient une commande. */
const FOUND = /^(-(exec|ok)(dir)?|-[xX]|--exec(-batch)?)$/;
/** Les options dont la valeur suit, avant le geste : `git -C site push`. */
const TAKES_VALUE = /^(-[CcoHR]|--(git-dir|work-tree|prefix|cwd|directory|project|proxy|context|repo|workspace))$/;
/** De même pour ce qui lance une commande : `sudo -u root apt install x`. */
const LAUNCHER_TAKES_VALUE = /^-[ugUsIa]$/;
/** Une sortie qui ne remplit aucun fichier : `>/dev/null`, `2>&1`. */
const TO_NOWHERE = /^>{1,2}\|?\s*(&|\/dev\/(null|stdout|stderr)\b|nul\b)/i;

const LAUNCHED_WORDS = 60;
const DEPTH = 4;

/**
 * Ce qu'un `<<FIN … FIN` contient est un texte donné à la commande, pas une suite de commandes : il part dans `texts`, et la
 * ligne garde `<<` et son rang.
 */
function setTextsApart(source) {
  const lines = source.split('\n');
  const last = new Map(lines.map((line, rank) => [line.trim(), rank]));
  const kept = [];
  const texts = [];
  for (let at = 0; at < lines.length; at += 1) {
    const [mark, , end] = /(?<!<)<<-?[ \t]*(["']?)([\w.-]+)\1/.exec(lines[at]) || [];
    if (!mark || !(last.get(end) > at)) { kept.push(lines[at]); continue; }
    kept.push(lines[at].replace(mark, `<<${texts.length} `));
    const from = at + 1;
    do at += 1; while (lines[at].trim() !== end);
    texts.push(lines.slice(from, at).join('\n'));
  }
  return { line: kept.join('\n'), texts };
}

/**
 * Les commandes de `line`, chacune en liste de mots sans leurs guillemets. Ce qui est entre guillemets ne sépare rien ; un
 * `$(…)` est une commande de plus, et laisse un `$` dans le mot qui la porte. `writes` : elle remplit un fichier (`> notes.md`).
 */
function split(line) {
  const found = [];
  const open = []; // les commandes dont un `$(…)` a interrompu la lecture
  let now = { words: [], word: null, quote: '', writes: false };
  const add = (text) => { now.word = (now.word ?? '') + text; };
  const endWord = () => { if (now.word !== null) now.words.push(now.word); now.word = null; };
  const endCommand = () => {
    endWord();
    if (now.words.length || now.writes) found.push({ words: now.words, writes: now.writes });
    Object.assign(now, { words: [], writes: false });
  };
  const enter = (closing) => { add('$'); open.push(now); now = { words: [], word: null, quote: '', writes: false, closing }; };
  const leave = () => { endCommand(); now = open.pop(); };
  for (let at = 0; at < line.length; at += 1) {
    const char = line[at];
    if (now.quote === "'") {
      if (char === "'") now.quote = ''; else add(char);
    } else if (char === '\\') {
      at += 1;
      if (/[\w.]/.test(line[at] || '') && /[\w:.]/.test(line[at - 2] || '')) add('\\'); // `C:\Outils\x`, pas un échappement
      if (line[at] === '\r') at += 1;
      if (line[at] !== '\n') add(line[at] ?? '');
    } else if (char === '`' && now.closing === '`') leave();
    else if (char === '`') enter('`');
    else if (char === '$' && line.startsWith('((', at + 1) && line.includes('))', at)) { add('$'); at = line.indexOf('))', at) + 1; } // un calcul
    else if (char === '$' && line[at + 1] === '(') { at += 1; enter(')'); }
    else if (now.quote) {
      if (char === '"') now.quote = ''; else add(char);
    } else if (char === '"' || char === "'") { now.quote = char; add(''); }
    else if (char === '#' && now.word === null) { while (at + 1 < line.length && line[at + 1] !== '\n') at += 1; } // un commentaire
    else if (char === ')' && now.closing === ')') leave();
    else if (char === '<') {
      const [mark] = /^<<\d+ /.exec(line.slice(at, at + 12)) || [];
      endWord();
      if (mark) { add(mark.trim()); endWord(); at += mark.length - 1; }
    }
    else if (char === '>') {
      if (/^\d$/.test(now.word ?? '')) now.word = null; // `2>` : le numéro de la sortie
      endWord();
      now.writes ||= !TO_NOWHERE.test(line.slice(at, at + 40));
      while (/[>|&]/.test(line[at + 1] || '')) at += 1;
    } else if (/[\n;|()]/.test(char) || (char === '&' && line[at + 1] !== '>')) endCommand();
    else if (/\s/.test(char)) endWord();
    else if (char !== '&') add(char);
  }
  while (open.length) leave();
  endCommand();
  return found;
}

/**
 * `program` : le nom seul, en minuscules, sans dossier, extension ni version. `gesture` et `action` : ses deux premiers mots qui
 * ne sont pas des options (`gh pr create`).
 */
function commandOf([first, ...rest], writes = false) {
  const name = first.split(/[\\/]/).at(-1).toLowerCase().replace(/\.(exe|cmd|bat)$/, '').replace(/^(python|pip|node|ruby|perl|php)[\d.]+$/, '$1');
  const program = first === '.' && rest.length ? 'source' : name;
  if (/^(docker|podman)$/.test(program) && rest[0] === 'compose') return commandOf([`${program}-compose`, ...rest.slice(1)], writes);
  if (/^(python|py)$/.test(program) && rest[0] === '-m' && rest[1]) return commandOf(rest.slice(1), writes); // `python -m pip`
  if (program === 'uv' && rest[0] === 'pip' && rest[1]) return commandOf(rest, writes);
  if (program === 'uv' && rest[0] === 'tool' && rest[1] === 'run') return commandOf(['uvx', ...rest.slice(2)], writes);
  const [gesture = '', action = ''] = rest.filter((word, rank) => !/^[-+]/.test(word) && !TAKES_VALUE.test(rest[rank - 1] || ''));
  return { first, program, rest, gesture, action, writes };
}

/** Les mots où `command` nomme celle qu'elle lance ; vide si elle n'en lance pas. */
function launchedWords({ program, rest }) {
  if (program === 'find' || program === 'fd') return rest.slice(rest.findIndex((word) => FOUND.test(word)) + 1 || rest.length);
  if (/^(docker|podman)$/.test(program) && !rest.some((word) => word === 'exec' || word === 'run')) return [];
  if (program === 'command' && /^-[vV]$/.test(rest[0] || '')) return []; // elle dit seulement où est le programme
  return PREFIXES.has(program) || LAUNCHERS.has(program) ? rest : [];
}

/** Les textes que ce shell lance comme des commandes. */
function scriptsOf({ program, rest }, texts) {
  if (!SHELLS.has(program)) return [];
  return rest.flatMap((word, rank) => {
    if (/^<<\d+$/.test(word)) return [texts[word.slice(2)] || ''];
    return /\s/.test(word) || TEXT_FOLLOWS.test(rest[rank - 1] || '') ? [word] : [];
  });
}

/**
 * Tout ce que lance `source`, y compris derrière `sudo`, dans un `bash -c "…"` ou un `$(…)`. `sure` : c'est bien un programme ;
 * sans lui, c'est un mot qui pourrait en être un (`docker exec -it api rm x` : on ne sait pas où commence la commande).
 * `scripts` : les textes que ce shell lance ; leurs commandes suivent les siennes.
 */
export function commandsOf(source, depth = 0) {
  const { line, texts } = setTextsApart(source);
  return split(line).flatMap(({ words, writes }) => {
    while (words.length && /^\w+=/.test(words[0])) words.shift(); // `X=1 commande`
    if (!words.length) return writes ? [{ ...commandOf([''], writes), sure: true }] : [];
    const own = { ...commandOf(words, writes), sure: true };
    const launched = launchedWords(own).slice(0, LAUNCHED_WORDS);
    const next = launched.findIndex((word, rank) => !/^([-+\d]|\{\}|\w+=)/.test(word) && !LAUNCHER_TAKES_VALUE.test(launched[rank - 1] || ''));
    const after = launched.flatMap((word, rank) => (word === '.' && rank !== next ? [] : [
      { ...commandOf(launched.slice(rank)), sure: rank === next && !LAUNCHERS.has(own.program) },
    ]));
    const all = [own, ...after].map((command) => ({ ...command, scripts: depth < DEPTH ? scriptsOf(command, texts) : [] }));
    const scripts = new Set(all.flatMap((command) => command.scripts));
    return [...all, ...[...scripts].flatMap((text) => commandsOf(text, depth + 1))];
  });
}
