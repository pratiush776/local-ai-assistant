import { useContext, useId, useLayoutEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../core/api'
import { dayTold } from '../core/knowledge'
import { OWNER, type OwnerNote } from '../core/meeting'
import { OPEN_SHOWN, openRows, talkAbout, type HeldRow, type OpenRow } from '../core/stillOpen'
import { useServices } from '../services'
import { StruckText, TickMark } from './TickMark'
import { BeginChat } from './todayScreen'
import { refreshOwner } from './useNotes'

const NOT_TICKED = 'Couldn’t tick that off. Try again.'
const NOT_BACK = 'Couldn’t bring that back. Try again.'
const GONE = 'That can’t be brought back any more.'
const NO_CHAT = 'Couldn’t start a chat. Try again.'

/** The circle's target reaches past it, over the first of the text, to a finger's width where the page's type is small. */
const TICK_TARGET = 'after:absolute after:-inset-y-[0.325rem] after:-start-[0.1875rem] after:-end-[0.4625rem]'
const WORD = 'relative flex min-h-11 min-w-11 shrink-0 cursor-pointer items-center justify-center rounded-full px-3 text-row font-semibold text-ink after:absolute after:inset-x-0 after:top-1/2 after:h-[3.4rem] after:-translate-y-1/2 pointer-fine:hover:bg-paper/50'

/** `map` with `id` as `value`, or without it (`undefined`). */
function having<V>(map: ReadonlyMap<string, V>, id: string, value: V | undefined): ReadonlyMap<string, V> {
  const next = new Map(map)
  if (value === undefined) next.delete(id)
  else next.set(id, value)
  return next
}

/**
 * What the person left open for another time, on Today: each to tick off or to talk about.
 * One ticked off stays where it is, struck through, until this list is drawn anew.
 */
export function StillOpen() {
  const { api } = useServices()
  const client = useQueryClient()
  const beginChat = useContext(BeginChat)
  const heading = useId()
  const list = useRef<HTMLUListElement>(null)
  const { data } = useQuery({ queryKey: OWNER, queryFn: api.owner, gcTime: 0, retry: 1 })
  const [held, setHeld] = useState<ReadonlyMap<string, HeldRow>>(new Map())
  const [problems, setProblems] = useState<ReadonlyMap<string, string>>(new Map())
  // The first row that "All" brought, once it was pressed.
  const [brought, setBrought] = useState<string | null>(null)
  useLayoutEffect(() => {
    if (brought !== null) list.current?.querySelector<HTMLElement>(`[data-open="${CSS.escape(brought)}"] button`)?.focus()
  }, [brought])

  const rows = openRows(data?.notes ?? [], held)
  if (rows.length === 0) return null
  const shown = brought !== null ? rows : rows.filter((row, at) => at < OPEN_SHOWN || held.has(row.note.id))
  const firstHidden = rows.find((row) => !shown.includes(row))

  const hold = (id: string, row: HeldRow | undefined) => setHeld((all) => having(all, id, row))
  const say = (id: string, problem?: string) => setProblems((all) => having(all, id, problem))

  /** Ticks a row off, or takes its tick back: drawn at once, and drawn back when it failed. */
  async function tick({ note, done: was }: OpenRow) {
    const before = held.get(note.id)
    if (before?.busy) return
    const at = rows.findIndex((row) => row.note.id === note.id)
    const answered: HeldRow = {
      note, done: !was, busy: false, under: before?.under ?? rows.slice(at + 1).map((row) => row.note.id),
    }
    hold(note.id, { ...answered, busy: true })
    say(note.id)
    try {
      await api.changeNote(note.id, { action: was ? 'undone' : 'done', revision: note.revision })
    } catch (error) {
      hold(note.id, before)
      say(note.id, !was ? NOT_TICKED : error instanceof ApiError && error.status === 409 ? GONE : NOT_BACK)
      void refreshOwner(client)
      return
    }
    hold(note.id, answered)
    await refreshOwner(client)
    // Put back and read again, the row is the note as read.
    const read = client.getQueryData<{ notes: OwnerNote[] }>(OWNER)?.notes
    if (was && read?.some((each) => each.id === note.id)) {
      setHeld((all) => all.get(note.id) === answered ? having(all, note.id, undefined) : all)
    }
  }

  async function talk({ id, text }: OwnerNote) {
    say(id)
    try {
      await beginChat.current?.(talkAbout(text))
    } catch {
      say(id, NO_CHAT)
    }
  }

  return (
    <section aria-labelledby={heading} className="mt-7 min-w-0">
      <h2 id={heading} className="mb-1 font-display text-title @min-[34rem]:text-panel-title">Still open</h2>
      <ul ref={list}>
        {shown.map((row) => (
          <Row key={row.note.id} row={row} busy={held.get(row.note.id)?.busy === true} problem={problems.get(row.note.id)}
            onTick={() => void tick(row)} onTalk={() => void talk(row.note)} />
        ))}
      </ul>
      {firstHidden && (
        <button type="button" onClick={() => setBrought(firstHidden.note.id)} className={`${WORD} -ms-3`}>
          All {rows.length}
        </button>
      )}
    </section>
  )
}

function Row({ row: { note, done }, busy, problem, onTick, onTalk }: {
  row: OpenRow
  busy: boolean
  problem: string | undefined
  onTick: () => void
  onTalk: () => void
}) {
  const circle = useRef<HTMLButtonElement>(null)
  return (
    <li data-open={note.id} className="border-t border-rule py-1.5 first:border-t-0">
      <div className="flex min-w-0 items-start">
        <button
          ref={circle}
          type="button"
          aria-label={`Mark "${note.text}" as ${done ? 'not done' : 'done'}`}
          // Excluded from the press motion of index.css while its change is out.
          data-disabled={busy ? '' : undefined}
          onClick={onTick}
          // The ring, not its target, stands in line with the heading.
          className={`group relative z-1 -ms-[calc((var(--spacing-11)-1.125rem)/2)] flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full ${TICK_TARGET} ${busy ? '' : 'active:scale-94'}`}
        >
          <TickMark done={done} hover={!busy} />
        </button>
        <div className="min-w-0 max-w-measure text-message @min-[34rem]:text-body">
          <StruckText text={note.text} done={done} />
          {done && <span className="sr-only">Done.</span>}
          {note.observed_at && (
            <time dateTime={note.observed_at} className="block text-meta text-ink-muted">{dayTold(note.observed_at, new Date())}</time>
          )}
        </div>
        {done ? (
          <button key="undo" type="button" aria-label={`Undo: ${note.text}`} data-disabled={busy ? '' : undefined}
            // The button goes: the focus stays in the row.
            onClick={() => { circle.current?.focus({ preventScroll: true }); onTick() }} className={`${WORD} ms-auto`}>
            Undo
          </button>
        ) : (
          <button key="talk" type="button" aria-label={`Talk about "${note.text}"`} onClick={onTalk} className={`${WORD} ms-auto`}>
            Talk
          </button>
        )}
      </div>
      {problem && <p role="alert" className="pb-2 text-meta text-ink-muted">{problem}</p>}
    </li>
  )
}
