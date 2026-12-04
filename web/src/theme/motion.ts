/*
 * The motion of web/DESIGN.md that a component needs in code. The tokens and the reduced
 * motion rule are in src/index.css: where motion is reduced every transition is instant,
 * so what waits here on a transition waits for nothing.
 */

/**
 * A small popup that opens from its button (the chat menu, chat details): it grows from
 * the button as it fades in, and closes faster, fading only.
 */
export const POPUP_MOTION =
  'origin-(--transform-origin) transition-[opacity,scale] duration-(--motion-fast) ease-out data-starting-style:scale-96 data-starting-style:opacity-0 data-ending-style:opacity-0 data-ending-style:duration-(--motion-press)'

/** Resolves once the transitions running on `element` now have ended or were called off. */
export async function afterTransitions(element: Element): Promise<void> {
  // Asking for the animations brings the element's style up to date first, so a
  // transition that a change just made is among them.
  await Promise.allSettled(element.getAnimations().map((animation) => animation.finished))
}

/**
 * Slides `element` from `shift` pixels to the side of where it now is back into its place,
 * by its own translate transition; with `fade`, it fades in as it comes.
 */
export function slideFrom(element: HTMLElement, shift: number, fade = false): void {
  const { style } = element
  style.transition = 'none'
  style.translate = `${shift}px 0`
  if (fade) style.opacity = '0'
  // Reading the style settles the start, so the transition runs from there.
  void getComputedStyle(element).translate
  style.transition = ''
  style.translate = ''
  style.opacity = ''
}
