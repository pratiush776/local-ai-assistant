import type { ReactNode, RefObject } from 'react'
import type { IslandPhase } from '../theme/island'

interface Props {
  ref: RefObject<HTMLElement | null>
  phase: IslandPhase
  /** Off (inert) while closed or closing. */
  open: boolean
  burst: number
  /** The app's name, for the region. */
  label: string
  children: ReactNode
}

/**
 * The island: a box at the top centre of the conversation, above everything, at most 50rem
 * wide and 62% of the window high. It is placed against the screen beside the chats panel
 * (Shell), so it covers the top bar too.
 */
export function Island({ ref, phase, open, burst, label, children }: Props) {
  return (
    <div className="island-wrap" data-phase={phase} inert={!open}>
      {burst > 0 && (
        <div key={burst} aria-hidden="true" className="island-drops">
          <i />
          <i />
          <i />
          <i />
        </div>
      )}
      <section ref={ref} aria-label={label} className="island @container">
        {children}
      </section>
    </div>
  )
}
