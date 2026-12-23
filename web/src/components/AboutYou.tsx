import { useEffect, useRef, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { FILLED, QUIET } from '../core/hand'
import { HEADINGS, redrawn, underHeadings, type DrawnLine, type MeetingLine } from '../core/meeting'
import type { Paper } from '../services'
import { reducedMotion } from '../theme/motion'
import { isWide, subscribeWide } from '../theme/panel'
import { CloseIcon } from './Icons'
import { TRANSCRIPT } from './islandDismiss'

const NAME = 'About you'

const CLOSE = 'flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink'

/**
 * The first meeting's paper: what Splash noted, under its headings, and at its foot that
 * nothing is kept yet, with Finish. While the person chooses, each line can be taken off
 * and the foot keeps the lines that stand there, or nothing. A press on it keeps an open
 * island open. `as`: docked beside the talk, or inside a sheet or a card of its own.
 */
export function AboutYou({ paper, as, onClose }: { paper: Paper; as: 'panel' | 'sheet' | 'card'; onClose?: () => void }) {
  const box = useRef<HTMLElement>(null)
  const { lines, choosing, busy } = paper
  // A press takes its own button away: the focus stays on the paper.
  const stay = () => box.current?.focus({ preventScroll: true })
  const body = (
    <>
      <div className="flex min-h-11 items-center gap-2.5">
        <h2 className="min-w-0 flex-1 font-display text-panel-title">{NAME}</h2>
        {onClose && <button type="button" aria-label="Close" onClick={onClose} className={CLOSE}><CloseIcon /></button>}
      </div>
      <div className={as === 'panel' ? 'min-h-0 flex-1 overflow-y-auto' : 'min-h-0 overflow-y-auto'}>
        <Lines lines={lines} onTakeOff={choosing ? (id) => { paper.takeOff(id); stay() } : undefined} busy={busy} />
      </div>
      {choosing ? (
        <div className="flex flex-col gap-2 pt-3 pr-3">
          {lines.length > 0 && (
            <button type="button" disabled={busy} onClick={() => paper.keep(lines)} className={`${FILLED} justify-center`}>
              Keep these
            </button>
          )}
          <button type="button" disabled={busy} onClick={() => paper.keep([])} className={`${QUIET} justify-center`}>
            Keep nothing
          </button>
        </div>
      ) : (
        <div className="flex min-h-11 items-center justify-between gap-3 pt-3 pr-3">
          <span className="text-meta text-ink-muted">Nothing is kept yet</span>
          <button type="button" onClick={() => { paper.finish(); stay() }} className={QUIET}>Finish</button>
        </div>
      )}
    </>
  )
  const shared = { ref: box, tabIndex: -1, [TRANSCRIPT]: '' }
  if (as === 'panel') {
    return (
      <aside {...shared} aria-label={NAME}
        className="flex min-h-0 min-w-0 flex-1 flex-col gap-2 rounded-panel bg-paper py-4 pr-2 pl-5 text-ink outline-none">
        {body}
      </aside>
    )
  }
  if (as === 'card') {
    return (
      <aside {...shared} aria-label={NAME}
        className="paper-card mb-3 flex max-h-[min(26rem,52dvh)] flex-col gap-2 rounded-panel border border-rule bg-paper pt-2 pr-2 pb-4 pl-5 text-ink outline-none">
        {body}
      </aside>
    )
  }
  return <section {...shared} className="flex min-h-0 flex-col gap-2 text-ink outline-none">{body}</section>
}

/** The paper's lines. One that comes writes itself in, left to right; one that goes fades out to the left. */
function Lines({ lines, onTakeOff, busy }: { lines: MeetingLine[]; onTakeOff?: (id: number) => void; busy: boolean }) {
  // Those there when the paper is first drawn are drawn as they are.
  const [drawn, setDrawn] = useState(() => lines.map((line): DrawnLine => ({ ...line, is: 'still' })))
  const next = redrawn(drawn, lines)
  if (next !== drawn) {
    const goes = next.some((line) => line.is === 'gone') && !reducedMotion()
    setDrawn(goes ? next : next.filter((line) => line.is !== 'gone'))
  }
  return (
    <div className="flex flex-col gap-3">
      {underHeadings(drawn).map(({ heading, lines }) => (
        <section key={heading} className="flex flex-col">
          {HEADINGS[heading] && <h3 className="text-label text-ink-muted">{HEADINGS[heading]}</h3>}
          {lines.map((line) => (
            <div key={`${line.id}/${line.text}`} data-line={line.is}
              inert={line.is === 'gone'}
              onAnimationEnd={() => {
                if (line.is === 'gone') setDrawn((now) => now.filter((one) => one !== line))
              }}
              className={`paper-line flex items-start gap-1 ${onTakeOff ? '' : 'pr-3'}`}>
              <p className={`min-w-0 flex-1 py-0.5 leading-snug wrap-anywhere ${heading === 'name' ? 'text-title' : 'text-row'}`}>
                {line.text}
              </p>
              {onTakeOff && (
                <button type="button" aria-label={`Remove: ${line.text}`} disabled={busy} onClick={() => onTakeOff(line.id)}
                  className="-my-2.5 flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink-muted hover:text-ink [&>svg]:size-3.5">
                  <CloseIcon />
                </button>
              )}
            </div>
          ))}
        </section>
      ))}
    </div>
  )
}

/** In a narrow window the paper is a chip at the top right; pressed, it opens as a sheet from below. */
export function PaperChip({ paper }: { paper: Paper }) {
  const count = paper.lines.length
  const { sheet, openSheet } = paper
  // The sheet belongs to the narrow layout: the paper is docked in a wide one.
  useEffect(() => subscribeWide(() => {
    if (isWide()) openSheet(false)
  }), [openSheet])
  return (
    <Dialog.Root open={sheet} onOpenChange={openSheet}>
      <Dialog.Trigger className="flex min-h-11 cursor-pointer items-center rounded-full bg-paper px-4 text-chip font-semibold whitespace-nowrap text-ink">
        <span key={count} className="paper-count">{NAME}{count > 0 && ` · ${count}`}</span>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 bg-bone/72 transition-opacity duration-(--motion-base) ease-out data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:opacity-0" />
        <Dialog.Popup
          aria-label={NAME}
          {...{ [TRANSCRIPT]: '' }}
          className="fixed inset-x-3 bottom-3 flex max-h-[calc(100dvh-1.5rem)] flex-col rounded-panel border border-rule bg-paper pt-3 pr-3 pb-5 pl-6 text-ink transition-[translate,opacity] duration-(--motion-base) ease-out data-ending-style:translate-y-8 data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:translate-y-8 data-starting-style:opacity-0"
        >
          <AboutYou paper={paper} as="sheet" onClose={() => openSheet(false)} />
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

/** Says a new line once to a screen reader, wherever the paper is: docked, a chip or a sheet. */
export function PaperSaid({ lines }: { lines?: MeetingLine[] }) {
  // Those there when the chat is opened are not new.
  const [known, setKnown] = useState<MeetingLine[] | null>(null)
  const [said, setSaid] = useState('')
  if (lines && (known === null || lines.some((line) => !known.some((one) => one.id === line.id)))) {
    if (known !== null) {
      const fresh = lines.filter((line) => !known.some((one) => one.id === line.id))
      setSaid(fresh.map((line) => `${HEADINGS[line.heading] ?? NAME}: ${line.text}`).join('. '))
    }
    setKnown([...(known ?? []), ...lines])
  }
  return <p role="status" className="sr-only">{said}</p>
}
