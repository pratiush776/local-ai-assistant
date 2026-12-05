import { useEffect, useLayoutEffect, useState, type RefObject } from 'react'
import { SPLASH_ID } from '../core/mail'
import type { IslandPhase } from '../theme/island'

/** How Splash looks: by what goes on, or `away` while it is the island. */
type State = 'rest' | 'typing' | 'working' | 'away'

/** Splash's size in each state; `away` is the size of the island's pill. */
const SCALE: Record<State, number> = { rest: 1, typing: 0.9, working: 1.1, away: 1.3 }

/** The island's pill, in rem: Splash at its `away` size. */
const PILL_REM = 2.75

interface Props {
  ref: RefObject<HTMLButtonElement | null>
  phase: IslandPhase
  /** A turn runs in the chat. */
  working: boolean
  /** Set while the chat has a view and its island is closed: Splash opens it again. */
  onOpen?: () => void
  /** The island Splash travels to and becomes. */
  island: RefObject<HTMLElement | null>
  /** The message field Splash watches as you type. */
  fieldId: string
}

/**
 * Splash, the character: a small watery blob with two eyes, at home on the message box's
 * top edge, at its left end (its parent is placed around the box). Resting, it blinks; as
 * you type it shrinks a little and its eyes follow the caret; while a turn runs it hops.
 * When an app opens it travels to the top centre and becomes the island; when the island
 * closes it comes home. Decorative, except that it is a button that opens a closed island
 * again.
 */
export function Splash({ ref, phase, working, onOpen, island, fieldId }: Props) {
  const look = useCaretLook(fieldId, working)
  const state: State =
    phase !== 'closed' ? 'away' : working ? 'working' : look !== null ? 'typing' : 'rest'

  // At home Splash's place is its parent's; away it is moved to the island's pill, measured
  // at each step of the morph, so a window resized while the island is open is caught.
  useLayoutEffect(() => {
    const element = ref.current
    if (!element) return
    if (state !== 'away') {
      element.style.transform = `scale(${SCALE[state]})`
      return
    }
    const target = island.current
    const { x, y } = target ? travel(element, target) : { x: 0, y: 0 }
    element.style.transform = `translate(${x}px, ${y}px) scale(${SCALE.away})`
  }, [ref, island, state, phase])

  const eyes =
    state === 'typing'
      ? `translate(${(look ?? 0) * 0.25}rem, 0.25rem)`
      : state === 'working'
        ? 'translate(0, 0.0625rem)'
        : undefined

  return (
    <button
      ref={ref}
      id={SPLASH_ID}
      type="button"
      aria-label="Open Mail"
      aria-hidden={onOpen ? undefined : true}
      disabled={!onOpen}
      onClick={onOpen}
      data-state={state}
      data-hidden={phase === 'open' || phase === 'closing' ? '' : undefined}
      className="splash"
    >
      <span className="splash-body">
        <span className="splash-kicks">
          <i />
          <i />
          <i />
          <i />
        </span>
        <span className="splash-hop">
          <span className="splash-ink" />
          <span className="splash-ink" />
          <span className="splash-eyes" style={{ transform: eyes }}>
            <span className="splash-eye" />
            <span className="splash-eye" />
          </span>
        </span>
      </span>
    </button>
  )
}

/** From Splash's home to the centre of the island's pill, in pixels. */
function travel(splash: HTMLElement, island: HTMLElement): { x: number; y: number } {
  const parent = splash.offsetParent?.getBoundingClientRect()
  if (!parent) return { x: 0, y: 0 }
  const home = {
    x: parent.left + splash.offsetLeft + splash.offsetWidth / 2,
    y: parent.top + splash.offsetTop + splash.offsetHeight / 2,
  }
  const box = island.getBoundingClientRect()
  const pill = PILL_REM * parseFloat(getComputedStyle(document.documentElement).fontSize)
  return { x: box.left + box.width / 2 - home.x, y: box.top + pill / 2 - home.y }
}

/**
 * Where the caret is in the field while you type, from -1 (at its start) to 1 (well into
 * the line); `null` while the field is empty or not in use. Read again as the text and the
 * caret move, and as a turn starts or ends (sending empties the field).
 */
function useCaretLook(fieldId: string, working: boolean): number | null {
  const [look, setLook] = useState<number | null>(null)
  useEffect(() => {
    const field = document.getElementById(fieldId)
    if (!(field instanceof HTMLTextAreaElement)) return
    let meter: CanvasRenderingContext2D | null = null
    const update = () => {
      if (document.activeElement !== field || field.value.trim() === '') {
        setLook(null)
        return
      }
      meter ??= document.createElement('canvas').getContext('2d')
      setLook(meter ? caretLook(field, meter) : 0)
    }
    update()
    const events = ['input', 'focus', 'blur', 'keyup', 'click'] as const
    for (const event of events) field.addEventListener(event, update)
    document.addEventListener('selectionchange', update)
    return () => {
      for (const event of events) field.removeEventListener(event, update)
      document.removeEventListener('selectionchange', update)
    }
  }, [fieldId, working])
  return look
}

/** The caret's place on its line, from -1 to 1: level with Splash at 1.25rem, right at 11.25rem. */
function caretLook(field: HTMLTextAreaElement, meter: CanvasRenderingContext2D): number {
  const before = field.value.slice(0, field.selectionStart)
  const line = before.slice(before.lastIndexOf('\n') + 1)
  meter.font = getComputedStyle(field).font
  const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
  const caret = meter.measureText(line).width % Math.max(field.clientWidth, 1)
  return Math.max(-1, Math.min(1, (caret / rem - 1.25) / 10))
}
