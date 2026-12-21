import { Dialog } from '@base-ui/react/dialog'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { ApiError } from '../core/api'
import { FILLED } from '../core/hand'
import { handsFree } from '../core/handsfree'
import { MEETING, type Portrait, type PortraitChoice, type PortraitIdea, type ReviewTime } from '../core/meeting'
import { useServices } from '../services'
import { ItemIcon } from './Icons'
import { ReviewTimePicker } from './ReviewTimePicker'
import { FIELD } from './RowEdit'
import { refreshOwner } from './useNotes'

const labels = {
  name: 'What to call you', project: 'Your focus', interest: 'Interest',
  routine: 'Your day', preference: 'How to help', fact: 'About you',
}
const quiet = 'inline-flex min-h-9 cursor-pointer items-center rounded-full px-2 text-meta font-semibold text-ink-muted hover:bg-tint hover:text-ink disabled:opacity-50'
const check = 'size-4 shrink-0 cursor-pointer accent-ink disabled:cursor-default'
const footer = 'flex shrink-0 flex-wrap items-center justify-end gap-2 border-t border-rule px-5 py-4 sm:px-7'
const scroll = 'min-h-0 overflow-y-auto overscroll-contain px-5 pb-5 sm:px-7'

type Intro = { threadId: string; revision: number; setup?: boolean }
type Selection = { choice: PortraitChoice; mode: ReviewTime }

/** A preview lives only while this dialog is open. Preparing it never saves anything. */
export function PortraitReview({ intro, busy, className }: { intro?: Intro; busy?: boolean; className: string }) {
  const { api, voice } = useServices()
  const navigate = useNavigate()
  const client = useQueryClient()
  const [open, setOpen] = useState(false)
  const [saved, setSaved] = useState(false)
  const request = useRef<AbortController | null>(null)
  useEffect(() => () => request.current?.abort(), [])
  const preview = useMutation({
    gcTime: 0,
    networkMode: 'always',
    mutationFn: (signal: AbortSignal) => api.previewPortrait(intro, signal),
  })
  const save = useMutation({
    gcTime: 0,
    networkMode: 'always',
    mutationFn: async ({ choice, mode }: Selection) => {
      if (intro) {
        await api.finishMeeting(intro.threadId, { revision: intro.revision, selected: [], mode, portrait: choice })
      } else {
        await api.applyPortrait(choice)
      }
    },
    async onSuccess() {
      if (intro?.setup) void navigate('/today', { replace: true })
      await Promise.all([refreshOwner(client), client.invalidateQueries({ queryKey: MEETING })])
      setOpen(false)
      setSaved(true)
      save.reset()
      preview.reset()
    },
  })
  function prepare() {
    save.reset()
    setSaved(false)
    request.current?.abort()
    request.current = new AbortController()
    preview.mutate(request.current.signal)
  }
  function toggle(next: boolean) {
    if (save.isPending) return
    if (next) {
      handsFree.stop()
      voice.stopSpeaking()
      prepare()
    } else {
      request.current?.abort()
      preview.reset()
      save.reset()
    }
    setOpen(next)
  }
  const error = preview.error ?? save.error
  const status = error instanceof ApiError ? error.status : null
  const stale = status === 409 || status === 404
  const data = preview.data
  return <>
    <Dialog.Root open={open} onOpenChange={toggle}>
      <Dialog.Trigger className={className} disabled={busy}>
        {intro ? 'Review and finish' : 'Rebuild my understanding'}
      </Dialog.Trigger>
      <Dialog.Portal data-island-dialog="">
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-ink/15" />
        <Dialog.Popup className="fixed top-1/2 left-1/2 z-40 flex max-h-[calc(100dvh-2rem)] w-[min(34rem,100%-2rem)] -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-panel border border-rule bg-bone text-ink shadow-sm">
          <header className="px-5 pt-5 pb-4 sm:px-7 sm:pt-7">
            <Dialog.Title className="font-display text-wordmark">
              {data?.ideas.length && !stale ? 'Here’s what I understood' : intro ? 'Your introduction' : 'Rebuild my understanding'}
            </Dialog.Title>
            <Dialog.Description className="mt-1.5 text-row text-ink-muted">
              {data?.ideas.length && !stale
                ? intro ? 'Edit or uncheck any detail before I remember it.' : 'Choose the changes you want. Everything else stays as it is.'
                : data && !stale ? 'Your saved details haven’t changed.'
                : intro ? 'I’ll look at your answers together on this Mac.'
                  : 'I’ll compare your saved details with your latest introduction on this Mac. You decide what changes.'}
            </Dialog.Description>
          </header>
          {data && !stale
            ? <PortraitEditor key={data.token} data={data} introduction={!!intro} saving={save.isPending}
                busy={busy} retry={prepare} save={save.mutate}
                problem={!save.isError ? null : status === 422
                  ? 'Check the wording and Space names, then try again.' : 'Couldn’t save changes. Try again.'} />
            : <>
              <div className={scroll}>
                {error ? <p className="text-row" role="alert">{stale
                  ? 'Your details changed. Review the latest version before saving.'
                  : 'I couldn’t prepare a review. Your saved details haven’t changed.'}</p>
                  : <p role="status" className="text-row font-medium">Putting your answers together…</p>}
              </div>
              <div className={footer}>
                <Dialog.Close className={quiet}>Cancel</Dialog.Close>
                {error && <button className={FILLED} type="button" onClick={() => {
                  if (intro && stale) {
                    toggle(false)
                    void client.invalidateQueries({ queryKey: [...MEETING, intro.threadId] })
                  } else prepare()
                }}>{intro && stale ? 'Back to introduction' : 'Try again'}</button>}
              </div>
            </>}
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
    {!intro && saved && <span className="text-meta text-ink-muted" role="status">Changes saved</span>}
  </>
}

export function Evidence({ passages, previous }: { passages: string[]; previous?: string }) {
  const [open, setOpen] = useState(false)
  if (!passages.length) return null
  return <>
    <button className={quiet} type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? 'Hide source' : 'Why?'}
    </button>
    {open && <div className="mb-2 flex w-full flex-col gap-1.5 rounded-row bg-tint px-3.5 py-3 text-row wrap-anywhere">
      {previous && passages.includes(previous) && <>
        <p className="text-meta font-semibold text-ink-muted">From your saved details</p>
        <blockquote>“{previous}”</blockquote>
      </>}
      {passages.some(words => words !== previous) && <>
        <p className="text-meta font-semibold text-ink-muted">From your introduction</p>
        {passages.filter(words => words !== previous).map((words, index) => <blockquote key={index}>“{words}”</blockquote>)}
      </>}
    </div>}
  </>
}

function PortraitEditor({ data, introduction, saving, busy, retry, save, problem }: {
  data: Portrait
  introduction: boolean
  saving: boolean
  busy?: boolean
  retry: () => void
  save: (selection: Selection) => void
  problem: string | null
}) {
  const [mode, setMode] = useState<ReviewTime>('skip')
  const [ideas, setIdeas] = useState(() => data.ideas.map(idea => ({ ...idea, keep: true })))
  const [spaces, setSpaces] = useState(() => data.spaces.map(space => ({ ...space, keep: false })))
  const chosen = ideas.filter(idea => idea.keep)
  const linked = (ids: string[]) => chosen.filter(idea => ids.includes(idea.id))
  const picked = spaces.filter(space => space.keep && linked(space.ideas).length)
  const empty = !ideas.length
  const valid = chosen.every(i => i.text.trim()) && picked.every(s => s.name.trim())
  function change(id: string, patch: { text?: string; keep?: boolean }) {
    const next = ideas.map(i => i.id === id ? { ...i, ...patch } : i)
    setIdeas(next)
    // A Space requires explicit consent for the actual set of linked details.
    if (patch.keep !== undefined) setSpaces(spaces.map(s => s.ideas.includes(id) ? { ...s, keep: false } : s))
  }
  function apply() {
    save({ mode, choice: {
      token: data.token,
      ideas: chosen.map(({ id, text }) => ({ id, text: text.trim() })),
      spaces: picked.map(({ id, name }) => ({ id, name: name.trim() })),
    } })
  }
  return <>
    <div className={scroll}>
      {data.limited && <div className="mb-2 rounded-row bg-tint px-3.5 py-2 text-row" role="status">
        I could only verify part of this conversation. <button disabled={saving} type="button"
          className="cursor-pointer font-medium underline underline-offset-2" onClick={retry}>Try again</button>
      </div>}
      {empty && !data.limited && <p className="text-row" role="status">
        {introduction ? 'Nothing to save yet. You can tell me more later.' : 'I didn’t find any changes to suggest.'}
      </p>}
      <fieldset disabled={saving} className="min-w-0">
        <legend className="sr-only">Details to remember</legend>
        {ideas.map(idea => <Idea key={idea.id} idea={idea} change={change} />)}
      </fieldset>
      {spaces.length > 0 && <fieldset disabled={saving} className="mt-5 min-w-0">
        <legend className="flex items-center gap-2 text-message font-semibold"><ItemIcon kind="space" />Spaces</legend>
        {spaces.map(space => {
          const attached = linked(space.ideas)
          const update = (patch: { keep?: boolean; name?: string }) =>
            setSpaces(spaces.map(s => s.id === space.id ? { ...s, ...patch } : s))
          return <div key={space.id} className="mt-2 rounded-card bg-tint px-3.5 py-3 text-row">
            <label className="flex cursor-pointer items-start gap-3 font-medium wrap-anywhere">
              <input type="checkbox" className={check + ' mt-0.5'} checked={space.keep}
                disabled={!attached.length} onChange={event => update({ keep: event.target.checked })} />
              {space.existing ? 'Link to' : 'Create'} “{space.name}”
            </label>
            <div className="ms-7 mt-1">
              {space.keep && !space.existing && <input aria-label={'Space name for ' + data.spaces.find(s => s.id === space.id)?.name}
                className={FIELD + ' my-2'} type="text" maxLength={60} value={space.name}
                aria-invalid={!space.name.trim()} onChange={event => update({ name: event.target.value })} />}
              {space.description && <p className="wrap-anywhere text-ink-muted">{space.description}</p>}
              {attached.length ? <details className="mt-1.5">
                <summary className="cursor-pointer text-meta font-medium">
                  {attached.length} {attached.length === 1 ? 'detail' : 'details'} to link
                </summary>
                <ul className="ms-4 mt-1.5 list-disc space-y-1 wrap-anywhere text-ink-muted">
                  {attached.map(idea => <li key={idea.id}>{idea.text}</li>)}
                </ul>
              </details> : <p className="mt-1 text-meta text-ink-muted">Select a related detail to link it.</p>}
            </div>
          </div>
        })}
      </fieldset>}
      {introduction && <ReviewTimePicker mode={mode} setMode={setMode} busy={saving} />}
    </div>
    {problem && <p role="alert" className="px-5 pb-2 text-row sm:px-7">{problem}</p>}
    <div className={footer}>
      <Dialog.Close disabled={saving} className={quiet + ' text-row'}>{introduction ? 'Go back' : empty ? 'Done' : 'Cancel'}</Dialog.Close>
      {(introduction || !empty) && <button type="button" className={FILLED + ' disabled:opacity-50'}
        disabled={saving || busy || !valid || (!introduction && !chosen.length)} onClick={apply}>
        {saving ? 'Saving…' : introduction ? chosen.length ? 'Save and finish' : 'Finish' : 'Apply changes'}
      </button>}
    </div>
  </>
}

function Idea({ idea, change }: {
  idea: PortraitIdea & { keep: boolean }
  change: (id: string, patch: { text?: string; keep?: boolean }) => void
}) {
  const [editing, edit] = useState(false)
  const label = labels[idea.kind]
  return <div className="flex gap-3 border-b border-rule py-2.5">
    <input aria-label={'Remember ' + idea.text} className={check + ' mt-2.5'} type="checkbox"
      checked={idea.keep} onChange={event => change(idea.id, { keep: event.target.checked })} />
    <div className="min-w-0 flex-1">
      <div className="flex flex-wrap items-center gap-x-1">
        <span className="me-auto text-meta font-semibold text-ink-muted">{label}</span>
        <button type="button" className={quiet} disabled={!idea.keep || (editing && !idea.text.trim())}
          onClick={() => edit(!editing)}>{editing ? 'Done' : 'Edit'}</button>
        <Evidence passages={idea.evidence} previous={idea.previous} />
      </div>
      {editing && idea.keep ?
        <textarea aria-label={'Edit ' + label.toLowerCase()} autoFocus className={FIELD + ' resize-y'}
          maxLength={idea.kind === 'name' ? 40 : 240} rows={idea.kind === 'name' ? 1 : 3}
          value={idea.text} aria-invalid={!idea.text.trim()} onChange={e => change(idea.id, { text: e.target.value })} />
        : <p className={'pb-1 text-message wrap-anywhere ' + (!idea.keep ? 'text-ink-muted' : '')}>{idea.text}</p>}
      {idea.previous && idea.previous !== idea.text && <p className="mt-1 text-row wrap-anywhere text-ink-muted">
        <span className="font-medium">Currently saved</span> · {idea.previous}
      </p>}
    </div>
  </div>
}
