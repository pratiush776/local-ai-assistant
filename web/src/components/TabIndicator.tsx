import { useEffect, useLayoutEffect, useRef } from 'react'
import type { AppTab } from '../core/types'

/**
 * The chosen tab's look, one for the whole line of tabs (AppList): a layer of the island's
 * ink holding a copy of the tabs laid out as they are (their line's and each tab's
 * classes, as AppList draws them) in the paper's colour, clipped to the chosen tab alone.
 * Another tab chosen, the clip slides to it (200ms, ease-out): one solid pill, the gaps
 * between the tabs included, and the text's colour changes as it passes; a tab chosen
 * again before it got there turns it from where it is. None chosen (a search), it is not
 * drawn. Only drawn: a press goes to the tab under it, and screen readers hear the tab's
 * own `aria-pressed`. Where motion is reduced it moves at once.
 */
export function TabIndicator({ tabs, chosen }: { tabs: AppTab[]; chosen: string | null }) {
  const copy = useRef<HTMLDivElement>(null)
  // The tab it was last placed on, `undefined` before it was placed.
  const placed = useRef<string | null | undefined>(undefined)

  useLayoutEffect(() => {
    if (!copy.current) return
    place(copy.current, placed.current !== undefined && placed.current !== null && chosen !== null)
    placed.current = chosen
  }, [chosen, tabs])

  // The line rewraps as the island's width changes: the fill goes with its tab at once.
  useEffect(() => {
    const layer = copy.current
    const line = layer?.parentElement
    if (!layer || !line) return
    let size = `${line.offsetWidth} ${line.offsetHeight}`
    const observer = new ResizeObserver(() => {
      const now = `${line.offsetWidth} ${line.offsetHeight}`
      if (now === size) return
      size = now
      place(layer, false)
    })
    observer.observe(line)
    return () => observer.disconnect()
  }, [])

  return (
    <div
      ref={copy}
      aria-hidden="true"
      data-tab-indicator=""
      className="pointer-events-none absolute inset-0 flex flex-wrap gap-2 bg-ink px-5 pt-3 pb-3.5 [clip-path:inset(50%)] transition-[clip-path] duration-(--motion-base) ease-out @max-[32rem]:right-auto @max-[32rem]:w-max @max-[32rem]:min-w-full @max-[32rem]:flex-nowrap @max-[32rem]:gap-1.5 @max-[32rem]:px-3.5 @max-[32rem]:pt-2.5 @max-[32rem]:pb-3"
    >
      {tabs.map((tab) => (
        <span
          key={tab.id}
          className="flex min-h-9 shrink-0 items-center rounded-full border border-transparent px-3.5 text-[0.875rem] font-semibold whitespace-nowrap text-paper @max-[32rem]:min-h-8 @max-[32rem]:px-3 @max-[32rem]:text-meta"
        >
          {tab.label}
        </span>
      ))}
    </div>
  )
}

/**
 * Clips the indicator `layer` to the chosen tab of its line (the tab pressed, by its
 * `aria-pressed`), or to nothing; with `slide`, by its transition, else at once.
 */
function place(layer: HTMLElement, slide: boolean) {
  const tab = layer.parentElement?.querySelector<HTMLElement>(':scope > [aria-pressed="true"]')
  if (!slide) layer.style.transition = 'none'
  layer.style.clipPath = tab
    ? `inset(${tab.offsetTop}px ${layer.offsetWidth - tab.offsetLeft - tab.offsetWidth}px ${
        layer.offsetHeight - tab.offsetTop - tab.offsetHeight
      }px ${tab.offsetLeft}px round 100rem)`
    : ''
  if (slide) return
  // Reading the clip settles it where it is, with no transition; then the class's own.
  void getComputedStyle(layer).clipPath
  layer.style.transition = ''
}
