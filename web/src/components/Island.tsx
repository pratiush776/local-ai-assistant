import { useCallback, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import { IslandCheer, useGrown, useIslandHeight, useQuestionRoom, type IslandPhase } from '../theme/island'
import { reducedMotion } from '../theme/motion'

interface Props {
  ref: RefObject<HTMLElement | null>
  phase: IslandPhase
  /** It opens out of the pill, not out of Splash. */
  unfolding: boolean
  /** It has folded into the pill, and eases to the next app's title. */
  folded: boolean
  /** The app's name, for the region ("Splash island: Mail"). */
  label: string
  /** The app is as high as its own content, with no floor (`fitsContent`: the Clock). */
  fits?: boolean
  /** Today's details and questions keep a readable line length and a taller cap. */
  day?: boolean
  drawer?: boolean
  /** The question that waits in the chat under it (its id): the island ends above its card. */
  asked?: string
  /** The box the chat scrolls in. */
  chat?: RefObject<HTMLElement | null>
  children: ReactNode
}

/**
 * Splash island: Splash grown into a box at the top centre of the conversation, above
 * everything, inside a hairline edge (drawn as two clipped layers so the edge holds at every
 * size of the morph). It leaves home in Splash's colours, the page's, and takes its own as
 * it grows (a soft charcoal; in the dark theme a lighter warm grey; tokens.css), giving
 * them back as it comes home (index.css). Its size is one rule for every app: at
 * most 50rem wide, and as high as the app's content between a floor and a cap (index.css;
 * an app that `fits` has no floor),
 * the height easing as the content changes. Splash's eyes ride on it while it is small and
 * give way to the app as it grows, and come back into its middle while it is folded into
 * its own title, the pill between two apps (theme/island.ts), and for a beat when the
 * person finishes a list (`IslandCheer`: over the title, squinting happily, with a few
 * droplets). It is placed against the screen beside the chats panel (Shell), so it covers
 * the top bar too. Off (inert) unless it is open.
 */
export function Island({
  ref, phase, unfolding, folded, label, fits = false, day = false, drawer = false, asked, chat, children,
}: Props) {
  const content = useRef<HTMLDivElement>(null)
  useQuestionRoom(asked, ref, chat)
  useIslandHeight(ref, content)
  const grown = useGrown(ref, phase)
  // Reversing a close shortens the clip transition automatically. The
  // full opening delay would leave the expanded Island blank.
  const [from, setFrom] = useState(phase)
  if (phase !== 'open' && phase !== from) setFrom(phase)
  // Splash cheering for a beat (`IslandCheer`): its eyes over the title, the droplets
  // drawn, until the eyes' own animation ends (index.css, `--motion-cheer`).
  const [cheering, setCheering] = useState(false)
  const cheer = useCallback(() => {
    if (!reducedMotion()) setCheering(true)
  }, [])
  return (
    <div
      className="island-wrap"
      data-phase={phase}
      data-reopening={phase === 'open' && from === 'closing' ? '' : undefined}
      data-unfolding={unfolding ? '' : undefined}
      data-folded={folded ? '' : undefined}
      data-grown={grown ? '' : undefined}
      data-cheer={cheering ? '' : undefined}
      data-fits={fits ? '' : undefined}
      data-day={day ? '' : undefined}
      data-drawer={drawer ? '' : undefined}
      inert={phase !== 'open'}
    >
      <section ref={ref} aria-label={`Splash island: ${label}`} className="island">
        <div className="island-face @container">
          <div ref={content} className="island-content">
            <IslandCheer value={cheer}>{children}</IslandCheer>
          </div>
        </div>
        <span
          aria-hidden="true"
          className="island-eyes"
          onAnimationEnd={(event) => {
            if (event.animationName === 'island-cheer-eyes') setCheering(false)
          }}
        >
          <span className="splash-eye" />
          <span className="splash-eye" />
          {cheering && (
            <span className="island-kicks">
              <i />
              <i />
              <i />
              <i />
            </span>
          )}
        </span>
      </section>
    </div>
  )
}

/**
 * The part of an app that scrolls inside the island once the app reaches the cap (the
 * rows of a list, the text of an email), under the parts that stay pinned above it. What it
 * holds fades out at its top edge while something is scrolled up under them, and at its
 * bottom edge while more is below (index.css). `ref` is for the scrolling box. `busy`: what it
 * holds is being replaced (`aria-busy`).
 */
export function IslandScroll({
  ref,
  className = '',
  busy = false,
  children,
}: {
  ref?: RefObject<HTMLDivElement | null>
  className?: string
  busy?: boolean
  children: ReactNode
}) {
  const own = useRef<HTMLDivElement>(null)
  const box = ref ?? own
  useLayoutEffect(() => {
    const scroller = box.current
    if (!scroller) return
    const edges = () => {
      const left = scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop
      scroller.toggleAttribute('data-above', scroller.scrollTop > 0)
      scroller.toggleAttribute('data-below', left > 1)
    }
    edges()
    scroller.addEventListener('scroll', edges, { passive: true })
    // The box changes size with the island, and what it holds with the app.
    const observer = new ResizeObserver(edges)
    observer.observe(scroller)
    if (scroller.firstElementChild) observer.observe(scroller.firstElementChild)
    return () => {
      scroller.removeEventListener('scroll', edges)
      observer.disconnect()
    }
  }, [box])
  return (
    // `relative`: the words for screen readers inside are placed out of the flow.
    <div ref={box} aria-busy={busy || undefined} className={`island-scroll relative ${className}`}>
      <div>{children}</div>
    </div>
  )
}
