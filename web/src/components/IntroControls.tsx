import { Dialog } from '@base-ui/react/dialog'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { FILLED, QUIET } from '../core/hand'
import { handsFree } from '../core/handsfree'
import { MEETING, type Draft, type IntroField, type Meeting, type ReviewTime } from '../core/meeting'
import { useServices } from '../services'
import { PortraitReview } from './PortraitReview'
import { ReviewTimePicker } from './ReviewTimePicker'
import { refreshOwner } from './useNotes'

const labels = { name: 'What to call you', project: 'Your focus', routine: 'Your day', preference: 'How to help' }
const action = 'min-h-9 cursor-pointer rounded-full px-3 font-medium hover:bg-tint hover:text-ink disabled:opacity-50'
interface ReviewProps {
  threadId: string
  busy: boolean
  setup?: boolean
}

export function ReviewIntro({ guide, threadId, busy, setup }: ReviewProps & { guide: Draft }) {
  const { voice } = useServices()
  if (guide.synthesis) return <PortraitReview
    intro={{ threadId, revision: guide.revision, setup }}
    busy={busy}
    className={setup ? FILLED : guide.next ? action : QUIET}
  />
  return <Dialog.Root onOpenChange={open => {
    if (open) {
      handsFree.stop()
      voice.stopSpeaking()
    }
  }}>
    <Dialog.Trigger className={setup ? FILLED : guide.next ? action : QUIET} disabled={busy}>
      {guide.notes.length ? 'Review and finish' : 'Finish introduction'}
    </Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Backdrop className="fixed z-40 inset-0 bg-ink/15" />
      <Dialog.Popup className="fixed z-40 top-1/2 left-1/2 max-h-[calc(100dvh-2rem)] w-[min(28rem,100%-2rem)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-panel border border-rule bg-bone p-5 text-ink shadow-sm min-[40em]:p-7">
        <CheckDetails key={guide.revision} draft={guide} threadId={threadId} busy={busy} setup={setup} />
      </Dialog.Popup>
    </Dialog.Portal>
  </Dialog.Root>
}

function CheckDetails({ draft, threadId, busy, setup }: ReviewProps & { draft: Draft }) {
  const navigate = useNavigate()
  const { api } = useServices()
  const client = useQueryClient()
  const [selected, choose] = useState<IntroField[]>(draft.notes.map(note => note.kind))
  const [mode, setMode] = useState<ReviewTime>('skip')
  const save = useMutation({
    mutationFn: () => api.finishMeeting(threadId, { revision: draft.revision, selected, mode }),
    networkMode: 'always',
    onSuccess() {
      if (setup) void navigate('/today', { replace: true })
    },
    onSettled: () => Promise.all([refreshOwner(client), client.invalidateQueries({ queryKey: [...MEETING, threadId] })]),
  })
  return <>
    <Dialog.Title className="font-display text-panel-title">What should I remember?</Dialog.Title>
    <Dialog.Description className="mt-2 text-row text-ink-muted">
      {draft.notes.length ? 'I can use these right away. You can change them in Knowledge → About me.' : 'There’s nothing to save yet. You can always tell me more later.'}
    </Dialog.Description>
    <fieldset disabled={save.isPending} className="mt-4 flex min-w-0 flex-col">
      {draft.notes.map(({ kind, text }) => (
        <label key={kind} className="flex cursor-pointer items-center gap-3 border-b border-rule py-2.5">
          <input type="checkbox" className="size-4 shrink-0 accent-ink" checked={selected.includes(kind)}
            onChange={e => choose(e.target.checked ? [...selected, kind] : selected.filter(k => k !== kind))} />
          <span className="min-w-0">
            <span className="block text-meta text-ink-muted">{labels[kind]}</span>
            <span className="text-row wrap-anywhere">{text}</span>
          </span>
        </label>
      ))}
    </fieldset>
    <ReviewTimePicker mode={mode} setMode={setMode} busy={save.isPending} />
    {save.isError && <p role="alert" className="mb-2 text-row">Couldn’t finish. Check the selected details and try again.</p>}
    <div className="mt-3 flex items-center justify-end gap-2">
      <Dialog.Close disabled={save.isPending} className={action + ' text-row text-ink-muted'}>{setup ? 'Go back' : 'Keep chatting'}</Dialog.Close>
      <button type="button" className={FILLED} disabled={busy || save.isPending} onClick={() => save.mutate()}>
        {save.isPending ? 'Finishing…' : selected.length ? 'Save and finish' : 'Finish'}
      </button>
    </div>
  </>
}

export function IntroControls({ meeting, threadId, busy, resume, about }: {
  meeting: Meeting; threadId: string; busy: boolean; resume: () => void; about: (opener: HTMLElement) => void
}) {
  const navigate = useNavigate()
  const { api } = useServices()
  const client = useQueryClient()
  const { guide, reflection } = meeting
  const review = useMutation({
    mutationFn: (mode: ReviewTime) => api.reviewMeeting(threadId, mode),
    networkMode: 'always',
    onSettled: () => client.invalidateQueries({ queryKey: [...MEETING, threadId] }),
  })
  const queued = reflection?.state === 'queued'
  const failed = reflection?.state === 'failed'
  const running = reflection?.state === 'running'
  const count = reflection?.count ?? 0
  return <div className="mb-1 flex flex-wrap items-center justify-center gap-x-2 text-meta text-ink-muted">
    {guide?.state === 'active' ? <>
      {!guide.waiting && guide.next && <button type="button" disabled={busy} className={action} onClick={resume}>Continue introduction</button>}
      <ReviewIntro guide={guide} threadId={threadId} busy={busy} />
      <button type="button" className={action} onClick={() => navigate('/today')}>Finish later</button>
    </> : <>
      <span role="status">{running ? 'Looking for more details…' : queued
        ? reflection.mode === 'overnight' ? 'Review scheduled for 3 am' : 'Review starts when idle'
        : failed ? 'Review paused' : guide?.state === 'declined' ? 'Note taking off'
        : reflection?.state === 'ready' && !count ? 'Review complete' : 'Introduction complete'}</span>
      {(failed || (queued && reflection.mode === 'overnight')) &&
        <button className={action} disabled={review.isPending} onClick={() => review.mutate('now')}>Review now</button>}
      {(failed || queued || running) &&
        <button className={action} disabled={review.isPending} onClick={() => review.mutate('skip')}>Cancel review</button>}
      {review.isError && <span role="alert">Couldn’t change review time. Try again.</span>}
      <button className={action} onClick={e => about(e.currentTarget)}>{count ? `Review ${count} more` : 'About me'}</button>
      <button className={action} onClick={() => navigate('/today')}>Back to Today</button>
    </>}
  </div>
}
