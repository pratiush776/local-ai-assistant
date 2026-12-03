import type { Ending } from '../core/endings'
import { EndingLine } from './EndingLine'
import { Markdown } from './Markdown'
import { WorkingLine } from './WorkingLine'

interface Props {
  /** The answer so far, as Markdown. */
  text: string
  /** The turn is still running: the text is a polite live region and ends in a caret. */
  live?: boolean
  /** While working: the sentence beside the dot, or `null` for the dot alone. */
  working?: string | null
  ending: Ending | null
  onRetry?: () => void
}

/** The assistant's answer: plain text on the page, no bubble, no avatar, no name. */
export function Answer({ text, live = false, working, ending, onRetry }: Props) {
  const hasText = text !== ''
  return (
    <div className="flex max-w-measure flex-col items-start">
      {live ? (
        <div aria-live="polite" className="self-stretch">
          {hasText && <Markdown text={text} live={working === undefined && !ending} />}
        </div>
      ) : (
        hasText && <Markdown text={text} />
      )}
      {working !== undefined && (
        <div className={hasText ? 'mt-3' : undefined}>
          <WorkingLine sentence={working} />
        </div>
      )}
      {ending && (
        <div className={hasText ? 'mt-1' : undefined}>
          <EndingLine ending={ending} onRetry={onRetry} />
        </div>
      )}
    </div>
  )
}
