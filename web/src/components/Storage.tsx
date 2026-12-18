import { useEffect, useRef, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { useQuery } from '@tanstack/react-query'
import { bytes, expiry, mediaTotals, type Usage } from '../core/storage'
import { statusQuery, useServices } from '../services'
import { ChevronRightIcon, TickIcon } from './Icons'
import { MediaPopup, MediaThumb, ThreadVersions, Versions } from './MediaVersions'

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

const row = '-mx-1.5 flex min-h-11 cursor-pointer items-center gap-2 px-1.5 py-3 text-start text-row hover:rounded-row hover:bg-ink/5 @min-[24rem]:gap-3'
const heading = 'text-message font-semibold tracking-tight'

function StorageOverview({ usage, demo }: { usage: Usage; demo: boolean }) {
  const { api } = useServices()
  const [opened, setOpened] = useState<{ id?: string; title: string } | null>(null)
  const origin = useRef<HTMLButtonElement>(null)
  const chats = [...usage.threads].sort((a, b) => b.bytes - a.bytes)
  const totals = mediaTotals(chats)
  const categories = [
    ['Videos', totals.video, 'bg-(--storage-video)'],
    ['Edits', totals.edit, 'bg-(--storage-edit)'],
    ['Generated', totals.generation, 'bg-(--storage-generation)'],
    ['Uploads', totals.upload, 'bg-(--storage-upload)'],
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
    <div className="@container flex min-w-0 flex-col gap-5 tabular-nums">
      <div className="rounded-card bg-paper p-3.5 @min-[24rem]:p-4">
        <div className="flex flex-wrap items-baseline justify-between gap-x-2">
          <h4 className={heading}>Chat media on this Mac</h4>
          <strong className="text-message font-semibold">{bytes(usage.media_bytes)}</strong>
        </div>
        <div aria-hidden="true" className="mt-3.5 mb-3 flex h-3 overflow-hidden rounded-full bg-rule">
          {categories.map(([name, value, color]) => (
            <div key={name} className={color} style={{ width: 100 * value / (usage.media_bytes || 1) + '%' }} />
          ))}
        </div>
        <dl className="grid gap-x-3 gap-y-1 text-meta @min-[24rem]:grid-cols-2 @min-[32rem]:flex @min-[32rem]:flex-wrap @min-[32rem]:justify-between">
          {categories.map(([name, value, color]) => (
            <div key={name} className="flex justify-between gap-1.5">
              <dt className="flex items-center gap-1.5">
                <span className={'size-2.5 shrink-0 rounded-full ' + color} />{name}
              </dt>
              <dd className="shrink-0 font-semibold">{bytes(value)}</dd>
            </div>
          ))}
        </dl>
        {!usage.media_bytes && <p className="mt-3 border-t border-rule pt-3 text-meta text-ink-muted">
          No media in your chats yet. Pictures and videos from regular chats will appear here.
        </p>}
      </div>
      {usage.low_space && <p role="status" className="text-meta text-danger">
        Low disk space. Video generation needs at least 10 GB free.
      </p>}
      <div>
        <div className="mb-0.5 flex flex-wrap items-baseline justify-between gap-x-3">
          <h4 className={heading}>By conversation</h4>
          {chats.length > 1 && <span className="text-meta text-ink-muted">Largest first</span>}
        </div>
        {chats.length === 0 && <p className="mt-2 text-meta text-ink-muted">No conversations on this profile.</p>}
        <div className="flex flex-col divide-y divide-rule">
          {chats.map(chat => {
            const title = chat.title || 'Untitled chat'
            const n = chat.files.length
            const latest = chat.files.at(-1)
            return (
              <button key={chat.thread_id} type="button" className={row} onClick={event => {
                origin.current = event.currentTarget
                setOpened({ id: chat.thread_id, title })
              }}>
                <span className="w-[3.25rem] shrink-0 @min-[24rem]:w-[4.5rem]">
                  {latest ? (
                    <MediaThumb compact file={latest} files={chat.files} url={f => api.attachmentUrl(chat.thread_id, f.id)} />
                  ) : (
                    <span className="grid aspect-8/5 place-items-center rounded-[0.625rem] bg-paper text-ink-muted">
                      <svg aria-hidden="true" className="size-4.5" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M5 14H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H9l-4 3zM5.5 7h7M5.5 10h4" />
                      </svg>
                    </span>
                  )}
                </span>
                <span className="grid min-w-0 flex-1 gap-0.5">
                  <span className="truncate font-semibold">{title}</span>
                  <span className="text-meta text-ink-muted">
                    {n === 0 ? 'Text only' : n === 1 ? '1 file' : n + ' files'} · {expiry(chat)}
                  </span>
                </span>
                <span className="shrink-0 text-meta font-medium">{bytes(chat.bytes)}</span>
                <ChevronRightIcon />
              </button>
            )
          })}
        </div>
        {!!keptCount && <button type="button" className="mt-2 flex min-h-11 w-full cursor-pointer items-center gap-2 rounded-row bg-paper px-3 text-row hover:bg-paper/70" onClick={event => {
          origin.current = event.currentTarget
          setOpened({ title: 'Kept files' })
        }}>
          <TickIcon /><span className="me-auto font-semibold">Kept files</span>
          <span className="text-meta text-ink-muted">{keptCount === 1 ? '1 file' : keptCount + ' files'}</span>
          <ChevronRightIcon />
        </button>}
      </div>
      <p className="text-meta leading-relaxed text-ink-muted">
        After 30 idle days, unpinned chats and their files expire once memory processing succeeds.
        Saved memories and files marked Keep stay.
        {demo && <span className="mt-1 block font-medium">In the demo, kept files last only for this session.</span>}
      </p>
      <details className="group border-t border-rule pt-1 text-meta">
        <summary className="flex min-h-11 cursor-pointer flex-wrap items-center justify-between gap-x-2 rounded-row py-1.5 hover:text-ink-muted">
          <span className="font-semibold">Storage on this Mac</span>
          <span className="flex items-center gap-1.5">
            {bytes(usage.total_bytes)} used · {bytes(usage.free_bytes)} free
            <span className="rotate-90 group-open:-rotate-90"><ChevronRightIcon /></span>
          </span>
        </summary>
        <dl className="grid gap-2 rounded-card bg-paper p-3.5">
          {other.map(([name, value]) => (
            <div className="flex justify-between gap-2" key={name}>
              <dt className="text-ink-muted">{name}</dt>
              <dd className="shrink-0">{bytes(value)}</dd>
            </div>
          ))}
          <div className="flex justify-between gap-2 border-t border-rule pt-2 font-semibold">
            <dt>Total outside chats</dt>
            <dd>{bytes(usage.total_bytes - usage.media_bytes)}</dd>
          </div>
        </dl>
        <p className="mt-2 text-ink-muted">Shared files count once. Excludes chat models managed by Ollama.</p>
      </details>
      <Dialog.Root open={opened !== null} onOpenChange={next => { if (!next) setOpened(null) }}>
        {opened && <MediaPopup title={opened.title} inStorage finalFocus={() => origin.current ?? true}>
          {opened.id
            ? <ThreadVersions id={opened.id} />
            : <Versions files={usage.kept} onRemove={() => { if (keptCount === 1) setOpened(null) }} />}
        </MediaPopup>}
      </Dialog.Root>
    </div>
  )
}
