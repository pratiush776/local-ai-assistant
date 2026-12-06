import type { ReactNode, RefObject } from 'react'
import type { IslandPhase } from '../theme/island'

interface Props {
  ref: RefObject<HTMLElement | null>
  phase: IslandPhase
  /** The app's name, for the region. */
  label: string
  children: ReactNode
}

/**
 * The island: Splash grown into a box at the top centre of the conversation, above
 * everything, at most 50rem wide and 62% of the window high, of Splash's own material
 * (paper inside a hairline edge, drawn as two clipped layers so the edge holds at every
 * size of the morph). Splash's eyes ride on it while it is small and give way to the app
 * as it grows (theme/island.ts). It is placed against the screen beside the chats panel
 * (Shell), so it covers the top bar too. Off (inert) unless it is open.
 */
export function Island({ ref, phase, label, children }: Props) {
  return (
    <div className="island-wrap" data-phase={phase} inert={phase !== 'open'}>
      <section ref={ref} aria-label={label} className="island">
        <div className="island-face @container">
          <div className="island-content">{children}</div>
        </div>
        <span aria-hidden="true" className="island-eyes">
          <span className="splash-eye" />
          <span className="splash-eye" />
        </span>
      </section>
    </div>
  )
}
