import {
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type Ref,
} from 'react'
import { Glyph, SendIcon, StopIcon } from './Icons'

const BUSY_NOTICE_MS = 4000

/** The message field's id: its label names it, and Splash watches it as you type. */
export const MESSAGE_FIELD_ID = 'message'

export interface ComposerHandle {
  /** Says, under the field, that a turn still runs here (an answer to a card was refused). */
  showBusy(): void
}

interface Props {
  /** A turn runs in this chat: the one button is Stop, and Enter does not send. */
  running: boolean
  /** The chat is being saved to memory: the field and Send are off, and the line says so. */
  saving?: boolean
  /** The field's placeholder: "Or say what to change" while a question card waits. */
  placeholder?: string
  /** Resolves false when the message was not taken; it then returns to the field. */
  onSend: (text: string) => Promise<boolean>
  onStop?: () => void
  ref?: Ref<ComposerHandle>
}

/** A paper pill: the message field and one filled circle, Send or Stop. */
export function Composer({
  running,
  saving = false,
  placeholder = 'Message Splash',
  onSend,
  onStop,
  ref,
}: Props) {
  const [text, setText] = useState('')
  const [busyNotice, setBusyNotice] = useState(false)
  const field = useRef<HTMLTextAreaElement>(null)
  const empty = text.trim() === ''

  useImperativeHandle(ref, () => ({ showBusy: () => setBusyNotice(true) }), [])

  // Where the pointer is fine (a mouse or trackpad, so a keyboard too) the screen opens
  // with the cursor in the field, at any width; a touch screen would open its keyboard.
  useEffect(() => {
    if (window.matchMedia('(pointer: fine)').matches) field.current?.focus()
  }, [])

  // One line to start, growing to six (the CSS max height), then it scrolls.
  useLayoutEffect(() => {
    const el = field.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${el.scrollHeight}px`
  }, [text])

  useEffect(() => {
    if (!busyNotice) return
    const timer = setTimeout(() => setBusyNotice(false), BUSY_NOTICE_MS)
    return () => clearTimeout(timer)
  }, [busyNotice])

  async function send() {
    if (empty || saving) return
    if (running) {
      setBusyNotice(true)
      return
    }
    const message = text
    setText('')
    let taken: boolean
    try {
      taken = await onSend(message)
    } catch {
      // The backend can not be reached (the page says so): the message is not lost.
      setText(message)
      return
    }
    if (!taken) {
      setText(message)
      setBusyNotice(true)
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
    event.preventDefault()
    void send()
  }

  return (
    <div className="flex flex-col">
      <form
        onSubmit={(event) => {
          event.preventDefault()
          void send()
        }}
        className="flex min-h-15 items-end gap-1 rounded-[1.875rem] border border-rule bg-paper p-1.5 pl-5 has-[textarea:focus]:border-ink-muted wide:gap-1.5 wide:pl-5.5"
      >
        <label htmlFor={MESSAGE_FIELD_ID} className="sr-only">
          Message Splash
        </label>
        <textarea
          id={MESSAGE_FIELD_ID}
          ref={field}
          rows={1}
          value={text}
          disabled={saving}
          placeholder={placeholder}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={onKeyDown}
          className="max-h-[calc(6lh+1.375rem)] min-w-0 flex-1 resize-none bg-transparent py-[0.6875rem] text-body leading-[1.45] text-ink outline-none placeholder:text-ink-muted disabled:cursor-default"
        />
        {/* One button, Send or Stop: its two glyphs cross-fade as a turn starts and ends. */}
        <button
          type={running ? 'button' : 'submit'}
          aria-label={running ? 'Stop' : 'Send'}
          onClick={running ? onStop : undefined}
          disabled={!running && (empty || saving)}
          className="grid size-11.5 shrink-0 cursor-pointer place-items-center rounded-full bg-ink text-paper disabled:cursor-default disabled:bg-tint disabled:text-ink-muted"
        >
          <Glyph shown={!running}>
            <SendIcon />
          </Glyph>
          <Glyph shown={running}>
            <StopIcon />
          </Glyph>
        </button>
      </form>
      <div aria-live="polite" className="px-5.5 text-[0.875rem] text-ink-muted">
        {saving ? (
          <p className="pt-2">Saving this chat to memory…</p>
        ) : (
          busyNotice && (
            <p className="pt-2">Still working on your last message. Stop it to send another.</p>
          )
        )}
      </div>
    </div>
  )
}
