// « Me parler à voix haute » : activer la voix d'un clic, ou dire ce qui manque sur l'ordinateur où tourne Grimoire.
// Rien ne se télécharge et aucun micro ne s'ouvre sans un clic ici.

import { commandLine, el, sheet } from './dom.js';
import { voiceStage } from './phrases.js';

/** Pendant un téléchargement, la page demande où il en est. */
const LOOK_AGAIN_MS = 3000;

/** `call` : l'appel, qui connaît la voix (`call.js`) ; `signal` : la fin de la page. */
export function createVoiceChoice({ call, signal }) {
  let problem = '';
  let again = 0;
  let preparing = false;
  const panel = sheet({ title: 'Me parler à voix haute', name: 'aloud', fill });
  signal.addEventListener('abort', () => clearTimeout(again), { once: true });

  const button = (text, click, main = false) => el('button', { type: 'button', class: `btn${main ? ' pri' : ''}`, 'data-key': text, text, on: { click } });

  /** Ce qu'on peut faire, selon où en est la voix (`voiceStage`). */
  const GESTURES = {
    on: () => [button('Parler', talk, true), button('Désactiver la voix', () => choose(false))],
    off: () => [button('Activer la voix', () => choose(true), true)],
    failed: () => [button('Réessayer', () => choose(true), true)],
    engine: () => [button('C’est installé', () => choose(true), true)],
    preparing: () => [],
    blocked: () => [],
  };

  function fill() {
    const config = call.voice();
    const remark = problem && el('p', { class: 'as-remark', 'data-kind': 'error', text: `Ça n’a pas marché : ${problem}` });
    if (!config) return [remark, el('p', { text: 'Je ne sais pas encore si tu peux me parler ici. Réessaie dans un instant.' })].filter(Boolean);
    const { stage, text } = voiceStage(config);
    return [
      remark,
      el('p', { role: 'status', text }),
      stage === 'engine' && commandLine(config.setup.command),
      el('p', { class: 'as-voice', text: 'Ta voix est transcrite sur l’ordinateur où tourne Grimoire et n’en sort pas : seul le texte part, comme un message écrit.' }),
      el('div', { class: 'as-ask-answers' }, ...GESTURES[stage]()),
    ].filter(Boolean);
  }

  /** Redit où en est la voix, et y revient tant que quelque chose se télécharge. Sans réponse du serveur, on redemande. */
  async function show() {
    clearTimeout(again);
    const config = call.voice();
    if (config) preparing = config.setup.preparing;
    if (panel.isOpen() && (config || !preparing)) await panel.refill();
    if (!signal.aborted && preparing) again = setTimeout(async () => { await call.refresh(); show(); }, LOOK_AGAIN_MS);
  }

  async function choose(on) {
    try {
      await call.choose(on);
      problem = '';
    } catch (error) {
      problem = error.message;
      await call.refresh(); // ce qui a été refusé n'est peut-être plus ce qui s'affiche
    }
    await show();
  }

  function talk() {
    panel.close();
    call.talk();
  }

  return {
    element: panel.element,
    async open() { await panel.open(); show(); },
    /** « Parler » avant que la voix soit activée : s'il ne manque que l'accord, ce clic le donne ; sinon la page dit quoi faire. */
    async begin() {
      if (voiceStage(call.voice()).stage === 'off' && !call.voice().setup.missing) await choose(true);
      if (signal.aborted) return; // la personne a quitté la page entre-temps
      if (call.available()) call.talk();
      else await this.open();
    },
  };
}
