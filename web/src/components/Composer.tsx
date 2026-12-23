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
  type Ref,
  type RefObject,
} from 'react'
import { useQuery } from '@tanstack/react-query'
import { cardAnswer, saysWhat } from '../core/cardAnswer'
import { PICTURE_TYPES, pictureIntent, preparePicture } from '../core/pictures'
import { timingsLine } from '../core/stopwatch'
import { handsFree, idleFiller } from '../core/handsfree'
import type { MicError, VoiceFinal } from '../core/capture'
import type { OpenMessage } from '../core/live'
import { isPaste } from '../core/pasted'
import { EMPTY_DRAFT, editDraft, mergeDraft, needsReview, pastedInto, type MessageDraft } from '../core/spokenInput'
import { HandsFreeDock, ListeningStrip, TranscriptReview } from './SpokenInput'
import { Tray } from '../core/tray'
import type { Attachment, Decision, PictureIntent } from '../core/types'
import { featuresQuery, settingsQuery, useServices, useVoice, voiceQuery } from '../services'
import { AppIcon, SourceIcon, Glyph, MicIcon, PlusIcon, SendIcon, StopIcon } from './Icons'
import { PictureTray } from './PictureTray'

const NOTICE_MS = 4000
const EDIT_LIMIT = 4000
const LONG_EDIT = 'Use 4,000 characters or fewer for the instructions.'

const BUSY = 'Still working on your last message. Stop it to send another.'
const MIC_ON = 'Microphone access granted. Hold to talk or tap for hands-free.'
const MIC_REFUSED = "Allow Splash to use the microphone in your device’s privacy settings."
const micError = (reason: MicError) => ({
  muted: 'Microphone muted. Unmute it and try again.',
  ended: 'Microphone disconnected. Select a microphone and try again.',
  offline: 'Lost the connection to Splash. Try again.',
  failed: 'Couldn’t record. Check your microphone and try again.',
})[reason]
const MIC_FAILED = "Couldn't start the microphone. Check your device and try again."
const MISSED = "Didn't catch that."
const PRESS_IT = 'Press the button on the card for this one.'

/** Words begun sooner than this after a card came were not said to it. */
const READ_MS = 500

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
  /** Opens the microphone, hands-free, where it is not open yet. */
  talk(): Promise<void>
}

/** Input origin belongs to the message. Settings control playback separately. */
export interface MessageOptions extends PictureIntent {
  attachments?: Attachment[]
  voiceInput: boolean
  /** The texts pasted into the message, each as it stands in it. Absent when there are none. */
  pasted?: string[]
  /** Said hands-free: the message can be taken back while the person goes on with it. */
  open?: (message: OpenMessage) => void
}

/** The question card that waits in the chat, for an answer in words. */
export interface WaitingCard {
  decision: Pick<Decision, 'request_id' | 'action' | 'title' | 'needs_press'> & { no?: string }
  /** Does what its buttons do. `spoken`: it was said, so what follows is spoken too. */
  answer: (choice: 'yes' | 'no', spoken: boolean) => void
  /** Says aloud that an answer did not count. */
  again: () => void
  /** Asks it aloud: once, as soon as nobody speaks. A card without it was asked by the answer it stands in. */
  ask?: () => void
}

interface Props {
  transferMicTo?: RefObject<string | null>
  card?: WaitingCard
  beforePrivate?: Ref<() => boolean>
  privateShortcuts?: boolean
  /** A turn runs in this chat: the one button is Stop, and Enter does not send. */
  running: boolean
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
  /** Voice still loads for a talk that was begun: the face says so in the field's place. */
  loading?: boolean
  /** That talk goes on by typing instead. */
  onTyping?: () => void
  /** Said hands-free, and not sent yet: the words that are certain, "" as speech begins. */
  onSaying?: (words: string) => void
  ref?: Ref<ComposerHandle>
}

/**
 * The microphone through a hold: `idle`; `opening` from the press until sound comes;
 * `listening` while sound is captured; `working` from the release until the words are sent.
 */
type Hold = 'idle' | 'opening' | 'listening' | 'working'

/**
 * A paper pill: the message field and one filled circle, Send or Stop. Where the backend
 * can listen, a microphone sits beside it: hold it to talk, let go to send the words as a
 * spoken message. Playback follows the user's preference. While a spoken answer plays and
 * no turn runs, Stop ends the speech. Under the field, on the development server, the
 * stopwatch of the last spoken turn of the chat on screen (`Voice`).
 *
 * Pictures are picked, pasted or dropped. A spoken message uses them only when the user
 * explicitly chose to edit or animate a picture.
 */
export function Composer({
  running,
  card,
  transferMicTo,
  saving = false,
  placeholder = 'Message Splash',
  chat,
  onSend,
  onStop,
  onSaying,
  loading = false,
  onTyping,
  beforePrivate,
  privateShortcuts,
  ref,
}: Props) {
  const { api, voice, pictures: local, privateSession } = useServices()
  const { data: ability } = useQuery(voiceQuery(api))
  const { data: features } = useQuery(featuresQuery(api))
  const { data: settings } = useQuery(settingsQuery(api))
  const { speaking, audible, last, partial } = useVoice()
  const [review, setReview] = useState<VoiceFinal | null>(null)
  const [queued, setQueued] = useState<VoiceFinal | null>(null)
  const sendingVoice = useRef(false)
  const [draft, setDraft] = useState(EMPTY_DRAFT)
  const { text } = draft
  const [notice, setNotice] = useState<string | null>(null)
  const [hold, setHold] = useState<Hold>('idle')
  const free = useSyncExternalStore(handsFree.subscribe, handsFree.current)
  const session = useSyncExternalStore(handsFree.subscribe, handsFree.details)
  const [sending, setSending] = useState(false)
  const field = useRef<HTMLTextAreaElement>(null)
  const picker = useRef<HTMLInputElement>(null)
  const held = useRef(false)
  // A release can still be waiting for the device after the page is put away.
  const tapAllowed = useRef(false)
  const attempt = useRef(0)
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
  // A sidebar action must never silently discard a regular draft or recording.
  const hasDraft = !!text.trim() || pictures.length > 0
  const keepDraft = !!text.trim() || (pictures.length > 0 && !editing)
  useImperativeHandle(beforePrivate, () => () => {
    if (review || queued || sending || hold !== 'idle' || free !== 'off') {
      setNotice('Finish sending or recording before starting a private chat.')
      return false
    }
    if (hasDraft) {
      setNotice('Clear this draft and its attachments before starting a private chat.')
      field.current?.focus()
      return false
    }
    return true
  }, [review, queued, sending, hold, free, hasDraft])

  /** A click on the microphone: it stays open, and each pause sends what was said. */
  const startHandsFree = useCallback(async () => {
    voice.preparePlayback(ability?.sample_rate ?? null) // the click wakes the sound for the answers
    const started = await handsFree.start(voice, ability?.streaming === true)
    if (started === 'denied') setNotice(MIC_REFUSED)
    if (started === 'failed') setNotice(MIC_FAILED)
  }, [voice, ability])

  useImperativeHandle(ref, () => ({
    showBusy: () => setNotice(BUSY),
    talk: startHandsFree,
    choosePicture(attachment, action) {
      if (saving) return
      handsFree.stop()
      void chat().then(async threadId => {
        const url = api.attachmentUrl(threadId, attachment.id)
        const source = privateSession ? await privateSession.media(url) : url
        tray.reuse(attachment, source, action)
        field.current?.focus()
      }).catch(() => setNotice('Couldn’t load this picture. Try again.'))
    },
  }), [api, chat, saving, tray, privateSession, startHandsFree])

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
  }, [text, free, review])

  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => setNotice(null), NOTICE_MS)
    return () => clearTimeout(timer)
  }, [notice])

  /** Cancel a hold or a tap still waiting for the browser's permission check. */
  const discard = useCallback(() => {
    if (!tapAllowed.current) return
    tapAllowed.current = false
    attempt.current++
    setHold('idle')
    voice.discard()
    if (!held.current) return // release() will clear its working state
    held.current = false
    setHold('idle')
  }, [voice])

  // The single permitted handoff is from Today to its own new thread.
  const mounted = useRef(false)
  // The newest card on the screen: since when, also when it was gone for a while, whether
  // an unsure answer had it asked again, and whether something else was said since it asked.
  const cardId = card?.decision.request_id
  const cardSeen = useRef<{ id?: string; at: number; again: boolean; past: boolean }>({ at: 0, again: false, past: false })
  useLayoutEffect(() => {
    if (cardId === undefined || cardId === cardSeen.current.id) return
    cardSeen.current = { id: cardId, at: performance.now(), again: false, past: false }
  }, [cardId])
  useLayoutEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      discard()
      const transfer = transferMicTo?.current === window.location.pathname
      // React can reattach the same composer within this commit.
      if (!transfer) queueMicrotask(() => { if (!mounted.current) handsFree.stop() })
    }
  }, [discard, transferMicTo])

  useEffect(() => {
    const leave = () => {
      discard()
      setQueued(null)
      handsFree.stop()
      voice.stopSpeaking()
    }
    const hidden = () => {
      if (document.hidden) leave()
    }
    window.addEventListener('pagehide', leave)
    window.addEventListener('splash-window-hidden', leave)
    window.addEventListener('splash-settings', leave)
    window.addEventListener('blur', discard)
    document.addEventListener('visibilitychange', hidden)
    return () => {
      window.removeEventListener('pagehide', leave)
      window.removeEventListener('splash-window-hidden', leave)
      window.removeEventListener('splash-settings', leave)
      window.removeEventListener('blur', discard)
      document.removeEventListener('visibilitychange', hidden)
      discard()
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
    setQueued(null)
    discard()
  }, [listen, discard, voice])
  useEffect(() => {
    if (speak === false) voice.stopSpeaking()
  }, [speak, voice])

  // A spoken interruption stops playback, never a tool that may already have run.
  // Keep one visible follow-up until the preceding turn settles. Nothing tentative
  // can be submitted or handed to a tool.
  async function accept(final: VoiceFinal, mode: 'hold' | 'free' | 'approved') {
    if (final.error || !final.text.trim()) {
      setNotice(final.error === 'failed' ? 'Couldn’t transcribe that. Try speaking again.' : MISSED)
      return
    }
    const busy = runningNow.current || sendingVoice.current || sending || saving
    if (busy || (mode !== 'approved' && needsReview({ review: !settings || settings.review_voice, draft: keepDraft }))) {
      handsFree.letGo()
      if (mode === 'free' && !keepDraft) handsFree.pauseForReview()
      else handsFree.stop()
      voice.stopSpeaking()
      setReview(final)
      return
    }
    if (card && !pictures.length && saidToCard(card, final, mode === 'approved')) {
      handsFree.letGo()
      return
    }
    sendingVoice.current = true
    setSending(true)
    setNotice(null)
    try {
      if (mode !== 'hold') voice.spoken(final, ability?.sample_rate ?? null)
      await submit(
        { ...EMPTY_DRAFT, text: final.text, voiceInput: true },
        mode === 'free' && !card ? { open: handsFree.sent } : {},
      )
    } finally {
      handsFree.letGo()
      sendingVoice.current = false
      setSending(false)
    }
  }

  /** Whether what was said is no message but the card's: its answer, or nothing that counts as one. */
  function saidToCard(card: WaitingCard, final: VoiceFinal, readOver: boolean): boolean {
    const said = cardAnswer(card.decision, final.text, readOver || final.clear === true)
    if (said === 'message') return false
    const early = !readOver && final.began !== undefined && final.began < cardSeen.current.at + READ_MS
    if (early || said === 'wait') return true
    if (said !== 'unsure') answerCard(card, said, final.text, true)
    else if (!cardSeen.current.again) {
      cardSeen.current.again = true
      setNotice(MISSED)
      askAgain(card)
    }
    return true
  }

  function answerCard(card: WaitingCard, choice: 'yes' | 'no', words: string, spoken: boolean) {
    if (cardSeen.current.past && !saysWhat(card.decision, words)) {
      // "Okay" to a card that asked a while ago is an answer to what was said since: it asks again.
      cardSeen.current = { ...cardSeen.current, at: performance.now(), past: false }
      setNotice(card.decision.title)
      if (spoken) askAgain(card)
      return
    }
    if (choice === 'no' || !card.decision.needs_press) return card.answer(choice, spoken)
    setNotice(PRESS_IT)
    if (spoken) askAgain(card)
  }

  function askAgain(card: WaitingCard) {
    if (ability?.speak && settings?.spoken_replies !== 'never') card.again()
  }

  // A question no answer asked is asked aloud in a talk, once: not over the person, nor over
  // what Splash still says. Asked once more when it is about other things.
  const asked = useRef<string | undefined>(undefined)
  useEffect(() => {
    if (!card?.ask || asked.current === cardId) return
    if (!ability?.speak || !settings || settings.spoken_replies === 'never') return
    if (speaking || session.pending || queued || sending || sendingVoice.current || review || running) return
    if (free !== 'listening') return
    asked.current = cardId
    card.ask()
  })

  useLayoutEffect(() => {
    if (!queued) return
    if (free === 'off') { setQueued(null); return }
    if (running || sending || saving || review || free === 'hearing' || session.pending) return
    setQueued(null)
    void accept(queued, 'free')
  })

  useLayoutEffect(() => handsFree.attach(
    final => setQueued(previous => {
      if (idleFiller(final.text)) return previous
      if (!previous) return final
      // What follows before the first is sent is one message with it.
      return {
        ...final, text: [previous.text, final.text].filter(Boolean).join(' '),
        error: previous.text || final.text ? null : final.error,
        clear: previous.clear && final.clear, began: previous.began,
      }
    }),
    reason => { setQueued(null); setNotice(micError(reason)) },
    undefined,
    // What follows a message that waits here is sent as one with it.
    words => { if (!queued) onSaying?.(words) },
  ))

  // A message goes out by itself, and can be taken back, unless the person's yes, a draft
  // or their own reading comes first.
  const takesBack = !card && !text.trim() && !pictures.length && !!settings && !settings.review_voice
  useLayoutEffect(() => {
    handsFree.patience = takesBack ? 'open' : 'closed'
    return () => { handsFree.patience = 'closed' }
  }, [takesBack])

  const acceptNow = useRef(accept)
  useLayoutEffect(() => { acceptNow.current = accept })

  function sendReview() {
    if (!review || !review.text.trim() || running || saving || sending) return
    setReview(null)
    if (keepDraft) {
      returnToTyping()
      setDraft(previous => mergeDraft(previous, { ...EMPTY_DRAFT, text: review.text.trim(), voiceInput: true }))
      return
    }
    // Reopen on this gesture, before a first message navigates to its chat.
    // A hide, device change or exit during review already cancelled that visit.
    if (handsFree.current() === 'review') {
      if (listen && !document.hidden) void startHandsFree()
      else handsFree.stop()
    }
    void accept(review, 'approved')
  }

  /** Sends `message`; refused, it returns to the field with its input mode and its pasted stretches. */
  async function submit(
    message: MessageDraft,
    extras: Omit<MessageOptions, 'voiceInput' | 'pasted'>,
    putBack?: () => void,
  ) {
    cardSeen.current.past = true
    const { text, voiceInput } = message
    const pasted = pastedInto(message)
    let options: MessageOptions = { ...extras, voiceInput, ...(pasted.length > 0 && { pasted }) }
    const restore = () => {
      if (mounted.current) handsFree.stop()
      setDraft(previous => mergeDraft(previous, message))
      putBack?.()
    }
    if (voiceInput && !options.attachments && (tray.current()[0]?.edit || tray.current()[0]?.animate)) {
      if (tray.waiting || text.trim().length > EDIT_LIMIT) {
        restore()
        return
      }
      const taken = tray.take()
      options = { ...options, attachments: taken.attachments, ...pictureIntent(taken) }
      putBack = taken.putBack
    }
    let taken: boolean
    try {
      taken = await onSend(text, options)
    } catch {
      // Restore the editable field before putting the message back.
      restore()
      return
    }
    if (!taken) {
      restore()
      setNotice(BUSY)
    }
  }

  /** Sends what is typed, with the pictures in the tray once they are all uploaded. */
  async function send() {
    if (active || review || empty || saving || tooLong || sending) return
    if (running) {
      setNotice(BUSY)
      return
    }
    if (waiting) return
    setDraft(EMPTY_DRAFT)
    const said = card && !pictures.length && cardAnswer(card.decision, text, true)
    if (card && (said === 'yes' || said === 'no')) return answerCard(card, said, text, draft.voiceInput)
    const { attachments, putBack, ...intent } = tray.take()
    // A restored recording has no active microphone gesture to wake playback.
    if (draft.voiceInput && ability?.speak && settings?.spoken_replies !== 'never') {
      voice.preparePlayback(ability.sample_rate)
    }
    await submit(draft, attachments.length > 0 ? { attachments, ...intent } : {}, putBack)
  }

  /** Attaches the pictures among `files`; the field keeps the focus where it had it. */
  function attach(files: File[]) {
    if (saving || files.length === 0) return
    if (free !== 'off') returnToTyping()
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

  /** The microphone is pressed (`at`, by the event's time): stop the old audio but leave pending actions intact. */
  function press(at: number) {
    if (free !== 'off' || held.current || hold !== 'idle' || saving || review || sending) return
    held.current = true
    attempt.current++
    tapAllowed.current = true
    setNotice(null)
    voice.stopSpeaking()
    setHold('opening')
    void voice
      .press(at, () => setHold('listening'), ability?.sample_rate ?? null, (reason) => {
        held.current = false
        tapAllowed.current = false
        setHold('idle')
        setNotice(micError(reason))
      }, ability?.streaming === true)
      .then((started) => {
        if (started === 'granted') setNotice(MIC_ON)
        if (started === 'denied') setNotice(MIC_REFUSED)
        if (started === 'failed') setNotice(MIC_FAILED)
      })
  }

  /** The microphone is let go: the words are sent as a spoken message. */
  async function release(at: number) {
    if (!held.current) return
    held.current = false
    setHold('working')
    const gesture = attempt.current
    try {
      const clip = await voice.release(at)
      if (!tapAllowed.current || attempt.current !== gesture) return
      // A click, not a hold: the microphone stays open (hands-free).
      if (clip.kind === 'short' && !document.hidden) await startHandsFree()
      if (clip.kind === 'missed') setNotice(MISSED)
      if (clip.kind === 'transcript') {
        await acceptNow.current(clip.final, 'hold')
        return
      }
      if (clip.kind !== 'clip') return
      const words = await voice.transcribe(clip.wav)
      // Voice is off: the microphone goes as the page reads that again.
      if (!tapAllowed.current || attempt.current !== gesture || words === null) return
      if (!words) {
        setNotice(MISSED)
        return
      }
      await acceptNow.current({ text: words, error: null, ms: 0 }, 'hold')
    } finally {
      if (gesture === attempt.current) {
        tapAllowed.current = false
        setHold('idle')
      }
    }
  }

  const inHandsFree = (free !== 'off' || loading) && !review
  const recording = hold === 'listening'
  const active = free !== 'off' || hold !== 'idle' || !!queued
  const status = hold === 'opening' ? 'Starting microphone…' : recording ? 'Listening' : 'Finishing…'
  // Playback can resume after a cough while the detector still reports sound.
  const voiceState = loading && free === 'off' ? 'loading'
    : audible ? 'speaking'
    : free === 'hearing' ? 'hearing'
    : session.pending ? 'finishing'
    : queued ? 'queued'
    : sending || running || speaking ? 'thinking'
    : 'listening'

  function returnToTyping() {
    onTyping?.()
    setQueued(null)
    handsFree.stop()
    requestAnimationFrame(() => field.current?.focus())
  }

  const isKey = (key: string) => key === ' ' || key === 'Enter'

  // Only prepare an editable draft. A tool still needs its own review
  // after the person fills the details and sends the message.
  function suggest(prefix: string) {
    setDraft({ ...EMPTY_DRAFT, text: prefix })
    field.current?.focus()
  }

  return (
    <div className="flex flex-col">
      {privateSession && privateShortcuts && !review && !active && !text && !pictures.length && !stopping && !sending && (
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
        className={inHandsFree ? '' : `flex min-h-15 flex-col rounded-[1.875rem] border p-1.5 pl-5 wide:pl-5.5 ${
          dragDepth > 0 ? 'border-ink bg-tint' : 'border-rule bg-paper has-[textarea:focus]:border-ink-muted'
        }`}
      >
        {review ? (
          <TranscriptReview result={review} draft={keepDraft}
            resumes={free === 'review' && !!listen && !keepDraft}
            disabled={running || sending || saving}
            onCancel={() => { setReview(null); returnToTyping() }}
            onChange={value => setReview({ ...review, text: value })}
            onSend={sendReview} />
        ) : inHandsFree ? (
          <HandsFreeDock state={voiceState} fieldId={MESSAGE_FIELD_ID}
            // The words a message goes on with are drawn in it, in the chat.
            partial={audible || session.goesOn !== null ? ''
              : [queued?.text, session.partial].filter(Boolean).join(' ')}
            close={returnToTyping} interrupt={() => handsFree.interrupt()}
            stop={stopping ? stop : undefined} finish={() => handsFree.finish()}
            cancel={() => { setQueued(null); handsFree.cancel() }} />
        ) : active && (
          <ListeningStrip status={status} active={recording} partial={partial}
            cancel={recording || hold === 'working' ? discard : undefined} />
        )}
        {!inHandsFree && pictures.length > 0 && (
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
        <div className={review || inHandsFree ? 'hidden' : 'flex items-end gap-1 wide:gap-1.5'}>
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
            onChange={(event) => {
              const typed = event.target.value
              const paste = isPaste(event.nativeEvent)
              setDraft((previous) => editDraft(previous, typed, paste))
            }}
            onKeyDown={onKeyDown}
            onPaste={onPaste}
            className="max-h-[calc(6lh+1.375rem)] min-w-0 flex-1 resize-none bg-transparent py-[0.6875rem] text-body leading-[1.45] text-ink outline-none placeholder:text-ink-muted disabled:cursor-default"
          />
          {ability?.listen && (
            <button
              type="button"
              aria-label={recording ? 'Listening' : 'Hold to talk, or click for hands-free'}
              disabled={saving || hold === 'working' || !!review || sending}
              onClick={({ detail, timeStamp }) => { if (detail === 0 && !held.current) { press(timeStamp); void release(timeStamp) } }}
              onPointerDown={(event) => {
                if (event.button !== 0) return
                event.currentTarget.setPointerCapture(event.pointerId)
                press(event.timeStamp)
              }}
              onPointerUp={(event) => void release(event.timeStamp)}
              onPointerCancel={discard}
              onKeyDown={(event) => {
                if (!isKey(event.key)) return
                event.preventDefault()
                if (!event.repeat) press(event.timeStamp)
              }}
              onKeyUp={(event) => {
                if (!isKey(event.key)) return
                event.preventDefault()
                void release(event.timeStamp)
              }}
              onContextMenu={(event) => event.preventDefault()}
              className={`grid size-send shrink-0 cursor-pointer touch-none place-items-center rounded-full text-ink select-none disabled:cursor-default disabled:text-ink-muted ${
                recording ? 'bg-tint' : ''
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
            disabled={!stopping && (active || empty || saving || sending || waiting || tooLong)}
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
        ) : null}
      </div>
      {TIMINGS_SHOWN && !privateSession && last && <p className="px-5.5 pt-1 text-chip text-ink-muted">{timingsLine(last)}</p>}
    </div>
  )
}
