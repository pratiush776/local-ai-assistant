import {
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type KeyboardEvent,
  type PointerEvent,
  type Ref,
} from 'react'
import { useQuery } from '@tanstack/react-query'
import { timingsLine } from '../core/stopwatch'
import { handsFree } from '../core/handsfree'
import { useServices, useVoice, voiceQuery } from '../services'
import { Glyph, MicIcon, SendIcon, StopIcon } from './Icons'

const NOTICE_MS = 4000

/** How long a spoken message waits for the turn it stopped to end before it is given up. */
const TURN_ENDING_MS = 5000
const TURN_ENDING_POLL_MS = 50

const BUSY = 'Still working on your last message. Stop it to send another.'
const MIC_ON = 'Microphone is on. Hold to talk.'
const MIC_REFUSED = "Splash can't use the microphone. Allow it for this page in the browser's settings."
const MISSED = "Didn't catch that."

/** The message field's id: its label names it, and Splash watches it as you type. */
export const MESSAGE_FIELD_ID = 'message'

export interface ComposerHandle {
  /** Says, under the field, that a turn still runs here (an answer to a card was refused). */
  showBusy(): void
}

/** How a message was given: `speak` when it was spoken, so its answer is read aloud too. */
export interface MessageOptions {
  speak?: boolean
}

interface Props {
  /** A turn runs in this chat: the one button is Stop, and Enter does not send. */
  running: boolean
  /** The chat is being saved to memory: the field and Send are off, and the line says so. */
  saving?: boolean
  /** The field's placeholder: "Or say what to change" while a question card waits. */
  placeholder?: string
  /** Resolves false when the message was not taken; it then returns to the field. */
  onSend: (text: string, options?: MessageOptions) => Promise<boolean>
  onStop?: () => void
  ref?: Ref<ComposerHandle>
}

/**
 * The microphone through a hold: `idle`; `opening` from the press until sound comes;
 * `listening` while sound is captured; `working` from the release until the words are sent.
 */
type Hold = 'idle' | 'opening' | 'listening' | 'working'

/** What hands-free says under the box; it waits while Splash is busy with what was said. */
const FREE_LINE: Record<'listening' | 'hearing' | 'waiting', string> = {
  listening: 'Hands-free is on: just talk. Click the microphone to turn it off.',
  hearing: 'Hearing you…',
  waiting: 'Hands-free is on. Splash is answering.',
}

/**
 * A paper pill: the message field and one filled circle, Send or Stop. Where the backend
 * can listen, a microphone sits beside it: hold it to talk, let go to send the words as a
 * spoken message, whose answer is read aloud too. While a spoken answer plays and no turn
 * runs, the circle is Stop, for the speech. Under the field, the stopwatch of the last
 * spoken turn.
 */
export function Composer({
  running,
  saving = false,
  placeholder = 'Message Splash',
  onSend,
  onStop,
  ref,
}: Props) {
  const { api, voice } = useServices()
  const { data: ability } = useQuery(voiceQuery(api))
  const { speaking, last } = useVoice()
  const [text, setText] = useState('')
  const [notice, setNotice] = useState<string | null>(null)
  const [hold, setHold] = useState<Hold>('idle')
  const free = useSyncExternalStore(handsFree.subscribe, handsFree.current)
  const [sending, setSending] = useState(false)
  const field = useRef<HTMLTextAreaElement>(null)
  const held = useRef(false)
  // The turn as it is now, for a spoken message waiting for the turn it stopped to end.
  const runningNow = useRef(running)
  const empty = text.trim() === ''
  const stopping = running || speaking
  // What hands-free shows: it waits while Splash is busy with what was said.
  const freeShown = free === 'off' ? null : running || speaking || sending ? 'waiting' : free

  useImperativeHandle(ref, () => ({ showBusy: () => setNotice(BUSY) }), [])

  useLayoutEffect(() => {
    runningNow.current = running
  }, [running])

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
    if (!notice) return
    const timer = setTimeout(() => setNotice(null), NOTICE_MS)
    return () => clearTimeout(timer)
  }, [notice])

  /** The hold is broken off: nothing it captured is kept. */
  const discard = useCallback(() => {
    if (!held.current) return
    held.current = false
    voice.discard()
    setHold('idle')
  }, [voice])

  // A hold is broken off when the window loses focus, or the composer goes; a warm
  // microphone closes when the page is hidden, or the composer goes.
  useEffect(() => {
    const hidden = () => {
      if (document.hidden) voice.cool()
    }
    window.addEventListener('blur', discard)
    document.addEventListener('visibilitychange', hidden)
    return () => {
      window.removeEventListener('blur', discard)
      document.removeEventListener('visibilitychange', hidden)
      discard()
      voice.cool()
    }
  }, [discard, voice])

  // Hands-free listens only while Splash is neither thinking nor talking. It belongs to the
  // page, not to this box: it stays on when a new chat opens its conversation screen.
  useEffect(() => {
    if (free === 'off') return
    if (running || speaking || sending) handsFree.pause()
    else handsFree.resume()
  }, [free, running, speaking, sending])

  /** What the person said hands-free, ended by their own pause: sent as a spoken message. */
  useLayoutEffect(() => {
    const heard = async (wav: Blob) => {
      handsFree.pause()
      setSending(true)
      try {
        const words = await voice.transcribe(wav)
        if (!words || runningNow.current) return
        // No press started this message: the voice is woken as for a typed one read aloud.
        voice.speakTyped(ability?.sample_rate ?? null)
        await submit(words, { speak: true })
      } finally {
        setSending(false)
      }
    }
    return handsFree.attach(heard)
  })

  /** A click on the microphone: it stays open, and each pause sends what was said. */
  async function startHandsFree() {
    voice.cool()
    voice.speakTyped(ability?.sample_rate ?? null) // the click wakes the sound for the answers
    if ((await handsFree.start()) !== 'on') setNotice(MIC_REFUSED)
  }

  /** Sends `message`; when it is not taken it returns to the field, as typed. */
  async function submit(message: string, options?: MessageOptions) {
    let taken: boolean
    try {
      taken = await onSend(message, options)
    } catch {
      // The backend can not be reached (the page says so): the message is not lost.
      setText(message)
      return
    }
    if (!taken) {
      setText(message)
      setNotice(BUSY)
    }
  }

  async function send() {
    if (empty || saving) return
    if (running) {
      setNotice(BUSY)
      return
    }
    const message = text
    setText('')
    await submit(message)
  }

  function stop() {
    voice.stopSpeaking()
    onStop?.()
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
    event.preventDefault()
    void send()
  }

  /** The microphone is pressed: the speech stops, then the turn, then capturing starts. */
  function press() {
    if (free !== 'off') {
      handsFree.stop()
      return
    }
    if (held.current || hold !== 'idle' || saving) return
    held.current = true
    setNotice(null)
    voice.stopSpeaking()
    if (running) onStop?.()
    setHold('opening')
    void voice
      .press(() => setHold('listening'), ability?.sample_rate ?? null)
      .then((started) => {
        if (started === 'granted') setNotice(MIC_ON)
        if (started === 'denied' || started === 'failed') setNotice(MIC_REFUSED)
      })
  }

  /** The microphone is let go: the words are sent as a spoken message. */
  async function release() {
    if (!held.current) return
    held.current = false
    setHold('working')
    try {
      const clip = await voice.release()
      // A click, not a hold: the microphone stays open (hands-free).
      if (clip.kind === 'short') await startHandsFree()
      if (clip.kind !== 'clip') return
      const words = await voice.transcribe(clip.wav)
      if (!words) {
        setNotice(MISSED)
        return
      }
      if (!(await turnEnded())) {
        setText(words)
        setNotice(BUSY)
        return
      }
      await submit(words, { speak: true })
    } finally {
      setHold('idle')
    }
  }

  /** True once no turn runs in the chat (the one a press stopped has ended), within a while. */
  async function turnEnded(): Promise<boolean> {
    const until = performance.now() + TURN_ENDING_MS
    while (runningNow.current) {
      if (performance.now() > until) return false
      await new Promise((resolve) => setTimeout(resolve, TURN_ENDING_POLL_MS))
    }
    return true
  }

  /** A press may come: the microphone is opened ahead of it (`Voice.warm`). */
  function warm() {
    if (!saving && free === 'off') voice.warm(ability?.sample_rate ?? null)
  }

  /** No press is coming: the warm microphone closes, unless it is held. */
  function cool() {
    if (!held.current) voice.cool()
  }

  /** A mouse or a pen can hover; a finger can not, and stays on the cold path. */
  const hovers = (event: PointerEvent<HTMLButtonElement>) =>
    event.pointerType === 'mouse' || event.pointerType === 'pen'

  const isKey = (key: string) => key === ' ' || key === 'Enter'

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
        {/* Held to talk. A pointer over it, or the keyboard's focus on it, opens the
            microphone ahead of the press, so the first words are not lost to its opening. */}
        {ability?.listen && (
          <button
            type="button"
            aria-label={
              free !== 'off'
                ? 'Hands-free is on. Click to turn it off'
                : hold === 'listening'
                  ? 'Listening'
                  : 'Hold to talk, or click for hands-free'
            }
            aria-pressed={free !== 'off'}
            disabled={saving || hold === 'working'}
            onPointerEnter={(event) => {
              if (hovers(event)) warm()
            }}
            onPointerMove={(event) => {
              if (hovers(event)) warm()
            }}
            onPointerLeave={cool}
            onFocus={(event) => {
              if (event.currentTarget.matches(':focus-visible')) warm()
            }}
            onBlur={cool}
            onPointerDown={(event) => {
              if (event.button !== 0) return
              event.currentTarget.setPointerCapture(event.pointerId)
              press()
            }}
            onPointerUp={() => void release()}
            onPointerCancel={discard}
            onKeyDown={(event) => {
              if (!isKey(event.key)) return
              event.preventDefault()
              if (!event.repeat) press()
            }}
            onKeyUp={(event) => {
              if (!isKey(event.key)) return
              event.preventDefault()
              void release()
            }}
            onContextMenu={(event) => event.preventDefault()}
            className={`grid size-11.5 shrink-0 cursor-pointer touch-none place-items-center rounded-full text-ink select-none disabled:cursor-default disabled:text-ink-muted ${
              freeShown === 'hearing' ? 'bg-ink text-paper' : hold === 'listening' || freeShown ? 'bg-tint' : ''
            }`}
          >
            <MicIcon />
          </button>
        )}
        {/* One button, Send or Stop: its two glyphs cross-fade as a turn starts and ends. */}
        <button
          type={stopping ? 'button' : 'submit'}
          aria-label={stopping ? 'Stop' : 'Send'}
          onClick={stopping ? stop : undefined}
          disabled={!stopping && (empty || saving)}
          className="grid size-11.5 shrink-0 cursor-pointer place-items-center rounded-full bg-ink text-paper disabled:cursor-default disabled:bg-tint disabled:text-ink-muted"
        >
          <Glyph shown={!stopping}>
            <SendIcon />
          </Glyph>
          <Glyph shown={stopping}>
            <StopIcon />
          </Glyph>
        </button>
      </form>
      <div aria-live="polite" className="px-5.5 text-[0.875rem] text-ink-muted">
        {saving ? (
          <p className="pt-2">Saving this chat to memory…</p>
        ) : notice ? (
          <p className="pt-2">{notice}</p>
        ) : (
          freeShown && <p className="pt-2">{FREE_LINE[freeShown]}</p>
        )}
      </div>
      {last && <p className="px-5.5 pt-1 text-[0.875rem] text-ink-muted">{timingsLine(last)}</p>}
    </div>
  )
}
