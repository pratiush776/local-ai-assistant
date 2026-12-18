import { useLayoutEffect, useRef } from 'react'
import { reviewPrompt, suggestedWords } from '../core/spokenInput'
import type { VoiceFinal } from '../core/capture'

const action = 'min-h-11 cursor-pointer rounded-full px-3 text-meta font-medium text-ink hover:bg-tint disabled:cursor-default disabled:text-ink-muted'

export function TranscriptReview({ result, pending, draft, disabled, onChange, onCancel, onSend }: {
  result: VoiceFinal
  pending: boolean
  draft: boolean
  disabled: boolean
  onChange(text: string): void
  onCancel(): void
  onSend(): void
}) {
  const input = useRef<HTMLTextAreaElement>(null)
  useLayoutEffect(() => {
    const el = input.current
    if (el) {
      el.style.height = 'auto'
      el.style.height = el.scrollHeight + 'px'
    }
  }, [result.text])
  return (
    <div className="flex min-w-0 flex-col gap-1 pb-1 pr-2 pt-2">
      <label className="text-meta font-medium text-ink-muted" htmlFor="voice-review">{reviewPrompt(result, pending)}</label>
      <textarea
        id="voice-review" ref={input} value={result.text} rows={1} autoComplete="off"
        autoCorrect="off" spellCheck={false} disabled={disabled}
        onChange={e => onChange(e.target.value)}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing) return
          if (e.key === 'Escape') { e.preventDefault(); onCancel() }
          if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); onSend() }
        }}
        className="max-h-[6lh] w-full resize-none rounded-lg bg-transparent py-1.5 text-body leading-[1.45] text-ink focus-visible:outline-1 focus-visible:outline-offset-2 focus-visible:outline-ink-muted" />
      {result.suggestion && result.suggestion !== result.text && (
        <button type="button" disabled={disabled}
          className={action + ' self-start bg-tint text-left wrap-anywhere hover:underline'}
          onClick={() => { onChange(result.suggestion!); input.current?.focus() }}>
          Use “{suggestedWords(result.text, result.suggestion)}”
        </button>
      )}
      <div className="flex flex-wrap items-center justify-end gap-1">
        <button type="button" className={action} onClick={onCancel}>Discard</button>
        <button type="button" disabled={disabled || !result.text.trim()} onClick={onSend}
          className="min-h-11 cursor-pointer rounded-full bg-ink px-4 text-meta font-medium text-paper disabled:cursor-default disabled:opacity-45">
          {draft || pending ? 'Add to draft' : 'Send message'}
        </button>
      </div>
    </div>
  )
}

/** This is never the editable draft. Partials cannot reach the chat or its tools. */
export function ListeningStrip({ partial, active, status, interrupt, finish, cancel }: {
  partial: string
  active: boolean
  status: string
  interrupt?: () => void
  finish?: () => void
  cancel?: () => void
}) {
  const line = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    if (line.current) line.current.scrollTop = line.current.scrollHeight
  }, [partial])
  return (
    <div data-testid="voice-session" className="mr-2 flex min-w-0 flex-col border-b border-rule">
      <div className="flex min-h-11 flex-wrap items-center gap-x-1">
        <span aria-hidden="true" className="mr-1.5 flex h-5 items-center gap-0.5">
          {[7, 14, 19, 10, 6].map((height, i) =>
            <span key={i} style={{ height: (active ? height : height * .55) / 16 + 'rem', animationDelay: i * -146 + 'ms' }}
              className={'w-0.5 rounded-full bg-ink transition-[height] motion-reduce:transition-none' + (active ? ' motion-safe:animate-pulse' : '')} />)}
        </span>
        <span role="status" className="mr-auto text-meta font-medium text-ink">{status}</span>
        {interrupt && <button type="button" className={action} onClick={interrupt}>Interrupt</button>}
        {cancel && <button type="button" className={action} onClick={cancel}>Cancel</button>}
        {finish && <button type="button" className={action} onClick={finish}>Finish</button>}
      </div>
      {partial && <div ref={line} className="mb-2 max-h-[3lh] overflow-y-auto pr-2 text-message text-ink wrap-anywhere">{partial}</div>}
    </div>
  )
}
