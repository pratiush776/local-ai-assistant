import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../core/api'
import { clock } from '../core/day'
import { choices, parseTopics, type Preparation, type PreparationChoices } from '../core/preparation'
import { useServices } from '../services'
import { DAY_PRIMARY, DAY_QUIET } from './DayFields'
import { FIELD } from './RowEdit'

const caption = 'text-meta leading-relaxed text-ink-muted'
const checked = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })
const messages = {
  idle: 'No check yet.',
  running: 'Looking them up…',
  ready: 'Up to date.',
  partial: 'Some searches failed. Splash will try again.',
  failed: 'The searches failed. Splash will try again.',
}

function Topics({ saved, disabled, save }: {
  saved: string[]
  disabled: boolean
  save: (topics: string[]) => void
}) {
  const [draft, edit] = useState(saved.join('\n'))
  const topics = parseTopics(draft)
  const changed = saved.join('\n') !== draft
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3">
        <label htmlFor="today-topics" className="text-row font-medium">Topics to look up</label>
        <span className="text-meta text-ink-muted">{saved.length ? saved.length + ' approved' : 'Off'}</span>
      </div>
      <p className={caption} id="today-topics-line">
        Once a day Splash sends these phrases to a search provider, opens matching pages and shows
        what it found on Today. Sites may keep records. Leave out personal details.
      </p>
      <div className="grid gap-2">
        <textarea id="today-topics" aria-describedby="today-topics-line today-limits"
          className={FIELD + ' min-w-0 resize-y'} autoComplete="off" spellCheck={false}
          rows={Math.max(2, saved.length)} value={draft} disabled={disabled} aria-invalid={!topics}
          placeholder="One phrase per line" onChange={e => edit(e.target.value)} />
        <p id="today-limits" className={caption}>Up to 3 distinct phrases, 3–100 characters each.</p>
      </div>
      {(changed || saved.length > 0) && <div className="flex flex-wrap items-center gap-1">
        {changed ? <>
          <button type="button" disabled={disabled || !topics} className={DAY_PRIMARY}
            onClick={() => topics && save(topics)}>{topics?.length === 0 ? 'Stop searches' : 'Approve searches'}</button>
          <button type="button" disabled={disabled} className={DAY_QUIET}
            onClick={() => edit(saved.join('\n'))}>Cancel</button>
        </> : <button type="button" className={DAY_QUIET + ' -ms-3.5'} disabled={disabled}
          onClick={() => save([])}>Stop searches</button>}
      </div>}
    </div>
  )
}

type Edit = Partial<PreparationChoices> | 'run'

export function TodaySection({ demo }: { demo: boolean }) {
  const { api, privateSession } = useServices()
  const client = useQueryClient()
  const queryKey = ['preparation']
  const { data, error, refetch } = useQuery({
    queryKey,
    queryFn: ({ signal }) => api.preparation.status(signal),
    enabled: !privateSession,
    refetchInterval: query => query.state.data?.state === 'running' ? 2000 : false,
    gcTime: 0,
    retry: false,
  })
  const running = data?.state === 'running'
  const previous = useRef(false)
  useEffect(() => {
    if (previous.current && !running) void client.invalidateQueries({ queryKey: ['day'] })
    previous.current = running
  }, [running, client])
  const update = useMutation({
    mutationFn: (edit: Edit) => {
      if (edit === 'run') return api.preparation.run(data?.epoch)
      return api.preparation.save(choices(data!, edit), data?.epoch)
    },
    onSuccess: async (result: Preparation) => {
      await client.cancelQueries({ queryKey })
      client.setQueryData(queryKey, result)
      await client.invalidateQueries({ queryKey: ['day'] })
    },
    onError: () => void refetch(),
    gcTime: 0,
  })
  if (privateSession) return null
  if (error) return <p role="alert" className="text-row">Couldn’t read Today settings.{' '}
    <button type="button" className="cursor-pointer font-semibold underline" onClick={() => void refetch()}>Try again</button>
  </p>
  if (!data) return <p role="status" className={caption}>Checking Today settings…</p>
  const pending = update.isPending
  const stamp = data.checked_at && new Date(data.checked_at)
  return <div className="flex min-w-0 flex-col gap-4">
    <Topics key={JSON.stringify(data.topics)} saved={data.topics} disabled={pending}
      save={topics => update.mutate({ topics })} />
    {data.state !== 'off' && <div className="flex flex-col gap-3 border-t border-rule pt-4">
      <label className="flex flex-wrap items-center justify-between gap-2 text-row font-medium">
        Daily check
        <select className="min-h-11 cursor-pointer rounded-row bg-tint px-3 text-row"
          value={data.hour} disabled={pending} onChange={e => update.mutate({ hour: Number(e.target.value) })}>
          {Array.from({ length: 24 }, (_, hour) =>
            <option key={hour} value={hour}>{clock(String(hour).padStart(2, '0') + ':00')}</option>)}
        </select>
      </label>
      {!demo && <p className={caption}>Missed checks run when Splash opens again.</p>}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="status" className="min-w-0 flex-1 basis-36">
          <p className="text-row font-semibold">{messages[data.state]}</p>
          {!demo && stamp && Number.isFinite(stamp.getTime()) && <p className={caption}>
            Last check · <time className="inline-block" dateTime={data.checked_at!}>{checked.format(stamp)}</time>
          </p>}
        </div>
        <button type="button" disabled={pending || running} className={DAY_PRIMARY}
          onClick={() => update.mutate('run')}>Run now</button>
      </div>
    </div>}
    {update.isError && <p role="alert" className="text-meta text-danger">
      {update.error instanceof ApiError && update.error.status === 422
        ? 'Use short, public search phrases without links or contact details.'
        : update.error instanceof ApiError && update.error.status === 409
          ? 'Today changed or another check is in progress. Review the latest settings before trying again.'
          : 'Couldn’t confirm that change. Check the current settings and try again.'}
    </p>}
  </div>
}
