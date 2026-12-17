import { useEffect, useRef, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { useQuery } from '@tanstack/react-query'
import { bytes, expiry, mediaTotals, type Usage } from '../core/storage'
import { statusQuery, useServices } from '../services'
import { ChevronRightIcon, TickIcon } from './Icons'
import { MediaPopup, ThreadVersions, Versions } from './MediaVersions'

/** On a phone all sections share one scroll view. Wait for this section to
 * come into view before looking through the profile and model directories. */
export function StorageSection({ selected }: { selected: boolean }) {
  const { privateSession } = useServices()
  const [visible, setVisible] = useState(false)
  const content = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const node = content.current
    if (!node || selected || visible) return
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) setVisible(true)
    })
    observer.observe(node)
    return () => observer.disconnect()
  }, [selected, visible])
  if (privateSession) return null
  return <div ref={content} className="min-h-11">
    {(visible || selected) && <StorageUsage />}
  </div>
}

function StorageUsage() {
  const { api } = useServices()
  const demo = !!useQuery(statusQuery(api)).data?.demo_at
  const { data, isError, refetch } = useQuery({
    queryKey: ['storage', 'usage'],
    queryFn: ({ signal }) => api.storage.usage(signal),
    gcTime: 0,
    retry: false,
  })
  if (isError) return <p role="alert" className="text-row">
    Couldn’t read storage. <button type="button" onClick={() => void refetch()}
      className="min-h-11 cursor-pointer font-semibold underline underline-offset-2">Try again</button>
  </p>
  if (!data) return <p role="status" className="text-meta text-ink-muted">Checking storage…</p>
  return <StorageOverview usage={data} demo={demo} />
}

const row = '-mx-2 flex min-h-11 cursor-pointer items-center justify-between gap-3 rounded-row px-2 py-2 text-start text-row hover:bg-tint'

function StorageOverview({ usage, demo }: { usage: Usage; demo: boolean }) {
  const [opened, setOpened] = useState<{ id?: string; title: string } | null>(null)
  const origin = useRef<HTMLButtonElement>(null)
  const chats = [...usage.threads].sort((a, b) => b.bytes - a.bytes)
  const totals = mediaTotals(chats)
  const categories = [
    ['Videos', totals.video, 'bg-ink'],
    ['Edits', totals.edit, 'bg-ink/65'],
    ['Generated pictures', totals.generation, 'bg-ink/40'],
    ['Uploads', totals.upload, 'bg-ink/20'],
  ] as const
  const other = [
    ['Kept outside chats', usage.kept_bytes],
    ['Knowledge files', usage.knowledge_bytes],
    ['Temporary files', usage.temporary_bytes],
    ['Database and logs', usage.other_bytes],
    ['Media and voice models', usage.models_bytes],
  ] as const
  const keptCount = usage.kept.length
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div>
        <div className="flex flex-wrap items-baseline justify-between gap-x-3">
          <span className="font-display text-panel-title tabular-nums">{bytes(usage.total_bytes)} used</span>
          <span className="text-meta text-ink-muted tabular-nums">{bytes(usage.free_bytes)} free</span>
        </div>
        {usage.low_space && <p role="status" className="mt-1 text-meta text-danger">
          Low disk space. Video generation needs at least 10 GB free.
        </p>}
        <div className="mt-3 flex items-center justify-between gap-2 text-row font-semibold">
          <h4>Chat media</h4><span className="tabular-nums">{bytes(usage.media_bytes)}</span>
        </div>
        {usage.media_bytes > 0 && <>
          <div aria-hidden="true" className="my-2 flex h-2 overflow-hidden rounded-full">
            {categories.map(([name, value, color]) => (
              <div className={color} key={name} style={{ width: 100 * value / usage.media_bytes + '%' }} />
            ))}
          </div>
          <dl className="grid gap-1 text-meta">
            {categories.map(([name, value, color]) => value > 0 && (
              <div className="flex justify-between gap-2" key={name}>
                <dt className="flex items-center gap-2 text-ink-muted"><span className={'size-2 shrink-0 rounded-full ' + color} />{name}</dt>
                <dd className="shrink-0 tabular-nums">{bytes(value)}</dd>
              </div>
            ))}
          </dl>
        </>}
        <details className="mt-1 text-meta">
          <summary className="min-h-11 cursor-pointer py-3 font-semibold">Other storage · {bytes(usage.total_bytes - usage.media_bytes)}</summary>
          <dl className="grid gap-1">
            {other.map(([name, value]) => (
              <div className="flex justify-between gap-2" key={name}>
                <dt className="text-ink-muted">{name}</dt>
                <dd className="shrink-0 tabular-nums">{bytes(value)}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-2 text-ink-muted">Excludes chat models managed by Ollama.</p>
        </details>
      </div>
      <p className="text-meta leading-relaxed text-ink-muted">
        {demo && <strong className="mb-1 block font-semibold">In the demo, kept files last only for this session.</strong>}
        Unpinned chats and their files expire after 30 days without a new message, once memory processing succeeds.
        Memories and files marked Keep stay. Shared files count once.
      </p>
      <div className="flex flex-col border-t border-rule pt-2">
        {!!keptCount && <button type="button" className={row} onClick={event => {
          origin.current = event.currentTarget
          setOpened({ title: 'Kept files' })
        }}>
          <span className="flex items-center gap-2 font-semibold"><TickIcon /> Kept files</span>
          <span className="flex items-center gap-1 text-meta text-ink-muted">{keptCount} <ChevronRightIcon /></span>
        </button>}
        <div className="mt-2 flex flex-wrap items-baseline justify-between gap-x-3 pb-1">
          <h4 className="text-row font-semibold">Conversations</h4>
          <span className="text-meta text-ink-muted">Largest media first</span>
        </div>
        {chats.length === 0 && <p className="py-2 text-meta text-ink-muted">No conversations on this profile.</p>}
        {chats.map(chat => {
          const title = chat.title || 'Untitled chat'
          const n = chat.files.length
          return (
            <button key={chat.thread_id} type="button" className={row} onClick={event => {
              origin.current = event.currentTarget
              setOpened({ id: chat.thread_id, title })
            }}>
              <span className="grid min-w-0 gap-0.5">
                <span className="truncate font-medium">{title}</span>
                <span className="text-meta text-ink-muted">
                  {n === 0 ? 'Text only' : n === 1 ? '1 file' : n + ' files'} · {expiry(chat)}
                </span>
              </span>
              <span className="flex shrink-0 items-center gap-1 text-meta tabular-nums">
                {n > 0 && bytes(chat.bytes)}<ChevronRightIcon />
              </span>
            </button>
          )
        })}
      </div>
      <Dialog.Root open={opened !== null} onOpenChange={next => { if (!next) setOpened(null) }}>
        {opened && <MediaPopup title={opened.title} finalFocus={() => origin.current ?? true}>
          {opened.id
            ? <ThreadVersions id={opened.id} />
            : <Versions files={usage.kept} onRemove={() => { if (keptCount === 1) setOpened(null) }} />}
        </MediaPopup>}
      </Dialog.Root>
    </div>
  )
}
