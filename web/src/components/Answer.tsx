import type { Ending } from '../core/endings'
import { CopyAnswer } from './CopyAnswer'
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
  /** The answer is finished: a copy button sits under it, if it has text. */
  finished: boolean
}

/** The assistant's answer: plain text on the page, no bubble, no avatar, no name. */
export function Answer({ text, live = false, working, ending, onRetry, finished }: Props) {
  const hasText = text !== ''
  return (
    <div className="flex max-w-measure flex-col">
      {live ? (
        <div aria-live="polite">
          {hasText && <Markdown text={text} live={working === undefined && !ending && !finished} />}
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
      {finished && hasText && <CopyAnswer text={text} />}
    </div>
  )
}
