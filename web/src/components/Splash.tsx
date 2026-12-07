import { useEffect, useRef, useState, type RefObject } from 'react'
import { useTravelHome } from '../theme/splash'

/** How Splash looks, by what goes on. */
type State = 'rest' | 'typing' | 'working'

/** How long a press shows: a squish and a blink. */
const PRESS_MS = 160
/** With nothing done for this long, the eyes come back to the centre. */
const LOOK_IDLE_MS = 3000
/** How far the eyes turn, in rem, at most: sideways and up or down. */
const LOOK_X_REM = 0.25
const LOOK_Y_REM = 0.1875
/** From this distance on, in rem, the eyes are turned all the way. */
const LOOK_REACH_REM = 12
/** Splash beside the greeting is this many times its size at home (index.css). */
const GREETING_SIZE = 2

interface Props {
  /** Splash's body, which the island measures to rise from and come back to. */
  ref: RefObject<HTMLElement | null>
  /**
   * Where Splash is: at home on the message box, or, on the new-chat screen, twice its
   * size beside the greeting.
   */
  place: 'home' | 'greeting'
  /** Splash is the island: it is not drawn at home. */
  away: boolean
  /** A turn runs in the chat. */
  working: boolean
  /** The message field Splash watches as you type. */
  fieldId: string
}

/**
 * Splash, the character: a small blob of Splash island's own material (its soft charcoal,
 * tokens.css), with a hairline edge and two eyes in the island's light ink, at home on the
 * message box's top edge, at its left end (its parent is placed around the box); on the
 * new-chat screen it greets you beside the greeting, twice as large, and when the first
 * message is sent it travels from there to its home. Resting, it blinks; as you type it
 * shrinks a little; while a turn runs it hops. Its eyes turn toward what you did last: the
 * pointer, the caret as you type, or what has focus. When an app opens Splash at home
 * becomes Splash island (Island.tsx), and is not drawn here until the island has come
 * home; on the new-chat screen the island grows out of Splash at home on the message box
 * as the box glides to a chat's place, and the one beside the greeting leaves with the
 * greeting (NewChat.tsx). Decorative: a press only makes it squish and blink.
 */
export function Splash({ ref, place, away, working, fieldId }: Props) {
  const typing = useTyping(fieldId, working)
  const eyes = useLook(ref, fieldId, away, place === 'greeting' ? GREETING_SIZE : 1)
  const [pressed, press] = usePress()
  const state: State = working ? 'working' : typing ? 'typing' : 'rest'
  const splash = useRef<HTMLDivElement>(null)
  useTravelHome(splash, ref, place === 'home')

  return (
    <div
      ref={splash}
      aria-hidden="true"
      onPointerDown={press}
      data-state={state}
      data-place={place === 'greeting' ? place : undefined}
      data-away={away ? '' : undefined}
      data-pressed={pressed ? '' : undefined}
      className="splash"
    >
      <span className="splash-body">
        <span className="splash-kicks">
          <i />
          <i />
          <i />
          <i />
        </span>
        <span ref={ref} className="splash-hop">
          <span className="splash-edge" />
          <span className="splash-edge" />
          <span className="splash-fill" />
          <span className="splash-fill" />
          <span ref={eyes} className="splash-eyes">
            <span className="splash-eye" />
            <span className="splash-eye" />
          </span>
        </span>
      </span>
    </div>
  )
}

/** Whether a press shows now, and what starts one: it shows for a short beat. */
function usePress(): [boolean, () => void] {
  const [pressed, setPressed] = useState(false)
  const timer = useRef(0)
  useEffect(() => () => clearTimeout(timer.current), [])
  return [
    pressed,
    () => {
      clearTimeout(timer.current)
      setPressed(true)
      timer.current = window.setTimeout(() => setPressed(false), PRESS_MS)
    },
  ]
}

/**
 * Whether you are typing: the message field holds focus and text. Read again as the text
 * changes, and as a turn starts or ends (sending empties the field).
 */
function useTyping(fieldId: string, working: boolean): boolean {
  const [typing, setTyping] = useState(false)
  useEffect(() => {
    const field = document.getElementById(fieldId)
    if (!(field instanceof HTMLTextAreaElement)) return
    const update = () =>
      setTyping(document.activeElement === field && field.value.trim() !== '')
    update()
    const events = ['input', 'focus', 'blur'] as const
    for (const event of events) field.addEventListener(event, update)
    return () => {
      for (const event of events) field.removeEventListener(event, update)
    }
  }, [fieldId, working])
  return typing
}

/** What Splash looks toward: a point on the screen, the caret, or an element. */
type Look =
  | { kind: 'point'; x: number; y: number }
  | { kind: 'caret' }
  | { kind: 'element'; element: Element }

/**
 * Turns the eyes toward the newest of: the pointer, the caret as you type in the message
 * field, the element that took focus. Drawn at most once a frame, straight on the eyes
 * element (the one returned, for the eyes); back to the centre after a few seconds with
 * nothing done, while Splash is away, and always where motion is reduced. `body` is where
 * the eyes look from; `size`, how many times its home size Splash is drawn (the eyes turn
 * that much further).
 */
function useLook(
  body: RefObject<HTMLElement | null>,
  fieldId: string,
  away: boolean,
  size: number,
): RefObject<HTMLSpanElement | null> {
  const eyes = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    const target = eyes.current
    const origin = body.current
    if (!target || !origin) return
    const centre = () => {
      target.style.transform = ''
    }
    if (away || matchMedia('(prefers-reduced-motion: reduce)').matches) {
      centre()
      return
    }
    const field = document.getElementById(fieldId)
    let meter: CanvasRenderingContext2D | null = null
    let last: Look | null = null
    let frame = 0
    let idle = 0

    const draw = () => {
      frame = 0
      const point = last ? pointOf(last) : null
      if (!point) return centre()
      const box = origin.getBoundingClientRect()
      const dx = point.x - (box.left + box.width / 2)
      const dy = point.y - (box.top + box.height / 2)
      const distance = Math.hypot(dx, dy)
      if (distance < 1) return centre()
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
      const reach = Math.min(1, distance / (LOOK_REACH_REM * rem)) / distance
      target.style.transform = `translate(${dx * reach * LOOK_X_REM * size}rem, ${dy * reach * LOOK_Y_REM * size}rem)`
    }
    const pointOf = (look: Look): { x: number; y: number } | null => {
      if (look.kind === 'point') return look
      if (look.kind === 'element') {
        if (!look.element.isConnected) return null
        const box = look.element.getBoundingClientRect()
        return { x: box.left + box.width / 2, y: box.top + box.height / 2 }
      }
      if (!(field instanceof HTMLTextAreaElement)) return null
      meter ??= document.createElement('canvas').getContext('2d')
      return meter ? caretPoint(field, meter) : null
    }
    const look = (next: Look) => {
      last = next
      clearTimeout(idle)
      idle = window.setTimeout(() => {
        last = null
        if (!frame) frame = requestAnimationFrame(draw)
      }, LOOK_IDLE_MS)
      if (!frame) frame = requestAnimationFrame(draw)
    }

    const onPointer = (event: PointerEvent) => look({ kind: 'point', x: event.clientX, y: event.clientY })
    const onFocus = (event: FocusEvent) => {
      if (event.target === field) look({ kind: 'caret' })
      else if (event.target instanceof Element) look({ kind: 'element', element: event.target })
    }
    const onCaret = () => {
      if (document.activeElement === field) look({ kind: 'caret' })
    }
    document.addEventListener('pointermove', onPointer, { passive: true })
    document.addEventListener('focusin', onFocus)
    document.addEventListener('selectionchange', onCaret)
    field?.addEventListener('input', onCaret)
    return () => {
      document.removeEventListener('pointermove', onPointer)
      document.removeEventListener('focusin', onFocus)
      document.removeEventListener('selectionchange', onCaret)
      field?.removeEventListener('input', onCaret)
      cancelAnimationFrame(frame)
      clearTimeout(idle)
      centre()
    }
  }, [body, fieldId, away, size])
  return eyes
}

/** Where the caret is on the screen: across its line, at the height of the field's middle. */
function caretPoint(
  field: HTMLTextAreaElement,
  meter: CanvasRenderingContext2D,
): { x: number; y: number } {
  const style = getComputedStyle(field)
  const before = field.value.slice(0, field.selectionStart)
  const line = before.slice(before.lastIndexOf('\n') + 1)
  meter.font = style.font
  const start = parseFloat(style.paddingLeft)
  const width = Math.max(field.clientWidth - start - parseFloat(style.paddingRight), 1)
  const box = field.getBoundingClientRect()
  return {
    x: box.left + field.clientLeft + start + (meter.measureText(line).width % width),
    y: box.top + box.height / 2,
  }
}
