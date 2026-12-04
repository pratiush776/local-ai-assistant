/** Positioning takes pixels: this many rem, at the page's root size now. */
export function rem(count: number): number {
  return count * Number.parseFloat(getComputedStyle(document.documentElement).fontSize)
}
