import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { escapeKey, FILLED, QUIET } from '../core/hand'
import { HEADINGS, redrawn, underHeadings, type DrawnLine, type MeetingLine } from '../core/meeting'
import type { Paper } from '../services'
import { reducedMotion } from '../theme/motion'
import { isWide, subscribeWide } from '../theme/panel'
import { CloseIcon } from './Icons'
import { TRANSCRIPT } from './islandDismiss'

const NAME = 'About you'

const CLOSE = 'flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink'

/**
 * The first meeting's paper: the notes from its chat, under their headings. Each can be
 * typed right where it stands, and has a × that takes it out. Its foot leads to Today
 * whenever they like: quiet while they talk, and the one filled button once they have said
 * goodbye. A press on it keeps an open island open. `as`: docked beside the talk, or inside
 * a sheet or a card of its own.
 */
export function AboutYou({ paper, as, onClose }: { paper: Paper; as: 'panel' | 'sheet' | 'card'; onClose?: () => void }) {
  const box = useRef<HTMLElement>(null)
  // What had the focus goes, a line's × or its field: the focus stays on the paper.
  const stay = () => box.current?.focus({ preventScroll: true })
  const body = (
    <>
      <div className="flex min-h-11 items-center gap-2.5">
        <h2 className="min-w-0 flex-1 font-display text-panel-title">{NAME}</h2>
        {onClose && <button type="button" aria-label="Close" onClick={onClose} className={CLOSE}><CloseIcon /></button>}
      </div>
      <div className={`-ml-2 min-h-0 overflow-y-auto pl-2 ${as === 'panel' ? 'flex-1' : ''}`}>
        <Lines lines={paper.lines} onReword={paper.reword} onTakeOut={(id) => { paper.takeOut(id); stay() }} stay={stay} />
      </div>
      <div className="flex flex-col pt-3 pr-3">
        <button type="button" onClick={paper.seeDay} className={`${paper.over ? FILLED : QUIET} justify-center`}>See your day</button>
      </div>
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
function Lines({ lines, onReword, onTakeOut, stay }: {
  lines: MeetingLine[]
  onReword: (id: string, text: string) => void
  onTakeOut: (id: string) => void
  stay: () => void
}) {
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
              className="paper-line flex items-start gap-1">
              <p className={`min-w-0 flex-1 leading-snug wrap-anywhere ${heading === 'name' ? 'text-title' : 'text-row'}`}>
                <Words line={line} onReword={(text) => onReword(line.id, text)} stay={stay} />
              </p>
              <button type="button" aria-label={`Remove: ${line.text}`} onClick={() => onTakeOut(line.id)}
                className="-my-2.5 flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink-muted hover:text-ink [&>svg]:size-3.5">
                <CloseIcon />
              </button>
            </div>
          ))}
        </section>
      ))}
    </div>
  )
}

const WORDS = '-ml-2 block w-full rounded-row px-2 py-0.5'

/**
 * A line's words. Pressed, they are a field in their place: Enter or leaving it keeps what
 * was typed there, Escape what stood there.
 */
function Words({ line, onReword, stay }: { line: MeetingLine; onReword: (text: string) => void; stay: () => void }) {
  const [open, setOpen] = useState(false)
  const label = `Change: ${line.text}`
  if (!open) {
    return (
      <button type="button" aria-label={label} onClick={() => setOpen(true)}
        className={`${WORDS} cursor-text text-left wrap-anywhere hover:bg-tint`}>
        {line.text}
      </button>
    )
  }
  const putBack = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    event.currentTarget.value = line.text
    stay()
  }
  return (
    <textarea autoFocus aria-label={label} rows={1} maxLength={line.heading === 'name' ? 40 : 240} defaultValue={line.text}
      onFocus={(event) => event.target.select()}
      onKeyDown={(event) => {
        if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
          event.preventDefault()
          stay()
        }
        escapeKey(() => putBack(event))(event)
      }}
      onBlur={(event) => {
        setOpen(false)
        const text = event.target.value.replace(/\s+/g, ' ').trim()
        if (text && text !== line.text) onReword(text)
      }}
      className={`${WORDS} field-sizing-content resize-none bg-tint outline-none`} />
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

/** The lines of `after` that `before` does not have. */
const notIn = (before: MeetingLine[], after: MeetingLine[]) => after.filter((line) => !before.some((one) => one.id === line.id))

/** Says a new line once to a screen reader, wherever the paper is: docked, a chip or a sheet. */
export function PaperSaid({ lines }: { lines?: MeetingLine[] }) {
  // Those there when the chat is opened are not new.
  const [known, setKnown] = useState<MeetingLine[] | null>(null)
  const [said, setSaid] = useState('')
  const fresh = lines && known && notIn(known, lines)
  if (lines && (!fresh || fresh.length > 0 || notIn(lines, known!).length > 0)) {
    if (fresh?.length) setSaid(fresh.map((line) => `${HEADINGS[line.heading] ?? NAME}: ${line.text}`).join('. '))
    setKnown(lines)
  }
  return <p role="status" className="sr-only">{said}</p>
}
