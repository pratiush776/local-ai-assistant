import { useEffect, useRef, useState, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { Dialog } from '@base-ui/react/dialog'
import type { Look } from '../core/looks'
import { hasPassage, sourceOpen } from '../core/sources'
import type { Source } from '../core/types'
import { ChevronRightIcon, CloseIcon, ExternalIcon, SourceIcon } from './Icons'
import { TRANSCRIPT } from './islandDismiss'

/** The source whose panel is open, how it is read out, and the tag or number that opened it. */
export interface OpenedSource {
  source: Source
  label: string
  opener: HTMLElement
}

/** Open, on its soft pill: an item in the island or a web page. */
const OPEN_CONTROL =
  'inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-full bg-tint px-4.5 text-row font-semibold text-ink no-underline'

/**
 * What the panel holds, in order: the source's icon and name as its title, with Close; its
 * detail (an email's subject and day or a web page's title in strong ink, any other's in
 * muted `meta`); "What Splash read" and the passage, as plain text in a hairline box, its
 * line breaks kept (none when the turn kept no passage); then Open for its kind, if any:
 * an email in Mail or an item in Knowledge, in the chat's island (`onOpenLook`), or a web
 * page in a new tab, its host beside it. `inset` keeps the blocks under the title clear of
 * the close button's column, as the sheet draws them.
 */
export function SourcePanelBody({
  source,
  closeRef,
  inset = false,
  onClose,
  onOpenLook,
}: {
  source: Source
  closeRef?: RefObject<HTMLButtonElement | null>
  inset?: boolean
  onClose: () => void
  onOpenLook?: (look: Look) => void
}) {
  const open = sourceOpen(source)
  const strong = source.kind === 'mail' || source.kind === 'web'
  const pad = inset ? ' pr-3' : ''
  return (
    <>
      <div className="flex items-center gap-2.5">
        <span className="flex shrink-0 text-ink-muted">
          <SourceIcon kind={source.kind} />
        </span>
        <h2 className="min-w-0 flex-1 font-display text-title wrap-anywhere">
          {source.name}
        </h2>
        <button
          ref={closeRef}
          type="button"
          aria-label="Close"
          onClick={onClose}
          className="flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink"
        >
          <CloseIcon />
        </button>
      </div>
      {source.detail && (
        <p className={`wrap-anywhere ${strong ? 'text-message font-semibold' : 'text-meta text-ink-muted'}${pad}`}>
          {source.detail}
        </p>
      )}
      {hasPassage(source) && (
        <div className={`flex flex-col gap-2${pad}`}>
          <h3 className="text-label text-ink-muted">What Splash read</h3>
          <span className="text-meta text-ink-muted">
            {source.cited ? 'Cited in this answer' : 'Splash read this passage but did not cite it in the answer.'}
          </span>
          {/* Someone else's words: text only, never HTML, no address made a link. */}
          <blockquote className="rounded-row border border-rule px-4 py-3.5 text-passage whitespace-pre-line wrap-anywhere">
            {source.text}
          </blockquote>
        </div>
      )}
      {open !== null &&
        ('url' in open ? (
          <div className={`flex flex-wrap items-center gap-x-3 gap-y-1${pad}`}>
            <a href={open.url} target="_blank" rel="noopener noreferrer" className={OPEN_CONTROL}>
              {open.label}
              <ExternalIcon />
            </a>
            <span className="min-w-0 text-meta text-ink-muted wrap-anywhere">{open.host}</span>
          </div>
        ) : onOpenLook && (
          <button type="button" onClick={() => onOpenLook(open.look)} className={`${OPEN_CONTROL} self-start`}>
            {open.label}
            <ChevronRightIcon />
          </button>
        ))}
    </>
  )
}

interface Props {
  /** The source whose panel is open, or `null` while it is closed. */
  opened: OpenedSource | null
  /** The wide layout: the panel stands beside the chat, in `slot`; else it is a sheet. */
  wide: boolean
  /** The page's place for the panel beside the chat (Shell). */
  slot: HTMLElement | null
  /** Closes the panel. */
  onClose: () => void
  /** Open pressed for an item: it opens in the chat's island, the focus coming back to `opener` when the island closes. */
  onOpenLook?: (look: Look, opener: HTMLElement) => void
}

/**
 * A source's panel: in the wide layout a paper panel beside the chat, the page's third
 * column; in a narrow one a sheet over the chat at the bottom of the window, on a veil of
 * the page. One at a time: another source takes its place. Opening it, or another source in
 * it, puts the focus on its Close; Close, Escape (and, for the sheet, a press on the veil)
 * close it and give the focus back to the tag or number that opened it. Open for an item
 * closes it and opens the item in the chat's island.
 */
export function SourcePanel({ opened, wide, slot, onClose, onOpenLook }: Props) {
  if (wide) {
    if (opened === null || slot === null) return null
    return createPortal(<SourceAside opened={opened} onClose={onClose} onOpenLook={onOpenLook} />, slot)
  }
  return <SourceSheet opened={opened} onClose={onClose} onOpenLook={onOpenLook} />
}

type FormProps = Omit<Props, 'wide' | 'slot' | 'opened'>

/** The panel beside the chat: a labelled region that fades in where it stands. */
function SourceAside({ opened, onClose, onOpenLook }: FormProps & { opened: OpenedSource }) {
  const closeRef = useRef<HTMLButtonElement>(null)
  const { source, label, opener } = opened
  useEffect(() => closeRef.current?.focus(), [opened])
  const close = () => {
    onClose()
    if (opener.isConnected) opener.focus()
  }
  return (
    <aside
      aria-label={label}
      // A press in it keeps the chat's island open, as a press on the chat's turns does.
      {...{ [TRANSCRIPT]: '' }}
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return
        event.preventDefault()
        close()
      }}
      className="flex w-source shrink-0 flex-col gap-5 overflow-y-auto rounded-panel bg-paper pt-4 pr-4 pb-6 pl-6 text-ink transition-opacity duration-(--motion-base) ease-out starting:opacity-0"
    >
      <SourcePanelBody
        source={source}
        closeRef={closeRef}
        onClose={close}
        onOpenLook={onOpenLook && ((look) => {
          onClose()
          onOpenLook(look, opener)
        })}
      />
    </aside>
  )
}

/** The panel as a sheet at the bottom of a narrow window: a modal dialog that rises in over a veil. */
function SourceSheet({ opened, onClose, onOpenLook }: FormProps & { opened: OpenedSource | null }) {
  const closeRef = useRef<HTMLButtonElement>(null)
  // The source stays drawn while the sheet closes.
  const [kept, setKept] = useState(opened)
  if (opened !== null && opened !== kept) setKept(opened)
  const shown = opened ?? kept
  // Open for an item hands the focus to the island, not back to the tag.
  const focusBack = useRef(true)
  useEffect(() => {
    if (opened !== null) focusBack.current = true
  }, [opened])
  return (
    <Dialog.Root open={opened !== null} onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 bg-bone/72 transition-opacity duration-(--motion-base) ease-out data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:opacity-0" />
        <Dialog.Popup
          aria-label={shown?.label}
          initialFocus={closeRef}
          finalFocus={() => (focusBack.current && shown?.opener.isConnected ? shown.opener : false)}
          {...{ [TRANSCRIPT]: '' }}
          className="fixed inset-x-3 bottom-3 flex max-h-[calc(100dvh-1.5rem)] flex-col gap-4.5 overflow-y-auto rounded-panel border border-rule bg-paper pt-3 pr-3 pb-6 pl-6 text-ink transition-[translate,opacity] duration-(--motion-base) ease-out data-ending-style:translate-y-8 data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:translate-y-8 data-starting-style:opacity-0"
        >
          {shown && (
            <SourcePanelBody
              source={shown.source}
              closeRef={closeRef}
              inset
              onClose={onClose}
              onOpenLook={onOpenLook && ((look) => {
                focusBack.current = false
                onClose()
                onOpenLook(look, shown.opener)
              })}
            />
          )}
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
