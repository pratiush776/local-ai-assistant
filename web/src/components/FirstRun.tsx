import { useEffect, useRef, useSyncExternalStore } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { FILLED } from '../core/hand'
import { handsFree } from '../core/handsfree'
import { MEETING } from '../core/meeting'
import { threadQuery, useLiveTurn, useReplyVoice, useServices, useVoiceFollowsFeatures } from '../services'
import { Composer, MESSAGE_FIELD_ID } from './Composer'
import { ReviewIntro } from './IntroControls'
import { SplashFace } from './Splash'
import { refreshOwner } from './useNotes'

const steps = ['name', 'project', 'routine', 'preference'] as const
const hints = {
  name: 'A nickname is fine. You’ll choose what I remember at the end.',
  project: 'It could be work, school, a hobby or something on your mind.',
  routine: 'A rough idea is plenty. Even “my days vary” helps.',
  preference: 'For example, I can get straight to the point or talk things through.',
}

/** A single conversation owns the window. No shell, app shortcuts or alternate composers. */
export function FirstRun({ threadId }: { threadId: string }) {
  const { api, live, voice } = useServices()
  const client = useQueryClient()
  const navigate = useNavigate()
  const face = useRef<HTMLSpanElement>(null)
  const showVoiceDock = useSyncExternalStore(handsFree.subscribe, handsFree.current) !== 'off'
  useVoiceFollowsFeatures()
  const replyVoice = useReplyVoice()
  const history = useQuery(threadQuery(api, threadId))
  const thread = history.data
  const entry = useLiveTurn(threadId)
  const goesOn = !!entry && entry.goesOn !== null
  const running = entry ? !entry.turn.ended && !goesOn : !!thread?.running
  // The draft advances before generation. Publish the new step only after the
  // final question is available. LiveTurns invalidates this query on completion.
  const meeting = useQuery({
    queryKey: [...MEETING, threadId],
    queryFn: () => api.meeting(threadId),
    enabled: !!thread && !running,
    staleTime: Infinity,
    gcTime: 0,
    retry: 1,
  })
  const guide = meeting.data?.guide
  const draft = guide?.state === 'active' ? guide : null
  const declined = guide?.state === 'declined'
  const step = draft?.next
  const ready = !!thread && !!guide
  const finish = useMutation({
    mutationFn: () => api.finishMeeting(threadId, { revision: 0, selected: [], mode: 'skip' }),
    networkMode: 'always',
    onSuccess() { void navigate('/today', { replace: true }) },
    onSettled: () => refreshOwner(client),
  })

  useEffect(() => {
    voice.enter(threadId)
    return () => voice.leave(threadId, true)
  }, [voice, threadId])
  useEffect(() => {
    if (!thread?.running || live.get(threadId)) return
    const last = thread.turns.at(-1)
    live.join(threadId, last ?? { user: '', user_attachments: [], parts: [], jobs: [], steps: [] },
      Math.max(thread.turns.length - 1, 0))
  }, [thread, threadId, live])
  useEffect(() => {
    if (ready) document.getElementById(MESSAGE_FIELD_ID)?.focus()
  }, [ready])

  if (!ready || guide.state === 'finished') {
    const failed = history.isError || meeting.isError || (meeting.data && !guide) || guide?.state === 'finished'
    return <main className="grid h-full place-content-center gap-3 text-center text-message">
      {failed ? <>
        <p role="alert">Couldn’t open your introduction.</p>
        <button type="button" className={FILLED} onClick={() => window.location.reload()}>Try again</button>
      </> : <p role="status">Opening your introduction…</p>}
    </main>
  }

  const busy = running || !!meeting.data?.busy
  const index = step ? steps.indexOf(step) : steps.length
  return (
    <main data-testid="first-run" data-step={step ?? 'review'}
      className="flex h-full flex-col items-center overflow-y-auto bg-bone px-5 py-8 text-center text-ink">
      <div className="my-auto flex w-full max-w-[34rem] flex-col items-center py-8">
        <div className="relative mb-6 h-20 w-20" aria-hidden="true">
          {!showVoiceDock && <span ref={face} className="splash pointer-events-none" style={{ transform: 'scale(1.65)' }}
            data-state={running ? 'working' : 'rest'}>
            <SplashFace ref={face} fieldId={MESSAGE_FIELD_ID} away={false} />
          </span>}
        </div>
        <div className="flex min-h-36 flex-col items-center gap-3" aria-live="polite" aria-atomic="true">
          <p className="text-message font-medium text-ink-muted">
            {declined ? 'Your privacy' : !draft?.revision ? 'Hi, I’m Splash.' : step ? 'Getting to know you' : 'One last thing'}
          </p>
          <h1 className="font-display text-[clamp(1.65rem,3.3vw,2.25rem)] leading-[1.14] font-semibold tracking-tight text-balance wrap-anywhere">
            {declined ? 'I won’t keep any profile notes.' : draft?.prompt ?? 'What should I call you?'}
          </h1>
          {step && <p className="max-w-[26rem] text-row leading-relaxed text-balance text-ink-muted">{hints[step]}</p>}
        </div>
        <div className="mt-6 w-full text-left">
          {declined ? <div className="flex flex-col items-center">
            <button type="button" className={FILLED} disabled={busy || finish.isPending}
              onClick={() => finish.mutate()}>Finish without notes</button>
            {finish.isError && <p role="alert">Couldn’t finish. Please try again.</p>}
          </div> : <>
            {!step && draft && <div className="mb-5 flex justify-center"><ReviewIntro guide={draft} threadId={threadId} busy={busy} setup /></div>}
            <Composer setup running={busy} saving={false} chat={() => Promise.resolve(threadId)}
              placeholder={step ? 'Type or speak' : 'Add or correct a detail'}
              onStop={() => void live.stop(threadId)}
              onSend={async (text, options) => {
                const result = await live.send(threadId, text, thread.turns.length, {
                  ...replyVoice(threadId, options?.voiceInput === true), screen: null, open: options?.open, introduction: true,
                })
                if (result === 'busy' || result === 'away' || result === 'missing') {
                  void history.refetch()
                  void meeting.refetch()
                  return false
                }
                return true
              }} />
            {entry?.turn.stopped && !goesOn && <p role="status" className="mt-3 text-center text-row">That reply stopped. You can try again.</p>}
            {meeting.isError && <button type="button" onClick={() => void meeting.refetch()}>Try loading the question again</button>}
          </>}
        </div>
        {step && <div className="mt-8 flex flex-col items-center gap-4">
          <div role="progressbar" aria-label="Introduction" aria-valuenow={index + 1} aria-valuemin={1} aria-valuemax={4} className="flex gap-1.5">
            {steps.map((key, i) => <span key={key} className={'h-1 w-6 rounded-full ' + (i <= index ? 'bg-ink/65' : 'bg-ink/10')} />)}
          </div>
          <p className="text-meta text-ink-muted">You can say “skip” to pass on a question.</p>
        </div>}
      </div>
    </main>
  )
}
