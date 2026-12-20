import { useLayoutEffect, useRef } from 'react'
import { reviewPrompt, suggestedWords } from '../core/spokenInput'
import type { VoiceFinal } from '../core/capture'
import { SplashFace } from './Splash'
import { CloseIcon, StopIcon } from './Icons'

const action = 'min-h-11 cursor-pointer rounded-full px-3 text-meta font-medium text-ink hover:bg-tint disabled:cursor-default disabled:text-ink-muted'

export function TranscriptReview({ result, pending, draft, resumes, disabled, onChange, onCancel, onSend }: {
  result: VoiceFinal
  pending: boolean
  draft: boolean
  resumes?: boolean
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
        {resumes && <span className="me-auto text-chip text-ink-muted">Mic paused. Send to resume hands-free.</span>}
        <button type="button" className={action} onClick={onCancel}>Discard</button>
        <button type="button" disabled={disabled || !result.text.trim()} onClick={onSend}
          className="min-h-11 cursor-pointer rounded-full bg-ink px-4 text-meta font-medium text-paper disabled:cursor-default disabled:opacity-45">
          {draft || pending ? 'Add to draft' : 'Send message'}
        </button>
      </div>
    </div>
  )
}

function useLatestLine(partial: string) {
  const line = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    if (line.current) line.current.scrollTop = line.current.scrollHeight
  }, [partial])
  return line
}

type VoiceMode = 'listening' | 'hearing' | 'finishing' | 'queued' | 'thinking' | 'speaking'
const label: Record<VoiceMode, string> = {
  listening: 'Listening',
  hearing: 'Listening',
  finishing: 'Finishing…',
  queued: 'Next message',
  thinking: 'Thinking',
  speaking: 'Speaking',
}

/** The same face as Today. Partial words never share the editable message field. */
export function HandsFreeDock({ state, partial, fieldId, cancel, finish, interrupt, stop, close }: {
  state: VoiceMode
  partial: string
  fieldId: string
  cancel: () => void
  finish: () => void
  interrupt: () => void
  stop?: () => void
  close: () => void
}) {
  const line = useLatestLine(partial)
  const face = useRef<HTMLElement>(null)
  const keyboard = useRef<HTMLButtonElement>(null)
  const hearing = state === 'hearing' || state === 'finishing' || state === 'queued'
  const speaking = state === 'speaking'
  const action = state === 'hearing' ? finish : speaking ? interrupt : undefined
  const title = state === 'hearing' ? 'Finish' : speaking ? 'Interrupt' : undefined
  // When the text composer goes away, keep keyboard access to the live mic.
  useLayoutEffect(() => {
    if (window.matchMedia('(pointer: fine)').matches || document.activeElement?.matches(':focus-visible')) {
      keyboard.current?.focus({ preventScroll: true })
    }
  }, [])
  return (
    <div data-testid="voice-session" data-voice-state={state} className="voice-dock"
      onKeyDown={e => {
        if (e.key === 'Escape') {
          e.preventDefault()
          if (hearing) cancel()
          else close()
        }
      }}>
      {partial && <div ref={line} role="region" aria-label="Live transcript" className="mb-3 max-h-[3lh] max-w-measure overflow-y-auto px-2 text-center text-message text-ink wrap-anywhere">{partial}</div>}
      <div className="flex items-center justify-center gap-3 sm:gap-5">
        <button ref={keyboard} type="button" onClick={close} className="voice-action"
          aria-label="Hands-free is on. Click to turn it off" title="Return to typing">
          <svg aria-hidden="true" className="size-5" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round">
            <rect x="1.5" y="4" width="17" height="12" rx="2.5" />
            <path d="M5 7.5h.1m3.25 0h.1m3.2 0h.1m3.25 0h.1M5 10.25h.1m3.25 0h.1m3.2 0h.1m3.25 0h.1M7 13h6" />
          </svg>
        </button>
        <button type="button" className="voice-face" title={title} aria-label={title ?? label[state]} aria-hidden={!action || undefined}
          disabled={!action} onClick={action}>
          <SplashFace ref={face} fieldId={fieldId} away={false} />
        </button>
        {hearing
          ? <button type="button" onClick={cancel} aria-label="Cancel" title="Cancel this message" className="voice-action"><CloseIcon /></button>
          : speaking || stop
            ? <button type="button" onClick={speaking ? interrupt : stop} aria-label={speaking ? 'Stop speaking' : 'Stop'}
                title={speaking ? 'Interrupt' : 'Stop'} className="voice-action voice-stop"><StopIcon /></button>
            : <span aria-hidden="true" className="size-11" />}
      </div>
      <div className="mt-1 flex min-h-6 items-center justify-center gap-2 text-meta font-medium">
        <span role="status">{label[state]}</span>
        {title && <span aria-hidden="true" className="text-ink-muted">· Tap to {title.toLowerCase()}</span>}
      </div>
    </div>
  )
}

/** Hold-to-talk uses a short-lived strip above the text draft. */
export function ListeningStrip({ partial, active, status, cancel }: {
  partial: string
  active: boolean
  status: string
  cancel?: () => void
}) {
  const line = useLatestLine(partial)
  return (
    <div data-testid="voice-session" className="mr-2 flex min-w-0 flex-col border-b border-rule">
      <div className="flex min-h-11 flex-wrap items-center gap-x-1">
        <span aria-hidden="true" className="mr-1.5 flex h-5 items-center gap-0.5">
          {[7, 14, 19, 10, 6].map((height, i) =>
            <span key={i} style={{ height: (active ? height : height * .55) / 16 + 'rem', animationDelay: i * -146 + 'ms' }}
              className={'w-0.5 rounded-full bg-ink transition-[height] motion-reduce:transition-none' + (active ? ' motion-safe:animate-pulse' : '')} />)}
        </span>
        <span role="status" className="mr-auto text-meta font-medium text-ink">{status}</span>
        {cancel && <button type="button" className={action} onClick={cancel}>Cancel</button>}
      </div>
      {partial && <div ref={line} className="mb-2 max-h-[3lh] overflow-y-auto pr-2 text-message text-ink wrap-anywhere">{partial}</div>}
    </div>
  )
}
