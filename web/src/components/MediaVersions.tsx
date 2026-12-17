import { useContext, useRef, useState, type ReactNode } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { useQuery } from '@tanstack/react-query'
import { bytes, expiry, fileNames, relatedFiles, type ChatStorage, type Media } from '../core/storage'
import type { Attachment } from '../core/types'
import { useServices } from '../services'
import { CloseIcon, DownloadIcon, KindIcon, PencilIcon, TickIcon } from './Icons'
import { PictureActions } from './pictureActions'
import { storageProblem, useStorageChange } from './useStorageChange'

const action = 'inline-flex min-h-11 cursor-pointer items-center justify-center gap-1.5 rounded-full px-2.5 text-meta font-semibold text-ink-muted hover:text-ink disabled:cursor-default disabled:opacity-60'
const confirm = 'min-h-11 cursor-pointer rounded-full bg-danger px-4 text-meta font-semibold text-on-danger disabled:cursor-default disabled:opacity-60'

export function Download({ src, picture }: { src: string; picture: Attachment }) {
  const ext = picture.media_type.split('/')[1]
  return (
    <a href={src} download={'Splash-' + picture.id + '.' + ext} className={action}>
      <DownloadIcon /> Save
    </a>
  )
}

export function MediaPopup({ title, children, finalFocus }: {
  title: string; children: ReactNode; finalFocus?: () => boolean | HTMLElement
}) {
  return (
    <Dialog.Portal>
      <Dialog.Backdrop forceRender className="fixed inset-0 bg-bone/80 transition-opacity duration-(--motion-base) ease-out data-ending-style:opacity-0 data-starting-style:opacity-0" />
      <Dialog.Popup
        finalFocus={finalFocus}
        className="fixed top-1/2 left-1/2 max-h-[calc(100dvh-2rem)] w-[min(48rem,100%-2rem)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-panel border border-rule bg-paper p-3 text-ink shadow-sm transition-[opacity,scale] duration-(--motion-base) ease-out data-ending-style:scale-96 data-ending-style:opacity-0 data-starting-style:scale-96 data-starting-style:opacity-0 sm:p-4"
      >
        <div className="-mt-1 mb-1 flex min-w-0 items-center justify-between gap-2 ps-1">
          <Dialog.Title className="truncate font-display text-title">{title}</Dialog.Title>
          <Dialog.Close aria-label="Close" className="grid size-11 shrink-0 cursor-pointer place-items-center rounded-full hover:bg-tint">
            <CloseIcon />
          </Dialog.Close>
        </div>
        {children}
      </Dialog.Popup>
    </Dialog.Portal>
  )
}

interface ThreadProps {
  id: string
  /** In chat, stay in this picture’s family. In Settings, show all media. */
  focus?: string
  label?: string
  fallback?: ReactNode
  onRemove?: () => void
  afterClose?: (callback: () => void) => void
}

/** Only mounted while open. Private chats and unrecorded uploads retain
 * the in-conversation preview and never request storage or its metadata. */
export function ThreadVersions({ id, focus, label, fallback, onRemove, afterClose }: ThreadProps) {
  const { api, privateSession } = useServices()
  const { data, isError, refetch } = useQuery({
    queryKey: ['storage', 'chat', id],
    queryFn: ({ signal }) => api.storage.thread(id, signal),
    enabled: !privateSession,
    retry: false,
    gcTime: 0,
  })
  if (privateSession) return null
  if (!data) {
    if (fallback) return fallback
    return isError
      ? <p role="alert" className="text-meta">Couldn’t open these files. <button type="button" className={action} onClick={() => void refetch()}>Try again</button></p>
      : <p role="status" className="text-meta">Checking files…</p>
  }
  const list = focus ? relatedFiles(data.files, focus) : data.files
  return <>
    {!focus && <ChatRetention chat={data} />}
    {list.length > 0
      ? <Versions files={list} initial={focus} label={label} thread={id} onRemove={onRemove} afterClose={afterClose} />
      : <p role="status" className="p-3 text-meta text-ink-muted">No files in this conversation.</p>}
  </>
}

function ChatRetention({ chat }: { chat: ChatStorage }) {
  const change = useStorageChange()
  const [warn, setWarn] = useState(false)
  return (
    <div className="mb-2 px-1">
      <div className="flex flex-wrap items-center justify-between gap-x-3 text-meta">
        <span>{bytes(chat.bytes)} of media · {expiry(chat)}</span>
        <button type="button" className={action} disabled={change.isPending} onClick={() => {
          if (chat.pinned && !warn) { setWarn(true); return }
          change.mutate({ type: 'pin', thread: chat.thread_id, pinned: !chat.pinned }, { onSuccess: () => setWarn(false) })
        }}>
          {chat.pinned ? warn ? 'Confirm unpin' : 'Unpin chat' : 'Pin chat'}
        </button>
      </div>
      {warn && chat.pinned && <p role="status" className="text-meta">
        A chat idle for 30 days can expire as soon as it’s unpinned.
        <button className={action} type="button" onClick={() => setWarn(false)}>Cancel</button>
      </p>}
      {change.error && <p role="alert" className="text-meta text-danger">{storageProblem(change.error)}</p>}
    </div>
  )
}

interface VersionsProps {
  files: Media[]
  initial?: string
  label?: string
  thread?: string
  onRemove?: () => void
  afterClose?: (callback: () => void) => void
}

/** Used in Settings, the chat picture preview and the clip's Versions dialog.
 * The selected id, rather than its position, survives a refresh or deletion. */
export function Versions({ files, initial, label, thread, onRemove, afterClose }: VersionsProps) {
  const { api } = useServices()
  const actions = useContext(PictureActions)
  const [selection, select] = useState(initial)
  const [compare, setCompare] = useState<string>()
  const change = useStorageChange()
  const [confirmId, setConfirmId] = useState<string>()
  const selected = files.find(file => file.id === selection) ?? files.at(-1)
  if (!selected) return <p className="p-3 text-meta text-ink-muted">No files left.</p>
  const names = fileNames(files)
  const name = names.get(selected.id)
  const source = selected.source_ids[0]
  const comparing = files.find(f => f.id === compare && f.id !== selected.id && f.kind === 'image')
  const others = files.filter(f => f.kind === 'image' && f.id !== selected.id)
  const url = (f: Media) => thread ? api.attachmentUrl(thread, f.id) : api.storage.keptUrl(f.id)
  const src = url(selected)
  const image = selected.kind === 'image'
  const imageClass = 'mx-auto block h-auto max-h-[clamp(9rem,100dvh-22rem,60dvh)] max-w-full rounded-row object-contain'
  const confirmRemove = confirmId === selected.id
  const removeLabel = thread ? 'Remove from chat' : 'Remove from kept files'
  const text = !thread
    ? 'This removes the kept file permanently. Any version still attached to a chat stays there.'
    : selected.kept
      ? 'The file stays in Kept files. Removing it from the chat won’t free space.'
      : 'This file will be deleted permanently. Other versions, videos and messages stay.'
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <div className={'grid min-h-24 items-center gap-2 rounded-row bg-tint ' + (comparing ? 'grid-cols-2' : 'grid-cols-1')}>
        {comparing && <img src={url(comparing)} alt={names.get(comparing.id)} className={imageClass} />}
        {image ? <img src={src} alt={label ?? name} className={imageClass} />
          : <video key={src} controls playsInline preload="metadata" src={src} className={imageClass} aria-label={name} />}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-x-2 px-1 text-meta">
        <div>
          <span className="font-semibold">{name}</span>
          <span className="text-ink-muted"> · {selected.media_type.split('/')[1]?.toUpperCase()} · {bytes(selected.bytes)}</span>
          {source && <p className="text-ink-muted">{names.has(source) ? 'From ' + names.get(source) : 'Source removed'}</p>}
        </div>
        {image && others.length > 0 && thread && (
          <div className="flex flex-wrap items-center gap-1">
            {comparing && <label>Left
              <select className="ms-1 min-h-11 cursor-pointer rounded-row bg-tint px-2" value={comparing.id} onChange={e => setCompare(e.target.value)}>
                {others.map(f => <option key={f.id} value={f.id}>{names.get(f.id)}</option>)}
              </select>
            </label>}
            <button type="button" aria-pressed={!!comparing} className={action}
              onClick={() => setCompare(comparing ? undefined : (others.find(f => f.id === source) ?? others[0]).id)}>
              {comparing ? 'Single view' : 'Compare'}
            </button>
          </div>
        )}
      </div>
      {files.length > 1 && (
        <div className="flex max-w-full gap-2 overflow-x-auto p-1" role="group" aria-label="Versions">
          {files.map(file => (
            <button type="button" key={file.id} aria-pressed={file.id === selected.id} aria-label={names.get(file.id)}
              className="flex w-20 shrink-0 cursor-pointer flex-col items-center gap-1 rounded-row p-1 text-meta text-ink-muted hover:text-ink aria-pressed:font-semibold aria-pressed:text-ink aria-pressed:ring-1 aria-pressed:ring-ink"
              ref={button => {
                if (!button || file.id !== selected.id || !button.parentElement) return
                const box = button.getBoundingClientRect()
                const row = button.parentElement.getBoundingClientRect()
                if (box.left < row.left || box.right > row.right) button.scrollIntoView({ block: 'nearest', inline: 'center' })
              }}
              onClick={() => {
                select(file.id)
                if (file.kind === 'video' || compare === file.id) setCompare(undefined)
                setConfirmId(undefined)
                change.reset()
              }}
              disabled={change.isPending}
            >
              {file.kind === 'image'
                ? <img src={url(file)} alt="" loading="lazy" className="h-11 w-full rounded-tail bg-tint object-cover" />
                : <span className="grid h-11 w-full place-items-center rounded-tail bg-tint"><KindIcon kind="video" /></span>}
              <span className="max-w-full truncate">{names.get(file.id)}</span>
            </button>
          ))}
        </div>
      )}
      {confirmRemove ? (
        <div role="group" aria-label={removeLabel} className="rounded-row bg-tint px-3 py-2 text-meta">
          <p role="status">{text}</p>
          <div className="mt-1 flex flex-wrap justify-end gap-1">
            <button type="button" autoFocus className={action} disabled={change.isPending}
              onClick={() => { setConfirmId(undefined); change.reset() }}>Cancel</button>
            <button type="button" className={confirm} disabled={change.isPending}
              onClick={() => change.mutate(thread
                ? { type: 'remove', thread, id: selected.id }
                : { type: 'unkeep', id: selected.id }, { onSuccess: onRemove })}>
              {removeLabel}
            </button>
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap items-center justify-center">
          {image && afterClose && actions && <>
            <Dialog.Close className={action} onClick={() => afterClose(() => actions.edit(selected))}>
              <PencilIcon /> Edit
            </Dialog.Close>
            {actions.animate && <Dialog.Close className={action} onClick={() => afterClose(() => actions.animate?.(selected))}>
              <KindIcon kind="video" /> Animate
            </Dialog.Close>}
          </>}
          <Download src={src} picture={selected} />
          {thread && (selected.kept
            ? <span role="status" className={action}><TickIcon /> Kept</span>
            : <button type="button" className={action} disabled={change.isPending}
              onClick={() => change.mutate({ type: 'keep', thread, id: selected.id })}>
              Keep
            </button>)}
          <button type="button" className={action} disabled={change.isPending} onClick={() => setConfirmId(selected.id)}>Remove</button>
        </div>
      )}
      {thread && !confirmRemove && <p className="text-center text-meta text-ink-muted">
        {selected.kept ? 'Kept in Settings → Storage even after the chat is deleted.' : 'Keep saves this file in Storage beyond the life of this chat.'}
      </p>}
      {change.error && <p role="alert" className="text-meta text-danger">{storageProblem(change.error)}</p>}
    </div>
  )
}

export function ManageClip({ threadId, clip, src }: { threadId: string; clip: Attachment; src: string }) {
  const { privateSession } = useServices()
  const [open, setOpen] = useState(false)
  const afterClose = useRef<(() => void) | null>(null)
  return (
    <div className="flex flex-wrap items-center">
      {src && <Download src={src} picture={clip} />}
      {!privateSession && <Dialog.Root open={open} onOpenChange={visible => {
        if (visible) afterClose.current = null
        setOpen(visible)
      }} onOpenChangeComplete={visible => { if (!visible) afterClose.current?.() }}>
        <Dialog.Trigger className={action}>Versions</Dialog.Trigger>
        <MediaPopup title="Video versions" finalFocus={() => !afterClose.current}>
          <ThreadVersions id={threadId} focus={clip.id} onRemove={() => setOpen(false)}
            afterClose={callback => { afterClose.current = callback }} />
        </MediaPopup>
      </Dialog.Root>}
    </div>
  )
}
