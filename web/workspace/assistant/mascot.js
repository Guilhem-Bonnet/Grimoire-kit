// La mascotte : une goutte d'encre en 2D qui montre ce que fait l'assistant. Ses humeurs sont des règles CSS
// (assistant.css) ; ici, seulement laquelle, où vont les yeux, et quand elle s'endort.

import { LONG_THOUGHT_S } from './phrases.js';
import { endsBadly, isSpeaking, isWaiting, lastExchange, runningStep } from './thread.js';

const DROP = `<svg xmlns="http://www.w3.org/2000/svg" class="mascot" viewBox="0 0 200 200" aria-hidden="true">
<ellipse class="m-shadow" cx="100" cy="186" rx="58" ry="7"/>
<g class="m-hop"><g class="m-lean"><g class="m-breath">
<g class="m-arm"><ellipse cx="172" cy="136" rx="14" ry="10" transform="rotate(-30 172 136)"/></g>
<path class="m-body" d="M100 16C106 16 110 27 114 40C128 70 170 92 170 130C170 161 142 180 100 180C58 180 30 161 30 130C30 92 72 70 86 40C90 27 94 16 100 16Z"/>
<ellipse class="m-shine" cx="62" cy="104" rx="9" ry="17" transform="rotate(24 62 104)"/>
<ellipse class="m-cheek" cx="60" cy="140" rx="8.5" ry="5"/><ellipse class="m-cheek" cx="140" cy="140" rx="8.5" ry="5"/>
<g class="m-eyes"><ellipse class="m-eye" cx="78" cy="118" rx="12.5" ry="14.5"/><ellipse class="m-eye" cx="122" cy="118" rx="12.5" ry="14.5"/>
<g class="m-gaze"><circle class="m-pupil" cx="78" cy="120" r="7"/><circle class="m-eye" cx="75.5" cy="117" r="2.3"/>
<circle class="m-pupil" cx="122" cy="120" r="7"/><circle class="m-eye" cx="119.5" cy="117" r="2.3"/></g></g>
<path class="m-line m-eyes-happy" d="M65 123Q78 105 91 123M109 123Q122 105 135 123"/>
<path class="m-line m-eyes-shut" d="M66 121H90M110 121H134"/>
<path class="m-line m-mouth m-smile" d="M89 141Q100 151 111 141"/>
<path class="m-pupil m-mouth m-open" d="M88 138Q100 140 112 138Q111 156 100 156Q89 156 88 138Z"/>
<path class="m-line m-mouth m-small" d="M94 142Q100 146 106 142"/>
<ellipse class="m-pupil m-mouth m-round" cx="100" cy="144" rx="5" ry="6"/>
<path class="m-line m-mouth m-flat" d="M93 144H107"/>
<path class="m-line m-mouth m-wavy" d="M88 145Q94 139 100 145T112 145"/>
</g></g></g>
<g class="m-prop m-dots"><circle cx="146" cy="40" r="5.5"/><circle cx="162" cy="32" r="5.5"/><circle cx="178" cy="40" r="5.5"/></g>
<g class="m-prop m-ask"><text x="144" y="52" transform="rotate(12 150 40)">?</text></g>
<g class="m-prop m-note" transform="rotate(-10 30 70)"><rect x="10" y="50" width="38" height="46" rx="6"/><path d="M18 64H40M18 74H40M18 84H32"/></g>
<g class="m-prop m-zzz"><text x="146" y="48">z</text><text x="162" y="30">z</text></g>
<g class="m-prop m-waves"><path d="M22 100Q12 118 22 136"/><path d="M8 92Q-8 118 8 144"/></g>
</svg>`;

const SLEEP_AFTER_MS = 40000;

/**
 * L'humeur qui dit ce que fait l'assistant. `typing`, `recording` : la personne écrit, le micro est ouvert ; `reading` : il
 * parle à voix haute ; `call` : où en est l'appel (`off` hors appel) ; `seconds` : depuis quand il cherche.
 */
export function moodOf(thread, { typing = false, recording = false, reading = false, call = 'off', seconds = 0, now = 0 } = {}) {
  const exchange = lastExchange(thread);
  if (reading) return 'speak';
  if (isWaiting(thread)) return 'ask';
  if (recording) return 'hear';
  if (!thread.busy) {
    if (call === 'transcribe' || call === 'think') return 'think';
    if (typing || call !== 'off') return 'listen';
    return endsBadly(exchange) ? 'sorry' : 'idle';
  }
  if (exchange && runningStep(exchange)) return 'work';
  if (isSpeaking(thread, now)) return 'speak';
  return seconds >= LONG_THOUGHT_S ? 'ponder' : 'think';
}

/** Dessine la mascotte. `signal` : la fin de la page, qui coupe ses écoutes et ses minuteurs. */
export function createMascot(signal) {
  const svg = new DOMParser().parseFromString(DROP, 'image/svg+xml').documentElement;
  let mood = 'idle';
  let brief = 0; // minuteur d'une humeur passagère
  let nap = 0;

  const show = (name) => { svg.dataset.mood = name; };

  function wake() {
    clearTimeout(nap);
    if (!brief) show(mood);
    if (mood === 'idle') nap = setTimeout(() => show('sleep'), SLEEP_AFTER_MS);
  }

  /** L'humeur du moment ; `forMs` : une humeur passagère, qui s'efface d'elle-même ou devant la suivante. */
  function set(name, forMs = 0) {
    if (!forMs && name === mood) return;
    clearTimeout(brief);
    brief = 0;
    if (forMs) {
      brief = setTimeout(() => { brief = 0; wake(); }, forMs);
      show(name);
    } else {
      mood = name;
      wake();
    }
  }

  function look(event) {
    const box = svg.getBoundingClientRect();
    const dx = event.clientX - (box.left + box.width / 2);
    const dy = event.clientY - (box.top + box.height * 0.6);
    const far = Math.max(160, Math.hypot(dx, dy));
    svg.style.setProperty('--look-x', `${((dx / far) * 6.5).toFixed(1)}px`);
    svg.style.setProperty('--look-y', `${((dy / far) * 5).toFixed(1)}px`);
    if (svg.dataset.mood === 'sleep') wake();
  }

  document.addEventListener('pointermove', look, { passive: true, signal });
  signal.addEventListener('abort', () => { clearTimeout(brief); clearTimeout(nap); }, { once: true });
  wake();
  return { element: svg, set };
}
