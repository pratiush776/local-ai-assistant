import type { Ending } from '../core/endings'

interface Props {
  ending: Ending
  /** Offered only on the chat's last turn, and only where the ending allows it. */
  onRetry?: () => void
}

export function EndingLine({ ending, onRetry }: Props) {
  return (
    <div className="flex flex-wrap items-center gap-x-3.5 text-meta text-ink-muted">
      <span className="py-1">{ending.line}</span>
      {ending.retry && onRetry && (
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
