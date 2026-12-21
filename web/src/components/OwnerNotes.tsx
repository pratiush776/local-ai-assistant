import { useState } from 'react'
import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import type { Look } from '../core/looks'
import { DANGER, FILLED, QUIET } from '../core/hand'
import { OWNER, type OwnerNote } from '../core/meeting'
import { SPACES_TAB } from '../core/spaces'
import type { KnowledgeRow } from '../core/types'
import { itemsQuery, rowsOf, useServices } from '../services'
import { GreetingName } from './DesktopWelcome'
import { Evidence, PortraitReview } from './PortraitReview'
import { FIELD } from './RowEdit'
import { useMeeting, useNoteChange } from './useNotes'

const action = 'min-h-10 cursor-pointer rounded-full px-3 text-row font-semibold text-ink-muted hover:bg-tint hover:text-ink disabled:opacity-50'
const receipt = 'min-h-8 cursor-pointer rounded-full text-meta font-medium text-ink-muted hover:text-ink hover:underline underline-offset-4'
const labels = {
  name: 'Preferred name', interest: 'Interest', routine: 'Routine', project: 'Project',
  preference: 'Preference', fact: 'About me', tomorrow: 'Tomorrow',
}

function Undo({ note }: { note: OwnerNote }) {
  const change = useNoteChange(note)
  return <>
    <button className={receipt} disabled={change.isPending} onClick={() => change.mutate({ action: 'undo' })}>Undo</button>
    {change.problem && <span role="alert">{change.problem}</span>}
  </>
}

/** Only an explicit press opens Knowledge. No progress steps or modal interruptions. */
export function NoteReceipt({ notes, review }: {
  notes: OwnerNote[]
  review: (opener: HTMLElement, tomorrow: boolean) => void
}) {
  if (!notes.length) return null
  const owner = notes.filter(note => note.kind !== 'tomorrow')
  const pending = owner.filter(note => note.state === 'pending')
  const saved = owner.filter(note => note.state === 'saved')
  const tomorrow = notes.find(note => note.kind === 'tomorrow')
  // One link per purpose, even if a single reply produced several suggestions.
  // A single direct save can be undone here. Multiple saves have individual Undo
  // controls in the Island so the person can see what each one will remove.
  const line = pending.length
    ? 'Review ' + pending.length + (pending.length === 1 ? ' note' : ' notes')
    : saved.length > 1 ? saved.length + ' notes saved' : saved[0]?.kind === 'name' ? 'Name saved' : 'Note saved'
  return (
    <div className="-mt-2 flex flex-wrap items-center gap-x-4 text-meta text-ink-muted" aria-live="polite">
      {owner.length > 0 && <span className="inline-flex items-center gap-2.5">
        <button className={receipt} onClick={e => review(e.currentTarget, false)}>{line}</button>
        {saved.length === 1 && saved[0].undoable && <>
          {pending.length > 0 && <span>{saved[0].kind === 'name' ? 'Name saved' : 'Note saved'}</span>}
          <Undo note={saved[0]} />
        </>}
      </span>}
      {tomorrow && <button className={receipt} onClick={e => review(e.currentTarget, true)}>{tomorrow.day_label ?? 'Tomorrow'} · Review</button>}
    </div>
  )
}

function SpacePicker({ note, onLink, busy }: { note: OwnerNote; onLink: (id: string) => void; busy: boolean }) {
  const { api } = useServices()
  const spaces = useInfiniteQuery(itemsQuery(api, 'knowledge', { tab: SPACES_TAB }))
  const rows = rowsOf<KnowledgeRow>(spaces.data).filter(row => row.kind === 'space' && !row.archived)
  return (
    <div role="group" aria-label="Choose a Space" className="flex flex-wrap items-center gap-1 text-row">
      {spaces.isPending && <p>Loading Spaces…</p>}
      {spaces.isError && <button className={action} onClick={() => void spaces.refetch()}>Try again</button>}
      {spaces.isSuccess && !rows.length && <p>Create a Space in Knowledge first.</p>}
      {rows.map(row => {
        const linked = note.spaces?.includes(row.ref.id)
        return <button key={row.ref.id} disabled={busy || linked} className={QUIET} onClick={() => onLink(row.ref.id)}>
          {row.title}{linked ? ' · Linked' : ''}
        </button>
      })}
      {spaces.hasNextPage && <button className={action} disabled={spaces.isFetchingNextPage}
        onClick={() => void spaces.fetchNextPage()}>More Spaces</button>}
    </div>
  )
}

function NoteRow({ note, review = false }: { note: OwnerNote; review?: boolean }) {
  const [mode, setMode] = useState<'view' | 'edit' | 'forget' | 'link'>('view')
  const [text, setText] = useState(note.text)
  const change = useNoteChange(note)
  const pending = note.state === 'pending'
  const dated = note.kind === 'tomorrow'
  const busy = change.isPending
  const label = note.day_label ?? labels[note.kind]
  const date = note.day && ['Tomorrow', 'Today'].includes(label)
    ? new Date(note.day + 'T12:00:00').toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })
    : null
  function cancel() {
    change.reset()
    setMode('view')
    setText(note.text)
  }
  return (
    <article aria-label={label} className="flex flex-col gap-2 border-t border-rule py-3.5">
      <h4 className="text-meta font-semibold text-ink-muted">
        {label}{date && ' · ' + date}{review && (pending ? ' · For review' : ' · Saved')}
      </h4>
      {mode === 'edit' ? (
        <form className="flex flex-col gap-2" onSubmit={e => {
          e.preventDefault()
          change.mutate({ action: pending ? 'save' : 'edit', text: text.trim() }, { onSuccess: cancel })
        }}>
          {dated && <p className="text-row text-ink-muted">Your edit replaces the original suggestion and its details.</p>}
          <textarea aria-label={'Edit ' + label.toLowerCase()} className={FIELD} value={text} readOnly={busy}
            rows={note.kind === 'name' ? 1 : 3} maxLength={note.kind === 'name' ? 40 : dated ? 180 : 240}
            onChange={e => setText(e.target.value)} />
          <div className="flex items-center gap-2">
            <button type="submit" className={FILLED} disabled={busy || !text.trim() || (!pending && text.trim() === note.text)}>Save</button>
            <button type="button" className={action} disabled={busy} onClick={cancel}>Cancel</button>
          </div>
        </form>
      ) : <p className="text-message wrap-anywhere">{note.text}</p>}
      {note.spaces && note.spaces.length > 0 && (
        <p className="text-meta text-ink-muted">Linked to {note.spaces.length} {note.spaces.length === 1 ? 'Space' : 'Spaces'}</p>
      )}
      {note.detail && <p className="text-row whitespace-pre-line">{note.detail}</p>}
      {review && note.previous && <p className="text-row wrap-anywhere text-ink-muted">Currently saved · {note.previous}</p>}
      {review && !note.evidence?.length && note.source && note.source !== note.text &&
        <blockquote className="text-row wrap-anywhere text-ink-muted">“{note.source}”</blockquote>}
      {mode === 'link' && <SpacePicker note={note} busy={busy}
        onLink={space_id => change.mutate({ action: 'link', space_id }, { onSuccess: cancel })} />}
      {mode !== 'edit' && <div className="flex flex-wrap items-center gap-1">
        {mode === 'view' ? <>
          {!!note.evidence?.length && <Evidence passages={note.evidence} previous={note.previous ?? undefined} />}
          {pending && <button className={FILLED} disabled={busy} onClick={() => change.mutate({ action: 'save' })}>Save</button>}
          <button className={action} disabled={busy} onClick={() => setMode('edit')}>Edit</button>
          {pending
            ? <button className={action} disabled={busy} onClick={() => change.mutate({ action: 'dismiss' })}>Dismiss</button>
            : <>
              {note.memory_id && <button className={action} disabled={busy} onClick={() => setMode('link')}>Link to Space</button>}
              {note.undoable && <button className={action} disabled={busy} onClick={() => change.mutate({ action: 'undo' })}>Undo</button>}
              <button className={action} disabled={busy} onClick={() => setMode('forget')}>{dated ? 'Dismiss' : 'Forget'}</button>
            </>}
        </> : <>
          {mode === 'forget' && <button className={DANGER} disabled={busy}
            onClick={() => change.mutate({ action: 'forget' })}>{dated ? 'Dismiss suggestion' : 'Forget this note'}</button>}
          <button className={action} disabled={busy} onClick={cancel}>Cancel</button>
        </>}
      </div>}
      {change.problem && <p role="alert" className="text-row text-ink-muted">{change.problem}</p>}
    </article>
  )
}

function noteRow(note: OwnerNote, review = false) {
  return <NoteRow key={note.id + '/' + note.revision} note={note} review={review} />
}

export function AboutMe({ threadId, review, start, done }: {
  threadId: string | null; review?: Look['review']; start: () => void; done: () => void
}) {
  const { api } = useServices()
  const meeting = useMeeting(threadId)
  const owner = useQuery({ queryKey: OWNER, queryFn: api.owner, enabled: !review, gcTime: 0, retry: 1 })
  const notes = (owner.data?.notes ?? []).filter(note => note.kind !== 'name' && note.kind !== 'tomorrow')
  const fromChat = (meeting.data?.notes ?? []).filter(note =>
    review ? (!note.turn_id || note.turn_id === review.turnId) && (note.kind === 'tomorrow') === review.tomorrow
      : note.state === 'pending' || note.kind === 'tomorrow')
  const failed = (threadId && meeting.isError) || (!review && owner.isError)
  return (
    <section aria-label={review ? 'Review notes' : 'About me'} className="flex flex-col gap-3 px-5 pb-5 @max-[32rem]:px-3.5">
      {failed && <div role="alert" className="text-row">Couldn’t load your notes.
        <button className={action} onClick={() => {
          if (threadId) void meeting.refetch()
          if (!review) void owner.refetch()
        }}>Try again</button>
      </div>}
      {!review && <>
        <GreetingName />
        {owner.data?.rebuild && <div className="flex flex-wrap items-center gap-2">
          <PortraitReview className={QUIET} />
        </div>}
        {!!owner.data?.suggestions?.length && <div>
          <h3 className="font-display text-panel-title">From your introduction</h3>
          <p className="mb-2 text-row text-ink-muted">Choose what to remember. These suggestions haven’t been saved to your profile.</p>
          {owner.data.suggestions.map(note => noteRow(note, true))}
        </div>}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-display text-panel-title">Saved notes</h3>
          <button type="button" className={QUIET} onClick={start}>Get to know me</button>
        </div>
        {!failed && !notes.length && <p className="text-row text-ink-muted">
          {owner.isPending ? 'Loading notes…' : 'Interests, projects and preferences you save will appear here.'}
        </p>}
        <div>{notes.map(note => noteRow(note))}</div>
      </>}
      {(review || fromChat.length > 0) && (
        <div>
          <div className="mb-1 flex items-center justify-between gap-2">
            <h3 className="font-display text-panel-title">{review?.tomorrow ? 'Follow-up' : 'From this chat'}</h3>
            {review && <button className={action} onClick={done}>Done</button>}
          </div>
          {fromChat.some(note => note.state === 'pending') && (
            <p className="mb-3 text-row text-ink-muted">Unsaved notes disappear when you quit Splash.</p>
          )}
          {review && !failed && !fromChat.length && <p role="status" className="text-row text-ink-muted">
            {meeting.isPending ? 'Loading notes…' : 'Nothing left to review.'}
          </p>}
          {fromChat.map(note => noteRow(note, true))}
        </div>
      )}
    </section>
  )
}
