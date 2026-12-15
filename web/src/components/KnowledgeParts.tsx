import { useId, useLayoutEffect, useRef, useState, type HTMLAttributes, type ReactNode, type RefObject } from 'react'
import { escapeKey, QUIET } from '../core/hand'
import { CARD_ROWS, TRAIL_LABEL, type TrailStep } from '../core/knowledge'
import type { Ref } from '../core/types'
import { useServices } from '../services'
import { BackIcon, CheckIcon, DownloadIcon, ItemIcon, TrailChevronIcon } from './Icons'

/*
 * The parts every page of Knowledge is made of (web/DESIGN.md, "Knowledge's pages"): the
 * trail, the header, a card and its rows, a row with a tick, and the foot. A page of an item
 * is drawn by KnowledgePage.tsx, a screen of a choice by KnowledgeScreens.tsx.
 */

/** The side inset of every part, narrower where the island is narrow. */
export const INSET = 'px-5 @max-[32rem]:px-3.5'

/**
 * The trail over a page: the way the person came, every step but the last a link that goes
 * back to it, between small chevrons; the last, where they are (`here`; none while it is
 * read), in ink. One line: when the whole trail does not fit, its middle steps fold into
 * "…" (the first step, "…", the parent, where they are), and where they are is cut with an
 * ellipsis if it still does not fit. Where the island is narrow it is the way back to the
 * parent alone ("‹ parent"). A copy of the whole trail, out of sight, is measured against
 * the room there is, so the trail unfolds again as the island widens. On a screen of a
 * choice, Escape on the trail goes back one step as anywhere on the screen (`onEscape`),
 * and never closes the island.
 */
export function PageTrail({
  steps,
  here,
  onEscape,
}: {
  steps: TrailStep[]
  here: string | null
  onEscape?: () => void
}) {
  const nav = useRef<HTMLElement>(null)
  const whole = useRef<HTMLOListElement>(null)
  const [folded, setFolded] = useState(false)
  useLayoutEffect(() => {
    const box = nav.current
    const all = whole.current
    if (!box || !all) return
    const fit = () => {
      const style = getComputedStyle(box)
      const room = box.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)
      setFolded(all.scrollWidth > room + 0.5)
    }
    fit()
    const observer = new ResizeObserver(fit)
    observer.observe(box)
    observer.observe(all)
    return () => observer.disconnect()
  }, [])

  const parent = steps.at(-1)
  const shown: (TrailStep | null)[] = folded && steps.length > 2 ? [steps[0], null, steps[steps.length - 1]] : steps
  return (
    <nav
      ref={nav}
      aria-label={TRAIL_LABEL}
      // While a Knowledge item or a screen of it is open, the island may grow (index.css).
      data-island-tall=""
      onKeyDown={onEscape ? escapeKey(onEscape) : undefined}
      className="relative shrink-0 ps-2 pe-5 text-meta @max-[32rem]:ps-0.5 @max-[32rem]:pe-3.5"
    >
      <ol className="flex min-w-0 flex-nowrap items-center overflow-hidden @max-[32rem]:hidden">
        {shown.map((step, at) =>
          step === null ? (
            <li key="fold" className="flex shrink-0 items-center">
              <span className="px-1.5 text-ink-muted">…</span>
              <TrailChevronIcon />
            </li>
          ) : (
            <li key={at} className="flex shrink-0 items-center">
              <button
                type="button"
                onClick={step.onGo}
                className="flex min-h-11 cursor-pointer items-center rounded-full px-3 font-medium text-ink-muted pointer-fine:hover:bg-tint pointer-fine:hover:text-ink"
              >
                <span className="block max-w-[14.375rem] truncate">{step.label}</span>
              </button>
              <TrailChevronIcon />
            </li>
          ),
        )}
        {here !== null && (
          <li aria-current="page" className="flex min-h-11 min-w-0 items-center px-3 font-semibold text-ink">
            <span className="truncate">{here}</span>
          </li>
        )}
      </ol>
      {/* The whole trail, out of sight, measured against the room there is. */}
      <ol
        ref={whole}
        aria-hidden="true"
        className="pointer-events-none invisible absolute top-0 left-0 flex w-max items-center whitespace-nowrap"
      >
        {steps.map((step, at) => (
          <li key={at} className="flex items-center">
            <span className="flex min-h-11 items-center px-3 font-medium">
              <span className="block max-w-[14.375rem] truncate">{step.label}</span>
            </span>
            <TrailChevronIcon />
          </li>
        ))}
        {here !== null && <li className="flex min-h-11 items-center px-3 font-semibold">{here}</li>}
      </ol>
      {parent !== undefined && (
        <button
          type="button"
          onClick={parent.onGo}
          className="hidden min-h-11 max-w-full cursor-pointer items-center gap-1.5 rounded-full px-3 font-medium text-ink-muted pointer-fine:hover:bg-tint pointer-fine:hover:text-ink @max-[32rem]:inline-flex"
        >
          <BackIcon />
          <span className="sr-only">Back to </span>
          <span className="truncate">{parent.label}</span>
        </button>
      )}
    </nav>
  )
}

/**
 * A page's header: its name in the display font (`id`, which takes the focus as the page
 * opens), and its one quiet line, when it has one. `children` take the name's place (a
 * memory's words being corrected).
 */
export function PageHeader({
  id,
  title,
  subtitle = null,
  headingRef,
  children,
}: {
  id: string
  title: string
  subtitle?: string | null
  headingRef?: RefObject<HTMLHeadingElement | null>
  children?: ReactNode
}) {
  return (
    <header className={`pt-1 pb-4 ${INSET}`}>
      {children ?? (
        <h3
          ref={headingRef}
          id={id}
          tabIndex={-1}
          className="mt-1.5 font-display text-panel-title leading-[1.3] wrap-break-word"
        >
          {title}
        </h3>
      )}
      {subtitle !== null && <p className="mt-1 text-meta text-ink-muted">{subtitle}</p>}
    </header>
  )
}

/** The cards of a page, one under the other. */
export function Cards({ children }: { children: ReactNode }) {
  return <div className={`flex flex-col gap-3 pb-4 ${INSET}`}>{children}</div>
}

/**
 * A card: a hairline edge, rounded; its heading row (the heading, " · n" when it has a
 * count, and at most one action at its right: `action`, `null` while it is not there yet,
 * which keeps the row's height), then what it holds.
 */
export function Card({
  heading,
  count = null,
  action,
  children,
}: {
  heading: string
  count?: number | null
  action?: ReactNode
  children?: ReactNode
}) {
  const id = useId()
  return (
    <section aria-labelledby={id} className="rounded-card border border-rule">
      <div
        className={
          action === undefined
            ? 'flex min-h-12 items-center px-4 @max-[32rem]:px-3.5'
            : 'flex min-h-13 items-center justify-between gap-3 ps-4 pe-1 @max-[32rem]:ps-3.5 @max-[32rem]:pe-0.5'
        }
      >
        <h4 id={id} className="text-meta font-semibold text-ink-muted">
          {heading}
          {count !== null && count > 0 && <span className="font-medium"> · {count}</span>}
        </h4>
        {action}
      </div>
      {children}
    </section>
  )
}

/** A card's one action, in its heading row: its words, an icon before or after them, and its full name when the words are short. */
export function CardAction({
  id,
  label,
  named,
  before,
  after,
  onPress,
}: {
  id: string
  label: string
  named: string
  before?: ReactNode
  after?: ReactNode
  onPress: () => void
}) {
  return (
    <button
      type="button"
      id={id}
      aria-label={named}
      onClick={onPress}
      className="flex min-h-11 shrink-0 cursor-pointer items-center gap-1.5 rounded-full px-3 text-chip font-semibold text-ink pointer-fine:hover:bg-tint"
    >
      {before}
      {label}
      {after}
    </button>
  )
}

/**
 * A card's rows, one pattern everywhere: past `CARD_ROWS`, the first of them, then "Show
 * all n", which shows the rest in place, the focus on the first row it brought.
 */
export function CardRows({ children }: { children: ReactNode[] }) {
  const list = useRef<HTMLUListElement>(null)
  const [all, setAll] = useState(false)
  const more = children.length > CARD_ROWS && !all
  return (
    <ul ref={list} className="px-4 pb-1 @max-[32rem]:px-3.5">
      {more ? children.slice(0, CARD_ROWS) : children}
      {more && (
        <li className="border-t border-rule">
          <button
            type="button"
            onClick={() => {
              setAll(true)
              requestAnimationFrame(() =>
                list.current?.children[CARD_ROWS]?.querySelector<HTMLElement>('button, a')?.focus(),
              )
            }}
            className="-mx-2 flex min-h-11 w-[calc(100%+1rem)] cursor-pointer items-center rounded-row px-2 text-meta font-semibold text-ink pointer-fine:hover:bg-tint"
          >
            Show all {children.length}
          </button>
        </li>
      )}
    </ul>
  )
}

/** A row's words: its name, and its quiet line under it. */
export function RowText({ title, line, muted = false }: { title: string; line: string | null; muted?: boolean }) {
  return (
    <span className="flex min-w-0 flex-col gap-0.5">
      <span className={`wrap-break-word ${muted ? 'text-ink-muted' : 'text-ink'}`}>{title}</span>
      {line !== null && line !== '' && <span className="text-meta wrap-break-word text-ink-muted">{line}</span>}
    </span>
  )
}

/** A row's icon, at the top of its first line. */
export function RowIcon({ children }: { children: ReactNode }) {
  return <span className="mt-px self-start text-ink-muted">{children}</span>
}

/** The look of a row that opens something: its icon, its words, and at its end a chevron (its columns: `OPENS_COLUMNS`). */
export const OPENS =
  '-mx-2 grid min-h-11 w-[calc(100%+1rem)] cursor-pointer items-center gap-x-3 rounded-row px-2 py-3 text-left text-row leading-[1.4] text-ink-muted pointer-fine:hover:bg-tint @max-[32rem]:gap-x-2.5'
export const OPENS_COLUMNS = 'grid-cols-[1.125rem_minmax(0,1fr)_0.875rem]'

/** The look of a row that only says something: its icon and its words. */
export const SAYS = 'grid grid-cols-[1.125rem_minmax(0,1fr)] gap-x-3 py-3 text-row leading-[1.4] @max-[32rem]:gap-x-2.5'

/**
 * A row of a choice with a round tick at its end, pressed while it is ticked. One `held`
 * is ticked, dimmed, and can not be unticked here (a thing already in the space). One
 * `off` can not be ticked (as many are ticked as can be), and looks as it is.
 */
export function TickRow({
  kind,
  title,
  line,
  ticked,
  held = false,
  off = false,
  onToggle,
}: {
  kind: string
  title: string
  line: string | null
  ticked: boolean
  held?: boolean
  off?: boolean
  onToggle: () => void
}) {
  const fixed = held || off
  return (
    <li className="border-t border-rule">
      <button
        type="button"
        aria-pressed={ticked || held}
        aria-disabled={fixed || undefined}
        onClick={fixed ? undefined : onToggle}
        className={`-mx-2 grid min-h-11 w-[calc(100%+1rem)] grid-cols-[1.125rem_minmax(0,1fr)_1.375rem] items-center gap-x-3 rounded-row px-2 py-3 text-left text-row leading-[1.4] @max-[32rem]:gap-x-2.5 ${
          fixed ? 'cursor-default' : 'cursor-pointer pointer-fine:hover:bg-tint'
        }`}
      >
        <RowIcon>
          <ItemIcon kind={kind} />
        </RowIcon>
        <RowText title={title} line={line} muted={held} />
        {held ? (
          <span className="flex size-5.5 items-center justify-center rounded-full bg-rule text-ink-muted">
            <CheckIcon />
          </span>
        ) : ticked ? (
          <span className="flex size-5.5 items-center justify-center rounded-full bg-ink text-paper">
            <CheckIcon />
          </span>
        ) : (
          <span className="size-5.5 rounded-full border-[0.09375rem] border-ink-muted" />
        )}
      </button>
    </li>
  )
}

/**
 * The foot of a page or a screen: its actions, under a hairline, which stay while the rest
 * scrolls. `confirm`: it holds a question over its buttons.
 */
export function PageFoot({
  confirm = false,
  children,
  ...group
}: {
  confirm?: boolean
  children: ReactNode
} & Pick<HTMLAttributes<HTMLDivElement>, 'role' | 'aria-label' | 'aria-describedby' | 'onKeyDown'>) {
  return (
    <div
      {...group}
      className={`flex shrink-0 border-t border-rule pt-3.5 pb-0.5 ${INSET} ${
        confirm ? 'flex-col gap-2.5' : 'flex-wrap items-center gap-2'
      }`}
    >
      {children}
    </div>
  )
}

/** A foot button's icon and words; where the island is narrow, the icon alone, the words still its name. */
export function IconWords({ icon, words }: { icon: ReactNode; words: string }) {
  return (
    <>
      {icon}
      <span className="@max-[32rem]:sr-only">{words}</span>
    </>
  )
}

/** "Download original": a plain link to the file's bytes as they were added, saved, never shown. */
export function DownloadOriginal({ file }: { file: Ref }) {
  const { api } = useServices()
  return (
    <a href={api.originalUrl(file.id)} download className={QUIET}>
      <IconWords icon={<DownloadIcon />} words="Download original" />
    </a>
  )
}

/** The line of a foot: why the last change was not made. Said as it comes: always there, empty until then. */
export function FootLine({ line }: { line: string | null }) {
  return (
    <p role="status" className="w-full text-meta text-ink-muted empty:hidden">
      {line ?? ''}
    </p>
  )
}
