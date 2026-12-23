import { useState } from 'react'
import { useMatch } from 'react-router'
import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import type { VoiceAbility } from '../core/api'
import { mayListen } from '../core/capture'
import { DANGER, FILLED, QUIET } from '../core/hand'
import { shortDate } from '../core/knowledge'
import { HEADINGS, OWNER, type OwnerNote } from '../core/meeting'
import { SPACES_TAB } from '../core/spaces'
import type { KnowledgeRow } from '../core/types'
import { NEW_CHAT } from '../core/looks'
import { itemsQuery, rowsOf, useServices, useShell, type Opening } from '../services'
import { GreetingName } from './DesktopWelcome'
import { FIELD } from './RowEdit'
import { TalkOrType } from './TalkOrType'
import { useDesktopProfile } from './useDesktopProfile'
import { useBeginMeeting } from './useMeeting'
import { useNoteChange } from './useNotes'

const action = 'min-h-10 cursor-pointer rounded-full px-3 text-row font-semibold text-ink-muted hover:bg-tint hover:text-ink disabled:opacity-50'
const labels = { ...HEADINGS, name: 'Preferred name' }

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

function NoteRow({ note }: { note: OwnerNote }) {
  const [mode, setMode] = useState<'view' | 'edit' | 'forget' | 'link'>('view')
  const [text, setText] = useState(note.text)
  const change = useNoteChange(note)
  const busy = change.isPending
  const label = labels[note.kind]
  function cancel() {
    change.reset()
    setMode('view')
    setText(note.text)
  }
  return (
    <article aria-label={label} className="flex flex-col gap-2 border-t border-rule py-3.5">
      <div className="flex items-baseline justify-between gap-4 text-meta text-ink-muted">
        <h4 className="font-semibold">{label}</h4>
        {note.observed_at && (
          <time dateTime={note.observed_at} className="shrink-0 tabular-nums">{shortDate(note.observed_at, new Date())}</time>
        )}
      </div>
      {mode === 'edit' ? (
        <form className="flex flex-col gap-2" onSubmit={e => {
          e.preventDefault()
          change.mutate({ action: 'edit', text: text.trim() }, { onSuccess: cancel })
        }}>
          <textarea aria-label={'Edit ' + label.toLowerCase()} className={FIELD} value={text} readOnly={busy}
            rows={note.kind === 'name' ? 1 : 3} maxLength={note.kind === 'name' ? 40 : 240}
            onChange={e => setText(e.target.value)} />
          <div className="flex items-center gap-2">
            <button type="submit" className={FILLED} disabled={busy || !text.trim() || text.trim() === note.text}>Save</button>
            <button type="button" className={action} disabled={busy} onClick={cancel}>Cancel</button>
          </div>
        </form>
      ) : <p className="text-message wrap-anywhere">{note.text}</p>}
      {note.spaces && note.spaces.length > 0 && (
        <p className="text-meta text-ink-muted">Linked to {note.spaces.length} {note.spaces.length === 1 ? 'Space' : 'Spaces'}</p>
      )}
      {mode === 'link' && <SpacePicker note={note} busy={busy}
        onLink={space_id => change.mutate({ action: 'link', space_id }, { onSuccess: cancel })} />}
      {mode !== 'edit' && <div className="flex flex-wrap items-center gap-1">
        {mode === 'view' ? <>
          <button className={action} disabled={busy} onClick={() => setMode('edit')}>Edit</button>
          {note.memory_id && <button className={action} disabled={busy} onClick={() => setMode('link')}>Link to Space</button>}
          <button className={action} disabled={busy} onClick={() => setMode('forget')}>Forget</button>
        </> : <>
          {mode === 'forget' && <button className={DANGER} disabled={busy}
            onClick={() => change.mutate({ action: 'forget' })}>Forget this note</button>}
          <button className={action} disabled={busy} onClick={cancel}>Cancel</button>
        </>}
      </div>}
      {change.problem && <p role="alert" className="text-row text-ink-muted">{change.problem}</p>}
    </article>
  )
}

/** The first meeting for somebody who has not had it: its chat takes the place of this one. */
function GetToKnow() {
  const { voice, looks } = useServices()
  const begin = useBeginMeeting()
  const shell = useShell()
  const here = useMatch('/c/:threadId')?.params.threadId ?? NEW_CHAT
  const [busy, setBusy] = useState(false)

  async function start(by: () => Opening['by'] | Promise<Opening['by']>) {
    setBusy(true)
    if (await begin(shell.setOpening, await by())) looks.set(here, null)
    setBusy(false)
  }

  function talk(ability: VoiceAbility) {
    voice.preparePlayback(ability.sample_rate) // the press wakes the sound for the first line
    // Its chat opens the microphone: this one's message box would take it with it as it goes.
    void start(async () => (await mayListen() ? 'talk' : 'type'))
  }

  return (
    <section aria-labelledby="get-to-know" className="flex flex-col gap-2">
      <h3 id="get-to-know" className="font-display text-panel-title">Get to know me</h3>
      <TalkOrType busy={busy} onTalk={talk} onType={() => void start(() => 'type')} />
    </section>
  )
}

export function AboutMe() {
  const { api } = useServices()
  const profile = useDesktopProfile()
  const owner = useQuery({ queryKey: OWNER, queryFn: api.owner, gcTime: 0, retry: 1 })
  const notes = (owner.data?.notes ?? []).filter(note => note.kind !== 'name')
  return (
    <section aria-label="About me" className="flex flex-col gap-3 px-5 pb-5 @max-[32rem]:px-3.5">
      {owner.isError && <div role="alert" className="text-row">Couldn’t load your notes.
        <button className={action} onClick={() => void owner.refetch()}>Try again</button>
      </div>}
      <GreetingName />
      {profile?.meeting.state === 'skipped' && <GetToKnow />}
      <h3 className="font-display text-panel-title">Saved notes</h3>
      {!owner.isError && !notes.length && <p className="text-row text-ink-muted">
        {owner.isPending ? 'Loading notes…' : 'What you tell Splash and choose to keep will appear here.'}
      </p>}
      <div>{notes.map(note => <NoteRow key={note.id + '/' + note.revision} note={note} />)}</div>
    </section>
  )
}
