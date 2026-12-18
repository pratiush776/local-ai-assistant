import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../core/api'
import { clock } from '../core/day'
import { choices, parseTopics, type Preparation, type PreparationChoices } from '../core/preparation'
import { useServices } from '../services'
import { DAY_PRIMARY, DAY_QUIET } from './DayFields'
import { FIELD } from './RowEdit'
import { SwitchRow } from './SwitchRow'

const caption = 'text-meta leading-relaxed text-ink-muted'
const checked = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })
const messages = {
  off: 'Daily preparation is off.',
  idle: 'Ready for the first check.',
  running: 'Preparing your day…',
  ready: 'Your day is ready.',
  partial: 'Some checks couldn’t finish. Try again when the model and web are available.',
  failed: 'Couldn’t prepare your day. Check that the model is running and try again.',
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
    <div className="grid gap-2 border-t border-rule pt-4">
      <div className="flex flex-wrap items-baseline justify-between gap-1">
        <label htmlFor="today-searches" className="text-row font-semibold">Public web searches</label>
        <span className="text-meta text-ink-muted">{saved.length ? saved.length + ' approved' : 'Off'}</span>
      </div>
      <p className={caption} id="today-searches-line">
        Only saved phrases go to the search provider. Splash can open matching pages.
        Providers and sites may keep records. Leave out personal details.
      </p>
      <textarea id="today-searches" aria-describedby="today-searches-line today-limits"
        className={FIELD + ' min-w-0 resize-y'} autoComplete="off" spellCheck={false}
        rows={Math.max(2, saved.length)} value={draft} disabled={disabled} aria-invalid={!topics}
        placeholder="e.g. Rule of thirds in photography" onChange={e => edit(e.target.value)} />
      <p id="today-limits" className={caption}>Up to three unique phrases, one per line. Use 3–100 characters each.</p>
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

type Edit = Partial<PreparationChoices> | 'run' | { project: string; done: boolean }

export function TodaySection() {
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
      line="Check up to 48 of my most recent messages on this Mac for unfinished projects. Private chats are always excluded."
      onCheckedChange={enabled => update.mutate(enabled ? { enabled } : { enabled, knowledge: false, topics: [] })} />
    {data.enabled && <>
      {(data.topics.length > 0 || data.projects.length > 0) && <p className={caption}>
        Turning this off clears Today’s suggestions, project updates and approved searches. Chats and Knowledge stay.
      </p>}
      <SwitchRow id="today-knowledge" label="Use Knowledge" checked={data.knowledge} disabled={pending}
        line="Find supporting details in my saved memories and current document uploads."
        onCheckedChange={knowledge => update.mutate({ knowledge })} />
      <div className="flex flex-col gap-3">
        <label className="flex flex-wrap items-center justify-between gap-2 text-row font-medium">
          Daily check
          <select className="min-h-11 cursor-pointer rounded-row border border-rule bg-paper px-3 text-row"
            value={data.hour} disabled={pending} onChange={e => update.mutate({ hour: Number(e.target.value) })}>
            {Array.from({ length: 24 }, (_, hour) =>
              <option key={hour} value={hour}>{clock(String(hour).padStart(2, '0') + ':00')}</option>)}
          </select>
        </label>
        <p className={caption}>Uses this Mac’s clock. Splash catches up when it’s running again.</p>
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-card bg-bone p-4">
          <div role="status" className="min-w-0 flex-1 basis-36">
            <p className="text-row font-semibold">{messages[data.state]}</p>
            {stamp && Number.isFinite(stamp.getTime()) && <p className={caption}>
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
      <p className={caption}>Mark a project done to stop suggesting it. Your calendar and chats stay as they are.</p>
      <ul className="divide-y divide-rule">{data.projects.map(item => (
        <li key={item.key} className="flex items-center justify-between gap-2 text-row">
          <span className={'min-w-0 wrap-anywhere ' + (item.done ? 'text-ink-muted line-through' : '')}>{item.action}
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
