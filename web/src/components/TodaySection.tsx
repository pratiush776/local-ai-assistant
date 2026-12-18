import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../core/api'
import { clock } from '../core/day'
import { choices, parseTopics, type Preparation, type PreparationChoices } from '../core/preparation'
import { useServices } from '../services'
import { DAY_PRIMARY, DAY_QUIET } from './DayFields'
import { ChevronRightIcon } from './Icons'
import { FIELD } from './RowEdit'
import { SwitchRow } from './SwitchRow'

const caption = 'text-meta leading-relaxed text-ink-muted'
const checked = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })
const messages = {
  off: 'Daily preparation is off.',
  idle: 'No check yet.',
  running: 'Preparing your day…',
  ready: 'Your day is ready.',
  partial: 'Some checks failed. Try again later.',
  failed: 'Couldn’t prepare your day. Try again.',
}

function PublicTopics({ saved, disabled, save }: {
  saved: string[]
  disabled: boolean
  save: (topics: string[]) => void
}) {
  const [draft, edit] = useState(saved.join('\n'))
  const topics = parseTopics(draft)
  const changed = saved.join('\n') !== draft
  return (
    <details className="group border-t border-rule pt-2" open={saved.length > 0}>
      <summary className="flex min-h-11 cursor-pointer items-center justify-between gap-2 text-row font-medium">
        Public web searches
        <span className="flex shrink-0 items-center gap-2 text-meta font-normal text-ink-muted">
          {saved.length ? saved.length + ' approved' : 'Off'}
          <span className="group-open:rotate-90"><ChevronRightIcon /></span>
        </span>
      </summary>
      <div className="grid gap-2">
        <p className={caption} id="today-searches-line">
          Each day Splash sends these phrases to a search provider and opens matching pages.
          Sites may keep records. Leave out personal details.
        </p>
        <textarea id="today-searches" aria-label="Public web searches" aria-describedby="today-searches-line today-limits"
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
    </details>
  )
}

type Edit = Partial<PreparationChoices> | 'run' | { project: string; done: boolean }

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
      if ('project' in edit) return api.preparation.project(edit.project, edit.done)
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
    <SwitchRow id="today-preparation" label="Prepare my day" checked={data.enabled} disabled={pending}
      line={demo ? 'Find unfinished projects in recent chats.' : 'Review up to 48 recent messages for open projects. Private chats are excluded.'}
      onCheckedChange={enabled => update.mutate(enabled ? { enabled } : { enabled, knowledge: false, topics: [] })} />
    {data.enabled && <>
      {(data.topics.length > 0 || data.projects.length > 0) && <p className={caption}>
        Turning this off clears suggestions, progress and search approvals.
      </p>}
      <SwitchRow id="today-knowledge" label="Use Knowledge" checked={data.knowledge} disabled={pending}
        line="Include saved memories and files."
        onCheckedChange={knowledge => update.mutate({ knowledge })} />
      <div className="flex flex-col gap-3">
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
      </div>
      <PublicTopics key={JSON.stringify(data.topics)} saved={data.topics} disabled={pending}
        save={topics => update.mutate({ topics })} />
    </>}
    {update.isError && <p role="alert" className="text-meta text-danger">
      {update.error instanceof ApiError && update.error.status === 422
        ? 'Use short, public search phrases without links or contact details.'
        : update.error instanceof ApiError && update.error.status === 409
          ? 'Today changed or another check is in progress. Review the latest settings before trying again.'
          : 'Couldn’t confirm that change. Check the current settings and try again.'}
    </p>}
    {data.enabled && !!data.projects.length && <div className="grid gap-2 border-t border-rule pt-4">
      <h4 className="text-row font-semibold">Projects</h4>
      <ul className="divide-y divide-rule">{data.projects.map(item => (
        <li key={item.key} className="flex items-center justify-between gap-2 text-row">
          <span className={'min-w-0 wrap-anywhere ' + (item.done ? 'text-ink-muted line-through' : '')}>{item.action.charAt(0).toUpperCase() + item.action.slice(1)}
            {item.next_step && <span className={'block ' + caption}>Next step · {item.next_step}</span>}
          </span>
          <button type="button" className={DAY_QUIET + ' shrink-0'} disabled={pending}
            aria-label={(item.done || item.next_step ? 'Undo update to ' : 'Mark done · ') + item.action}
            onClick={() => update.mutate({ project: item.key, done: !(item.done || item.next_step) })}>{item.done || item.next_step ? 'Undo' : 'Mark done'}</button>
        </li>
      ))}</ul>
    </div>}
  </div>
}
