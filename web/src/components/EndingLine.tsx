import type { Ending } from '../core/endings'

interface Props {
  ending: Ending
  /** Offered only on the chat's last turn, and only where the ending allows it. */
  onRetry?: () => void
}

export function EndingLine({ ending, onRetry }: Props) {
  const retry = ending.retry && onRetry
  // With Try again it is a control of the reply (`reply-control`, index.css).
  return (
    <div className={`flex flex-wrap items-center gap-x-3.5 text-meta text-ink-muted ${retry ? 'reply-control' : ''}`}>
      <span>{ending.line}</span>
      {retry && (
        <button
          type="button"
          onClick={onRetry}
          className="min-h-11 cursor-pointer font-semibold text-ink underline underline-offset-[0.1875rem]"
        >
          Try again
        </button>
      )}
    </div>
  )
}
