// Une page redessinée entre l'appui et le relâchement fait perdre le clic : le bouton visé n'existe plus.

const HELD_MAX_MS = 1500; // un relâchement jamais vu (souris sortie de la fenêtre) ne bloque pas la page

/** Surveille les appuis sur `target` ; rend `released()`, une promesse tenue dès qu'aucun appui n'est en cours. */
export function pressWatch(target) {
  let held = null;
  const free = () => {
    if (!held) return;
    const { resolve, timer } = held;
    held = null;
    clearTimeout(timer);
    resolve();
  };
  target.addEventListener('pointerdown', (event) => {
    if (held || event.button) return; // un clic droit ouvre un menu : son relâchement ne se voit pas toujours
    held = { timer: setTimeout(free, HELD_MAX_MS) };
    held.promise = new Promise((resolve) => { held.resolve = resolve; });
  }, true);
  // Le clic suit le relâchement : il doit encore trouver son bouton.
  for (const end of ['pointerup', 'pointercancel']) target.addEventListener(end, () => setTimeout(free, 0), true);
  return () => (held ? held.promise : Promise.resolve());
}

/** Les appuis sur cette page ; hors d'un navigateur (essais), il n'y en a pas. */
export const released = pressWatch(globalThis.window ?? { addEventListener() {} });
