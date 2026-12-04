import { useEffect, useId, useRef, useState, type RefObject } from 'react'
import { receiptOf, type Receipt } from '../core/decisions'
import type { Decision, Outcome } from '../core/types'
import { AlertIcon, DoneIcon, KindIcon, ShieldIcon } from './Icons'
import { WorkingLine } from './WorkingLine'

/** `--motion-fast`: how long an answered card takes to fade out under its receipt. */
const FADE_MS = 140
/** How long a new card's live region stays empty before the question is put in it. */
const ANNOUNCE_MS = 100

interface Props {
  decision: Decision
  /** The outcome it is drawn with: `waiting` and `doing` are the card, the rest a receipt. */
  outcome: Outcome
  /** Asked in the turn being drawn live: the card rises in. One read back does not move. */
  arriving: boolean
  /**
   * While `doing` and the turn runs: the sentence of the change beside the dot, or `null`
   * for the dot alone. `undefined` when no work is under way (the turn ended or was lost).
   */
  working?: string | null
  /** Answered no and waiting for its outcome: both buttons are off. */
  answering: boolean
  onAnswer?: (answer: 'yes' | 'no') => void
  /**
   * Its Yes or No was pressed on this screen: the keyboard focus stays at its place (the
   * working line while the change is made, the card while a no is taken, then the receipt).
   */
  holdsFocus?: boolean
}

/**
 * A question asked before a change: the card while it waits or the change is made, then
 * the one-line receipt that takes its place. When a card is answered on screen, it fades
 * out over its receipt.
 */
export function DecisionCard({
  decision,
  outcome,
  arriving,
  working,
  answering,
  onAnswer,
  holdsFocus = false,
}: Props) {
  const receipt = receiptOf(decision, outcome)
  const isCard = receipt === null
  const place = useRef<HTMLDivElement>(null)
  const focusTarget = useRef<HTMLElement>(null)
  const doing = (isCard ? outcome : null) === 'doing'

  // The press happened inside the card, and what was pressed is gone (the buttons give way
  // to the working line, the card to its receipt, a redrawn turn to the recorded one): the
  // focus follows to what stands there now. Never when the person has moved on elsewhere.
  useEffect(() => {
    if (!holdsFocus) return
    const active = document.activeElement
    const lost = active === null || active === document.body
    if (!lost && !place.current?.contains(active)) return
    focusTarget.current?.focus({ preventScroll: true })
  }, [holdsFocus, isCard, doing])
  // The card as it was last drawn, kept while it fades out once answered on screen.
  const [drawn, setDrawn] = useState({ isCard, outcome })
  const [leaving, setLeaving] = useState(false)
  const [answeredHere, setAnsweredHere] = useState(false)
  if (drawn.isCard !== isCard || (isCard && drawn.outcome !== outcome)) {
    if (drawn.isCard && !isCard) {
      setAnsweredHere(true)
      setLeaving(!window.matchMedia('(prefers-reduced-motion: reduce)').matches)
    }
    setDrawn({ isCard, outcome: isCard ? outcome : drawn.outcome })
  }

  useEffect(() => {
    if (!leaving) return
    const timer = setTimeout(() => setLeaving(false), FADE_MS)
    return () => clearTimeout(timer)
  }, [leaving])

  return (
    <div ref={place} className="grid">
      {(isCard || leaving) && (
        <Card
          decision={decision}
          doing={(isCard ? outcome : drawn.outcome) === 'doing'}
          working={working}
          answering={answering}
          onAnswer={onAnswer}
          motion={isCard ? (arriving ? 'arriving' : 'still') : 'leaving'}
          focusTarget={holdsFocus && isCard ? focusTarget : undefined}
        />
      )}
      {receipt && (
        <ReceiptLine
          receipt={receipt}
          fadeIn={answeredHere}
          focusTarget={holdsFocus ? focusTarget : undefined}
        />
      )}
    </div>
  )
}

const MOTION = {
  still: '',
  // As a sent message arrives: it fades in and rises 0.5rem.
  arriving:
    'transition-[opacity,translate] duration-(--motion-base) ease-out starting:translate-y-2 starting:opacity-0',
  leaving: 'opacity-0 transition-opacity duration-(--motion-fast) ease-out',
}

function Card({
  decision,
  doing,
  working,
  answering,
  onAnswer,
  motion,
  focusTarget,
}: {
  decision: Decision
  doing: boolean
  working?: string | null
  answering: boolean
  onAnswer?: (answer: 'yes' | 'no') => void
  motion: keyof typeof MOTION
  /** Where the focus goes after a press: the working line while doing, else the card. */
  focusTarget?: RefObject<HTMLElement | null>
}) {
  const titleId = useId()
  const leaving = motion === 'leaving'
  // A screen reader hears the question when it is asked: the live region is in the page,
  // empty, a moment before the words arrive in it.
  const [said, setSaid] = useState(false)
  useEffect(() => {
    if (motion !== 'arriving') return
    const timer = setTimeout(() => setSaid(true), ANNOUNCE_MS)
    return () => clearTimeout(timer)
  }, [motion])

  return (
    <section
      ref={focusTarget && !doing ? focusTarget : undefined}
      tabIndex={focusTarget && !doing ? -1 : undefined}
      role="group"
      aria-labelledby={titleId}
      inert={leaving}
      className={`col-start-1 row-start-1 w-full max-w-[30rem] rounded-card border border-rule bg-paper px-5 pt-4.5 pb-5 ${MOTION[motion]}`}
    >
      <div className="flex items-center gap-2.5 text-ink-muted">
        <KindIcon kind={decision.kind} />
        <h2 id={titleId} className="min-w-0 font-display text-title wrap-anywhere text-ink">
          {decision.title}
        </h2>
      </div>
      <p aria-live="polite" className="sr-only">
        {said ? decision.title : ''}
      </p>

      <dl className="mt-4 grid grid-cols-[5rem_minmax(0,1fr)] gap-x-4 gap-y-2">
        {decision.rows.map((row, index) => (
          <div key={index} className="contents">
            <dt className="pt-0.5 text-meta wrap-anywhere text-ink-muted">{row.label}</dt>
            <dd className="min-w-0 text-message">
              {/* Never cut: a value longer than eight lines scrolls inside its own box. */}
              <span
                className={`block max-h-[8lh] overflow-y-auto whitespace-pre-wrap wrap-anywhere text-ink ${
                  row.was !== null ? 'font-semibold' : ''
                }`}
              >
                {row.value}
              </span>
              {row.was !== null && (
                <span className="block text-meta wrap-anywhere text-ink-muted">Was {row.was}</span>
              )}
            </dd>
          </div>
        ))}
      </dl>

      {decision.note !== null && (
        <p className="mt-3 text-meta text-ink-muted">{decision.note}</p>
      )}
      {decision.warning !== null && (
        <div className="mt-4 flex items-start gap-2.5 rounded-row bg-tint px-3.5 py-3 text-[0.875rem] leading-[1.45] text-ink">
          <ShieldIcon />
          <p className="min-w-0">{decision.warning}</p>
        </div>
      )}

      <div
        ref={focusTarget && doing ? (focusTarget as RefObject<HTMLDivElement | null>) : undefined}
        tabIndex={focusTarget && doing ? -1 : undefined}
        className={doing ? 'mt-5 w-fit rounded-full' : 'mt-5'}
      >
        {doing ? (
          // The working line where the buttons were, while the change is under way. A card
          // fading out, or one whose turn is no longer running, keeps only its room: the
          // one dot is the turn's, and it never says work goes on that does not.
          leaving || working === undefined ? (
            <div className="min-h-7" />
          ) : (
            <WorkingLine sentence={working} />
          )
        ) : (
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={answering}
              onClick={() => onAnswer?.('yes')}
              className="min-h-11 cursor-pointer rounded-full bg-ink px-5 text-row font-semibold text-paper disabled:cursor-default disabled:bg-tint disabled:text-ink-muted"
            >
              {decision.action}
            </button>
            <button
              type="button"
              disabled={answering}
              onClick={() => onAnswer?.('no')}
              className="min-h-11 cursor-pointer rounded-full bg-tint px-5 text-row font-semibold text-ink disabled:cursor-default disabled:text-ink-muted"
            >
              No
            </button>
          </div>
        )}
      </div>
    </section>
  )
}

/** What stays of an answered card (DESIGN.md, "A receipt"). */
function ReceiptLine({
  receipt,
  fadeIn,
  focusTarget,
}: {
  receipt: Receipt
  fadeIn: boolean
  /** Its card was answered on this screen: the focus comes here once it stands in its place. */
  focusTarget?: RefObject<HTMLElement | null>
}) {
  const motion = fadeIn
    ? 'transition-opacity duration-(--motion-fast) ease-out starting:opacity-0'
    : ''
  const place = `col-start-1 row-start-1 self-start ${motion}`
  const focus = {
    ref: focusTarget as RefObject<HTMLDivElement | null> | undefined,
    tabIndex: focusTarget ? -1 : undefined,
  }
  if (receipt.look === 'quiet') {
    return (
      <div {...focus} className={`${place} py-0.5 text-meta wrap-anywhere text-ink-muted`}>
        {receipt.words}
      </div>
    )
  }
  return (
    <div
      {...focus}
      className={`${place} flex items-start gap-2.5 text-status leading-[1.45] font-normal wrap-anywhere text-ink`}
    >
      {receipt.look === 'done' ? <DoneIcon /> : <AlertIcon />}
      <p className="min-w-0">
        {receipt.look === 'done' ? (
          <>
            <span className="font-semibold">{receipt.words}</span>
            <span className="text-ink-muted"> · {receipt.values}</span>
          </>
        ) : (
          receipt.words
        )}
      </p>
    </div>
  )
}
