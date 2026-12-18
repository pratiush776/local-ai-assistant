import {
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ClipboardEvent,
  type DragEvent,
  type KeyboardEvent,
  type PointerEvent,
  type Ref,
} from 'react'
import { useQuery } from '@tanstack/react-query'
import { PICTURE_TYPES, pictureIntent, preparePicture } from '../core/pictures'
import { timingsLine } from '../core/stopwatch'
import { freeLine, handsFree, type FreeLine } from '../core/handsfree'
import { turnEnded } from '../core/held'
import { Tray } from '../core/tray'
import type { Attachment, PictureIntent } from '../core/types'
import { featuresQuery, useServices, useVoice, voiceQuery } from '../services'
import { AppIcon, SourceIcon, Glyph, LockIcon, MicIcon, PlusIcon, SendIcon, StopIcon } from './Icons'
import { PictureTray } from './PictureTray'

const NOTICE_MS = 4000
const EDIT_LIMIT = 4000
const LONG_EDIT = 'Use 4,000 characters or fewer for the instructions.'

const BUSY = 'Still working on your last message. Stop it to send another.'
const MIC_ON = 'Microphone is on. Hold to talk.'
const MIC_REFUSED = "Splash can't use the microphone. Allow it for this page in the browser's settings."
const MIC_FAILED = "Couldn't start the microphone. Check your device and try again."
const MISSED = "Didn't catch that."

/**
 * The stopwatch line of a spoken turn is a developer's measure: drawn only on the
 * development server, never in the app the backend serves.
 */
const TIMINGS_SHOWN = import.meta.env.DEV

/** The message field's id: its label names it, and Splash watches it as you type. */
export const MESSAGE_FIELD_ID = 'message'

export interface ComposerHandle {
  choosePicture(attachment: Attachment, action: 'edit' | 'animate'): void
  /** Says, under the field, that a turn still runs here (an answer to a card was refused). */
  showBusy(): void
}

/**
 * What a message carries besides its text, and how it was given: the pictures uploaded for
 * it; `speak` when it was spoken, so its answer is read aloud too.
 */
export interface MessageOptions extends PictureIntent {
  attachments?: Attachment[]
  speak?: boolean
}

interface Props {
  /** Only on Today, before entering any message, voice note or file. */
  onPrivate?: () => void
  privateShortcuts?: boolean
  /** A turn runs in this chat: the one button is Stop, and Enter does not send (but see `answered`). */
  running: boolean
  /**
   * The running turn stands on a step's line, drawn as its answer, while the model decides
   * whether there is more: Enter sends the message once that turn ends.
   */
  answered?: boolean
  /** The chat is being saved to memory: the field and Send are off, and the line says so. */
  saving?: boolean
  /** The field's placeholder: "Or say what to change" while a question card waits. */
  placeholder?: string
  /**
   * The chat the pictures attached here are uploaded to (on the new-chat screen, made with
   * the first), as the message box opens.
   */
  chat: () => Promise<string>
  /** Resolves false when the message was not taken; it then returns to the field, its pictures to the tray. */
  onSend: (text: string, options?: MessageOptions) => Promise<boolean>
  onStop?: () => void
  ref?: Ref<ComposerHandle>
}

/**
 * The microphone through a hold: `idle`; `opening` from the press until sound comes;
 * `listening` while sound is captured; `working` from the release until the words are sent.
 */
type Hold = 'idle' | 'opening' | 'listening' | 'working'

/** What hands-free says under the box (`freeLine`). */
const FREE_LINE: Record<FreeLine, string> = {
  instruction: 'Hands-free is on: just talk. Click the microphone to turn it off.',
  hearing: 'Hearing you…',
  waiting: 'Hands-free is on. Splash is answering.',
}

/**
 * A paper pill: the message field and one filled circle, Send or Stop. Where the backend
 * can listen, a microphone sits beside it: hold it to talk, let go to send the words as a
 * spoken message, whose answer is read aloud too. While a spoken answer plays and no turn
 * runs, the circle is Stop, for the speech. Under the field, on the development server, the
 * stopwatch of the last spoken turn of the chat on screen (`Voice`).
 *
 * Pictures are picked, pasted or dropped. A spoken message uses them only when the user
 * explicitly chose to edit or animate a picture.
 */
export function Composer({
  running,
  answered = false,
  saving = false,
  placeholder = 'Message Splash',
  chat,
  onSend,
  onStop,
  onPrivate,
  privateShortcuts,
  ref,
}: Props) {
  const { api, voice, pictures: local, privateSession } = useServices()
  const { data: ability } = useQuery(voiceQuery(api))
  const { data: features } = useQuery(featuresQuery(api))
  const { speaking, last } = useVoice()
  const [text, setText] = useState('')
  const [notice, setNotice] = useState<string | null>(null)
  const [hold, setHold] = useState<Hold>('idle')
  const free = useSyncExternalStore(handsFree.subscribe, handsFree.current)
  const fresh = useSyncExternalStore(handsFree.subscribe, handsFree.fresh)
  const [sending, setSending] = useState(false)
  const field = useRef<HTMLTextAreaElement>(null)
  const picker = useRef<HTMLInputElement>(null)
  const held = useRef(false)
  // A release can still be waiting for the device after the page is put away.
  const tapAllowed = useRef(false)
  // The turn as it is now, for a spoken message waiting for the turn it stopped to end.
  const runningNow = useRef(running)
  // The pictures go to the chat the message box opened on: a chat's box is made again for
  // another chat.
  const [tray] = useState(
    () =>
      new Tray({
        chat,
        prepare: preparePicture,
        upload: api.upload,
        preview: privateSession?.preview ?? ((file) => URL.createObjectURL(file)),
        revoke: privateSession?.revoke ?? ((url) => URL.revokeObjectURL(url)),
        notice: setNotice,
        local,
      }),
  )
  const pictures = useSyncExternalStore(tray.subscribe, tray.current)
  // A file dragged over the message box: how many of its parts the drag is inside.
  const [dragDepth, setDragDepth] = useState(0)
  const animating = pictures[0]?.animate
  const editing = pictures[0]?.edit || animating
  const tooLong = editing && text.trim().length > EDIT_LIMIT
  const empty = text.trim() === '' && (pictures.length === 0 || editing === true)
  // A picture still uploading, or one that did not: the message waits for it.
  const waiting = tray.waiting
  const stopping = running || speaking
  // What hands-free shows: its instruction once as it turns on, then only while it hears
  // the person or Splash is busy with what was said.
  const freeShown = freeLine(free, fresh, running || speaking || sending)

  useImperativeHandle(ref, () => ({
    showBusy: () => setNotice(BUSY),
    choosePicture(attachment, action) {
      if (saving) return
      void chat().then(async threadId => {
        const url = api.attachmentUrl(threadId, attachment.id)
        const source = privateSession ? await privateSession.media(url) : url
        tray.reuse(attachment, source, action)
        field.current?.focus()
      }).catch(() => setNotice('Couldn’t load this picture. Try again.'))
    },
  }), [api, chat, saving, tray, privateSession])

  useLayoutEffect(() => {
    runningNow.current = running
  }, [running])

  // The message box goes: the pictures still in its tray are let go.
  useEffect(() => () => tray.clear(), [tray])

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

  /** Cancel a hold or a tap still waiting for the browser's permission check. */
  const discard = useCallback(() => {
    if (!tapAllowed.current) return
    tapAllowed.current = false
    voice.discard()
    if (!held.current) return // release() will clear its working state
    held.current = false
    setHold('idle')
  }, [voice])

  // Hands-free follows in-app navigation, but leaves no microphone listening
  // behind another tab or a locked screen. Returning requires another tap.
  useEffect(() => {
    const leave = () => {
      discard()
      voice.cool()
      handsFree.stop()
    }
    const hidden = () => {
      if (document.hidden) leave()
    }
    window.addEventListener('pagehide', leave)
    window.addEventListener('blur', discard)
    document.addEventListener('visibilitychange', hidden)
    return () => {
      window.removeEventListener('pagehide', leave)
      window.removeEventListener('blur', discard)
      document.removeEventListener('visibilitychange', hidden)
      discard()
      voice.cool()
    }
  }, [discard, voice])

  // Voice switched off or put away: hands-free ends, a hold is dropped and the microphone
  // closes; what is being said stops.
  const listen = ability?.listen
  const speak = ability?.speak
  useEffect(() => {
    if (listen !== false) return
    // Also when it is still starting: it does not turn on afterwards.
    handsFree.stop()
    discard()
    voice.cool()
  }, [listen, discard, voice])
  useEffect(() => {
    if (speak === false) voice.stopSpeaking()
  }, [speak, voice])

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
    return handsFree.attach(heard, () => setNotice('Hands-free stopped. Check your microphone and tap again.'))
  })

  /** A click on the microphone: it stays open, and each pause sends what was said. */
  async function startHandsFree() {
    voice.cool()
    voice.speakTyped(ability?.sample_rate ?? null) // the click wakes the sound for the answers
    const started = await handsFree.start()
    if (started === 'denied') setNotice(MIC_REFUSED)
    if (started === 'failed') setNotice(MIC_FAILED)
  }

  /**
   * Sends `message`; when it is not taken it returns to the field, as typed, and its
   * pictures to the tray (`putBack`).
   */
  async function submit(message: string, options?: MessageOptions, putBack?: () => void) {
    if (options?.speak && (tray.current()[0]?.edit || tray.current()[0]?.animate)) {
      if (tray.waiting || message.trim().length > EDIT_LIMIT) {
        setText(message)
        return
      }
      const taken = tray.take()
      options = { ...options, attachments: taken.attachments, ...pictureIntent(taken) }
      putBack = taken.putBack
    }
    let taken: boolean
    try {
      taken = await onSend(message, options)
    } catch {
      // The backend can not be reached (the page says so): the message is not lost.
      setText(message)
      putBack?.()
      return
    }
    if (!taken) {
      setText(message)
      putBack?.()
      setNotice(BUSY)
    }
  }

  /**
   * Sends what is typed, with the pictures in the tray once they are all uploaded. While the
   * turn's answer already stands (`answered`), it goes once that turn ends; when the turn
   * goes on past `TURN_ENDING_MS`, it returns to the field.
   */
  async function send() {
    if (empty || saving || tooLong) return
    if (running && !answered) {
      setNotice(BUSY)
      return
    }
    if (waiting) return
    const message = text
    setText('')
    const { attachments, putBack, ...intent } = tray.take()
    if (running && !(await turnEnded(() => runningNow.current))) {
      setText(message)
      putBack()
      setNotice(BUSY)
      return
    }
    await submit(message, attachments.length > 0 ? { attachments, ...intent } : undefined, putBack)
  }

  /** Attaches the pictures among `files`; the field keeps the focus where it had it. */
  function attach(files: File[]) {
    if (saving || files.length === 0) return
    setNotice(null)
    tray.add(files)
  }

  /** A picture pasted into the field is attached; text pastes as it always does. */
  function onPaste(event: ClipboardEvent<HTMLTextAreaElement>) {
    const files = [...event.clipboardData.files]
    if (files.length === 0) return
    if (!event.clipboardData.types.includes('text/plain')) event.preventDefault()
    attach(files)
  }

  /** Only a drag that holds files is taken by the message box. */
  const holdsFiles = (event: DragEvent) => event.dataTransfer.types.includes('Files')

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
    tapAllowed.current = true
    setNotice(null)
    voice.stopSpeaking()
    if (running) onStop?.()
    setHold('opening')
    void voice
      .press(() => setHold('listening'), ability?.sample_rate ?? null, (reason) => {
        held.current = false
        tapAllowed.current = false
        setHold('idle')
        setNotice(reason === 'muted' ? 'Microphone interrupted. Hold to try again.' : 'Microphone disconnected. Try again.')
      })
      .then((started) => {
        if (started === 'granted') setNotice(MIC_ON)
        if (started === 'denied') setNotice(MIC_REFUSED)
        if (started === 'failed') setNotice(MIC_FAILED)
      })
  }

  /** The microphone is let go: the words are sent as a spoken message. */
  async function release() {
    if (!held.current) return
    held.current = false
    setHold('working')
    try {
      const clip = await voice.release()
      if (!tapAllowed.current) return
      tapAllowed.current = false
      // A click, not a hold: the microphone stays open (hands-free).
      if (clip.kind === 'short' && !document.hidden) await startHandsFree()
      if (clip.kind === 'missed') setNotice(MISSED)
      if (clip.kind !== 'clip') return
      const words = await voice.transcribe(clip.wav)
      // Voice is off: the microphone goes as the page reads that again.
      if (words === null) return
      if (!words) {
        setNotice(MISSED)
        return
      }
      if (!(await turnEnded(() => runningNow.current))) {
        setText(words)
        setNotice(BUSY)
        return
      }
      await submit(words, { speak: true })
    } finally {
      setHold('idle')
    }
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

  // Only prepare an editable draft. A tool still needs its own review
  // after the person fills the details and sends the message.
  function suggest(prefix: string) {
    setText(prefix)
    field.current?.focus()
  }

  return (
    <div className="flex flex-col">
      {privateSession && privateShortcuts && !text && !pictures.length && !stopping && !sending && (
        <div className="order-first mb-2 flex flex-wrap gap-2 [@media(max-height:30rem)]:hidden">
          <button type="button" className="flex min-h-10 cursor-pointer items-center gap-1.5 rounded-full border border-rule bg-paper px-3 text-meta hover:bg-tint"
            onClick={() => suggest('Search the web for ')}><SourceIcon kind="web" />Search the web</button>
          <button type="button" className="flex min-h-10 cursor-pointer items-center gap-1.5 rounded-full border border-rule bg-paper px-3 text-meta hover:bg-tint"
            onClick={() => suggest('Remind me to ')}><AppIcon app="reminders" />Set a reminder</button>
        </div>
      )}
      {/* Pictures dropped anywhere on the box are attached; while a file is dragged over it,
          its edge turns ink on tint. The tray of pictures sits above the field, inside it. */}
      <form
        autoComplete={privateSession ? 'off' : undefined}
        onSubmit={(event) => {
          event.preventDefault()
          void send()
        }}
        onDragEnter={(event) => {
          if (!holdsFiles(event)) return
          event.preventDefault()
          setDragDepth((depth) => depth + 1)
        }}
        onDragOver={(event) => {
          if (!holdsFiles(event)) return
          event.preventDefault()
          event.dataTransfer.dropEffect = saving ? 'none' : 'copy'
        }}
        onDragLeave={(event) => {
          if (holdsFiles(event)) setDragDepth((depth) => Math.max(depth - 1, 0))
        }}
        onDrop={(event) => {
          if (!holdsFiles(event)) return
          event.preventDefault()
          setDragDepth(0)
          attach([...event.dataTransfer.files])
        }}
        data-dropping={dragDepth > 0 || undefined}
        className={`flex min-h-15 flex-col rounded-[1.875rem] border p-1.5 pl-5 wide:pl-5.5 ${
          dragDepth > 0 ? 'border-ink bg-tint' : 'border-rule bg-paper has-[textarea:focus]:border-ink-muted'
        }`}
      >
        {pictures.length > 0 && (
          <PictureTray
            pictures={pictures}
            onRemove={(key) => tray.remove(key)}
            onRetry={(key) => tray.retry(key)}
            onEdit={(key, region) => {
              tray.edit(key, region)
              field.current?.focus()
            }}
            onStopEditing={() => tray.stopEditing()}
            onAnimate={features?.video?.installed ? () => {
              tray.animate()
              field.current?.focus()
            } : undefined}
          />
        )}
        <div className="flex items-end gap-1 wide:gap-1.5">
          <input
            ref={picker}
            type="file"
            accept={PICTURE_TYPES.join(',')}
            hidden
            multiple
            onChange={event => {
              attach(Array.from(event.currentTarget.files ?? []))
              event.currentTarget.value = ''
              field.current?.focus()
            }}
          />
          <button
            type="button"
            aria-label="Attach pictures"
            title="Attach pictures"
            disabled={saving || animating}
            onClick={() => picker.current?.click()}
            className="-ms-3 grid size-send shrink-0 cursor-pointer place-items-center rounded-full text-ink-muted pointer-fine:hover:bg-tint pointer-fine:hover:text-ink"
          >
            <PlusIcon />
          </button>
          <label htmlFor={MESSAGE_FIELD_ID} className="sr-only">
            Message Splash
          </label>
          <textarea
            id={MESSAGE_FIELD_ID}
            autoComplete={privateSession ? 'off' : undefined}
            autoCorrect={privateSession ? 'off' : undefined}
            spellCheck={privateSession ? false : undefined}
            ref={field}
            rows={1}
            value={text}
            disabled={saving}
            placeholder={animating ? 'Describe the motion' : editing ? 'Describe your edit' : placeholder}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={onKeyDown}
            onPaste={onPaste}
            className="max-h-[calc(6lh+1.375rem)] min-w-0 flex-1 resize-none bg-transparent py-[0.6875rem] text-body leading-[1.45] text-ink outline-none placeholder:text-ink-muted disabled:cursor-default"
          />
          {onPrivate && (
            <button
              type="button"
              aria-label="Start private chat"
              title="Start private chat"
              disabled={sending || hold !== 'idle' || free !== 'off'}
              onClick={() => {
                if (text.trim() || pictures.length) {
                  setNotice('Clear this draft and its attachments before starting a private chat.')
                  return
                }
                onPrivate()
              }}
              className="grid size-send shrink-0 cursor-pointer place-items-center rounded-full text-ink-muted pointer-fine:hover:bg-tint pointer-fine:hover:text-ink disabled:cursor-default [&>svg]:size-4.5"
            >
              <LockIcon />
            </button>
          )}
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
              className={`grid size-send shrink-0 cursor-pointer touch-none place-items-center rounded-full text-ink select-none disabled:cursor-default disabled:text-ink-muted ${
                free === 'hearing' ? 'bg-ink text-paper' : hold === 'listening' || free !== 'off' ? 'bg-tint' : ''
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
            disabled={!stopping && (empty || saving || waiting || tooLong)}
            className="grid size-send shrink-0 cursor-pointer place-items-center rounded-full bg-ink text-paper disabled:cursor-default disabled:bg-tint disabled:text-ink-muted"
          >
            <Glyph shown={!stopping}>
              <SendIcon />
            </Glyph>
            <Glyph shown={stopping}>
              <StopIcon />
            </Glyph>
          </button>
        </div>
      </form>
      <div aria-live="polite" className="px-5.5 text-chip text-ink-muted">
        {saving ? (
          <p className="pt-2">Saving this chat to memory…</p>
        ) : tooLong ? (
          <p className="pt-2">{LONG_EDIT}</p>
        ) : notice ? (
          <p className="pt-2">{notice}</p>
        ) : (
          freeShown && <p className="pt-2">{FREE_LINE[freeShown]}</p>
        )}
      </div>
      {TIMINGS_SHOWN && !privateSession && last && <p className="px-5.5 pt-1 text-chip text-ink-muted">{timingsLine(last)}</p>}
    </div>
  )
}
