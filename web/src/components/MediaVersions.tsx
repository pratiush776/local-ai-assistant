import { useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { useQuery } from '@tanstack/react-query'
import { bytes, expiry, fileNames, relatedFiles, type ChatStorage, type Media } from '../core/storage'
import type { Attachment } from '../core/types'
import { useServices } from '../services'
import { BackIcon, CloseIcon, DownloadIcon, EraseIcon, KindIcon, PencilIcon, TickIcon } from './Icons'
import { Island, IslandScroll } from './Island'
import { PictureActions } from './pictureActions'
import { storageProblem, useStorageChange } from './useStorageChange'

const action = 'inline-flex min-h-11 cursor-pointer items-center justify-center gap-1.5 rounded-full px-2.5 text-meta font-semibold text-ink-muted hover:text-ink disabled:cursor-default disabled:opacity-60'
const quiet = action + ' rounded-row border border-rule bg-paper text-ink hover:border-ink-muted'
const confirm = 'min-h-11 cursor-pointer rounded-row bg-ink px-3 text-meta font-semibold text-paper disabled:cursor-default disabled:opacity-60'

export function Download({ src, picture }: { src: string; picture: Attachment }) {
  const ext = picture.media_type.split('/')[1]
  return (
    <a href={src} download={'Splash-' + picture.id + '.' + ext} className={action}>
      <DownloadIcon /> Save
    </a>
  )
}

/** Prefer the clip’s own starting picture. This avoids starting a video
 * decode for every row when someone opens Storage. */
export function MediaThumb({ file, files, url, compact }: { file: Media; files: Media[]; url: (file: Media) => string; compact?: boolean }) {
  const still = file.kind === 'image' ? file : files.find(f => f.id === file.source_ids[0] && f.kind === 'image')
  const preview = 'size-full object-cover'
  return (
    <span aria-hidden="true" className="relative block aspect-8/5 w-full overflow-hidden rounded-[0.625rem] bg-rule">
      {still
        ? <img className={preview} loading="lazy" decoding="async" src={url(still)} alt="" />
        : <video className={preview} preload="metadata" muted playsInline src={url(file) + '#t=0.01'} />}
      {file.kind === 'video' && <span className="absolute end-1 bottom-1 rounded-tail bg-bubble/90 px-1 py-0.5 text-meta font-medium leading-tight text-on-bubble">
        {compact ? (
          <svg className="size-2.5" viewBox="0 0 10 10" fill="currentColor"><path d="M2 1L9 5L2 9Z" /></svg>
        ) : file.duration_s ? file.duration_s + ' sec' : <KindIcon kind="video" />}
      </span>}
    </span>
  )
}

/** The normal preview fits the dialog. Zoom uses the very same source URL
 * at natural size, including the temporary blob in a private chat. */
export function ZoomPicture({ src, alt, className }: { src: string; alt: string; className: string }) {
  const drag = useRef<{ x: number; y: number; left: number; top: number } | null>(null)
  return (
    <Dialog.Root>
      <Dialog.Trigger aria-label={'Full resolution · ' + alt} title="View at full resolution"
        className="group relative mx-auto block max-w-full min-w-0 cursor-zoom-in rounded-row">
        <img src={src} alt={alt} className={className} />
        <span aria-hidden="true" className="absolute end-2 bottom-2 rounded-row bg-bubble/80 p-2 text-on-bubble transition-opacity group-focus-visible:opacity-100 pointer-fine:opacity-0 pointer-fine:group-hover:opacity-100">
          <svg viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" className="size-4">
            <circle cx="7.5" cy="7.5" r="5.5" />
            <path d="M5 7.5h5M7.5 5v5m4 1.5 4.5 4.5" />
          </svg>
        </span>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Backdrop forceRender className="fixed inset-0 bg-bone/95" />
        <Dialog.Popup className="fixed inset-0 flex flex-col bg-bone text-ink">
          <div className="flex items-center justify-between gap-3 px-4 py-2">
            <Dialog.Title className="truncate text-row font-semibold">{alt} · Full resolution</Dialog.Title>
            <Dialog.Close aria-label="Close full resolution" className="grid size-11 shrink-0 cursor-pointer place-items-center rounded-full bg-paper">
              <CloseIcon />
            </Dialog.Close>
          </div>
          <div
            tabIndex={0} aria-label="Scroll or drag to pan" role="region"
            className="flex min-h-0 flex-1 cursor-grab overflow-auto overscroll-contain focus-visible:-outline-offset-2 active:cursor-grabbing"
            onPointerDown={event => {
              if (event.pointerType !== 'mouse' || event.button !== 0) return
              const box = event.currentTarget
              box.setPointerCapture(event.pointerId)
              drag.current = { x: event.clientX, y: event.clientY, left: box.scrollLeft, top: box.scrollTop }
            }}
            onPointerMove={event => {
              const start = drag.current
              if (!start || !event.currentTarget.hasPointerCapture(event.pointerId)) return
              event.currentTarget.scrollTo(start.left + start.x - event.clientX, start.top + start.y - event.clientY)
            }}
            onLostPointerCapture={() => { drag.current = null }}
          >
            <img draggable={false} src={src} alt={alt} className="m-auto h-auto w-auto max-w-none shrink-0 select-none" />
          </div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

type MediaPopupProps = {
  title: string; children: ReactNode; inStorage?: boolean; finalFocus?: () => boolean | HTMLElement
}

/** Keep focus trapping and outside dismissal from Dialog, but use the same
 * Island and conversation bounds as Apps. A portal avoids the chat's fade mask. */
function MediaIsland({ title, children, finalFocus }: MediaPopupProps) {
  const popup = useRef<HTMLDivElement>(null)
  const island = useRef<HTMLElement>(null)
  const home = useContext(PictureActions)?.home
  useLayoutEffect(() => {
    const panel = popup.current
    const column = home?.current?.closest('.chats-side')
    if (!panel || !column) return
    const place = () => {
      const { left, width } = column.getBoundingClientRect()
      panel.style.left = left + 'px'
      panel.style.width = width + 'px'
    }
    place()
    const observer = new ResizeObserver(place)
    observer.observe(column)
    return () => observer.disconnect()
  }, [home])
  return (
    <Dialog.Popup ref={popup} finalFocus={finalFocus}
      className="media-island pointer-events-none! fixed inset-x-0 top-0 origin-top transition-[opacity,scale] duration-(--motion-base) ease-out data-ending-style:scale-95 data-ending-style:opacity-0 data-starting-style:scale-95 data-starting-style:opacity-0">
      <Island ref={island} label={title} phase="open" unfolding={false} folded={false} fits>
        <div className="flex shrink-0 items-center gap-2 px-5 pt-2 pb-1">
          <Dialog.Title className="min-w-0 flex-1 truncate font-display text-panel-title">{title}</Dialog.Title>
          <Dialog.Close aria-label="Close" className="-me-2 grid size-11 shrink-0 cursor-pointer place-items-center rounded-full hover:bg-tint">
            <CloseIcon />
          </Dialog.Close>
        </div>
        <IslandScroll className="overscroll-contain"><div className="px-4 pb-1">{children}</div></IslandScroll>
      </Island>
    </Dialog.Popup>
  )
}

export function MediaPopup({ title, children, inStorage, finalFocus }: MediaPopupProps) {
  return (
    <Dialog.Portal>
      <Dialog.Backdrop forceRender className="fixed inset-0 bg-bone/80 transition-opacity duration-(--motion-base) ease-out data-ending-style:opacity-0 data-starting-style:opacity-0" />
      {inStorage ? <Dialog.Popup
        finalFocus={finalFocus}
        className="fixed top-1/2 left-1/2 max-h-[calc(100dvh-2rem)] w-[min(48rem,100%-2rem)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-panel border border-rule bg-bone p-4 text-ink shadow-sm transition-[opacity,scale] duration-(--motion-base) ease-out data-ending-style:scale-96 data-ending-style:opacity-0 data-starting-style:scale-96 data-starting-style:opacity-0 min-[40em]:p-7"
      >
        <Dialog.Close aria-label="Close and return to Storage" className={action + ' mb-2 ps-0'}>
          <BackIcon /> Storage
        </Dialog.Close>
        <Dialog.Title className="truncate font-display text-[1.5rem] font-bold tracking-tight">{title}</Dialog.Title>
        {children}
      </Dialog.Popup> : <MediaIsland title={title} finalFocus={finalFocus}>{children}</MediaIsland>}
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
      : <p role="status" className="rounded-card bg-paper p-4 text-row">No files in this conversation. Your messages stay in the chat.</p>}
  </>
}

function ChatRetention({ chat }: { chat: ChatStorage }) {
  const change = useStorageChange()
  const [warn, setWarn] = useState(false)
  return (
    <div className="mt-1 mb-4 text-meta text-ink-muted">
      <span>{bytes(chat.bytes)} · {expiry(chat)}</span>
      <button type="button" className={quiet + ' absolute end-4 top-4 min-[40em]:end-7 min-[40em]:top-7'} disabled={change.isPending} onClick={() => {
        if (chat.pinned && !warn) { setWarn(true); return }
        change.mutate({ type: 'pin', thread: chat.thread_id, pinned: !chat.pinned }, { onSuccess: () => setWarn(false) })
      }}>
        <svg aria-hidden="true" viewBox="0 0 16 16" className="size-4 shrink-0" fill={chat.pinned ? 'currentColor' : 'none'} stroke="currentColor" strokeWidth="1.35" strokeLinecap="round" strokeLinejoin="round">
          <path d="M4.5 2h7l-1 5 2.5 3H3l2.5-3zM8 10v4.5" />
        </svg>
        {chat.pinned ? warn ? 'Confirm unpin' : 'Unpin chat' : 'Pin chat'}
      </button>
      {warn && chat.pinned && <p role="status" className="mt-2 rounded-row bg-paper px-3 text-ink">
        A chat idle for 30 days can expire as soon as it’s unpinned.
        <button className={action} type="button" onClick={() => setWarn(false)}>Cancel</button>
      </p>}
      {change.error && <p role="alert" className="text-danger">{storageProblem(change.error)}</p>}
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

const description = {
  upload: 'Uploaded picture', generation: 'Generated picture', edit: 'Edited picture',
  video: 'Video', kept: 'Kept file',
}

function removalNote(file: Media, files: Media[], inChat: boolean) {
  if (!inChat) return 'This removes the kept file permanently. Any version still attached to a chat stays there.'
  if (file.kept) return 'The file stays in Kept files. Removing it from the chat won’t free space.'
  if (file.kind === 'video') return 'The remaining images and messages stay.'
  if (files.some(other => other.kind === 'video' && other.source_ids[0] === file.id)) {
    return 'The clip will still play. You won’t be able to edit this picture again.'
  }
  if (file.origin === 'upload') return 'Your original on your device stays. Other versions stay.'
  return 'Only this version will be removed. Other versions and messages stay.'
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
  const [pending, setPending] = useState<{ id: string; undo: () => void; commit: () => void }>()
  const finishRemoval = useRef<(() => void) | null>(null)
  // If the reviewer closes, finish the confirmed change instead of leaving
  // a hidden timer which could remove the file during a new review.
  useEffect(() => () => finishRemoval.current?.(), [])
  const list = files.filter(f => f.id !== pending?.id)
  const selected = list.find(file => file.id === selection) ?? list.at(-1)
  const names = fileNames(files)
  const url = (f: Media) => thread ? api.attachmentUrl(thread, f.id) : api.storage.keptUrl(f.id)

  function remove(file: Media) {
    setConfirmId(undefined)
    if (!thread) {
      change.mutate({ type: 'unkeep', id: file.id }, { onSuccess: onRemove })
      return
    }
    // A confirmed deletion can be undone before the DELETE is sent. Keep
    // only the id in memory, never a second copy or a hidden trash folder.
    const request = { type: 'remove', thread, id: file.id } as const
    function commit() {
      if (finishRemoval.current !== commit) return
      window.clearTimeout(timer)
      finishRemoval.current = null
      change.mutate(request, {
        onSuccess: onRemove,
        onError: () => select(file.id),
        onSettled: () => setPending(undefined),
      })
    }
    finishRemoval.current = commit
    const timer = window.setTimeout(commit, 8000)
    setPending({
      id: file.id, commit,
      undo() {
        if (finishRemoval.current !== commit) return
        window.clearTimeout(timer)
        finishRemoval.current = null
        select(file.id)
        setPending(undefined)
      },
    })
  }

  const notice = pending && (change.isPending ? <p role="status" className="text-meta">Removing…</p> :
    <div className="flex flex-wrap items-center justify-between gap-x-1 rounded-row bg-paper px-3 py-1 text-meta">
      <p role="status">{names.get(pending.id)} will be removed after 8 seconds or when you leave this view.</p>
      <div className="flex items-center gap-1">
        <button type="button" className={action} onClick={pending.commit}>Remove now</button>
        <button type="button" autoFocus className={quiet} onClick={pending.undo}>Undo</button>
      </div>
    </div>
  )
  if (!selected) return <>{notice ?? <p className="p-3 text-meta text-ink-muted">No files left.</p>}</>

  const name = names.get(selected.id)
  const source = selected.source_ids[0]
  const comparing = list.find(f => f.id === compare && f.id !== selected.id && f.kind === 'image')
  const others = list.filter(f => f.kind === 'image' && f.id !== selected.id)
  const src = url(selected)
  const image = selected.kind === 'image'
  const imageClass = 'mx-auto block max-h-[clamp(10rem,100dvh-22rem,57dvh)] max-w-full rounded-[1rem] object-contain'
  const confirmRemove = confirmId === selected.id
  const removeLabel = thread ? 'Remove from chat' : 'Remove from kept files'
  const target = !thread ? 'kept file' : !image ? 'clip' : selected.origin === 'upload' ? 'upload' : 'version'
  const blocked = change.isPending || !!pending
  const from = source && (names.get(source) ?? selected.source_label)
  const controls = (
    <div className="flex min-w-0 flex-col gap-2 text-meta">
      <span className="text-ink-muted">{name} · {selected.media_type.split('/')[1]?.toUpperCase()} · {bytes(selected.bytes)}</span>
      <h4 className="line-clamp-3 text-message font-semibold wrap-anywhere">{selected.label || description[selected.origin]}</h4>
      {source && <p className="text-ink-muted">
        {from && <>From {from}</>}
        {!list.some(f => f.id === source) && <>{from && ' · '}Source removed</>}
      </p>}
      {confirmRemove ? (
        <div role="group" aria-label={removeLabel} className="flex flex-col gap-2">
          <strong>Remove {name?.toLowerCase()}?</strong>
          <p role="status" className="text-ink-muted">{removalNote(selected, files, !!thread)}</p>
          <div className="flex flex-wrap gap-2">
            <button type="button" autoFocus className={quiet} disabled={blocked}
              onClick={() => { setConfirmId(undefined); change.reset() }}>Cancel</button>
            <button type="button" className={confirm} disabled={blocked}
              onClick={() => remove(selected)}>
              {thread && !selected.kept ? 'Remove ' + bytes(selected.bytes) : removeLabel}
            </button>
          </div>
        </div>
      ) : <>
        <div className="-mx-2.5 flex flex-wrap items-center">
          {image && afterClose && actions && <>
            <Dialog.Close className={action} onClick={() => afterClose(() => actions.edit(selected))}>
              <PencilIcon /> Edit
            </Dialog.Close>
            {actions.animate && <Dialog.Close className={action} onClick={() => afterClose(() => actions.animate?.(selected))}>
              <KindIcon kind="video" /> Animate
            </Dialog.Close>}
          </>}
          {image && others.length > 0 && thread && <>
            {comparing && <label className="ms-2">Left
              <select className="ms-1 min-h-11 cursor-pointer rounded-row bg-paper px-2" value={comparing.id} onChange={e => setCompare(e.target.value)}>
                {others.map(f => <option key={f.id} value={f.id}>{names.get(f.id)}</option>)}
              </select>
            </label>}
            <button type="button" aria-pressed={!!comparing} className={action}
              onClick={() => setCompare(comparing ? undefined : (others.find(f => f.id === source) ?? others[0]).id)}>
              {comparing ? 'Single view' : 'Compare'}
            </button>
          </>}
          <Download src={src} picture={selected} />
          {thread && (selected.kept
            ? <span role="status" className={action}><TickIcon /> Kept</span>
            : <button type="button" className={action} disabled={blocked}
              onClick={() => change.mutate({ type: 'keep', thread, id: selected.id })}>Keep</button>)}
          <button type="button" className={action + ' text-danger! hover:text-danger!'} disabled={blocked}
            onClick={() => setConfirmId(selected.id)}>
            <EraseIcon /> Remove {target}
          </button>
        </div>
        {thread && <p className="text-ink-muted">
          {selected.kept ? 'Kept in Settings → Storage even after the chat is deleted.' : 'Keep saves this file in Storage beyond the life of this chat.'}
        </p>}
      </>}
      {change.error && <p role="alert" className="text-danger">{storageProblem(change.error)}</p>}
    </div>
  )

  return (
    <div className="@container flex min-w-0 flex-col gap-4 tabular-nums">
      {notice}
      <div className={'grid items-center gap-4 ' + (!comparing ? '@min-[36rem]:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]' : '')}>
        <div className={'grid min-h-24 items-center gap-2 ' + (comparing ? 'grid-cols-2' : 'grid-cols-1')}>
          {comparing && <ZoomPicture src={url(comparing)} alt={names.get(comparing.id) ?? 'Picture'} className={imageClass} />}
          {image ? <ZoomPicture src={src} alt={label && selected.id === initial ? label : name ?? 'Picture'} className={imageClass} />
            : <video key={src} controls playsInline preload="metadata" src={src} className={imageClass} aria-label={name} />}
        </div>
        {controls}
      </div>
      {(list.length > 1 || !initial) && (
        <div className="grid grid-cols-2 gap-2 @min-[36rem]:grid-cols-4" role="group" aria-label="Versions">
          {list.map(file => (
            <button type="button" key={file.id} aria-pressed={file.id === selected.id} aria-label={names.get(file.id)}
              className="flex min-w-0 cursor-pointer flex-col items-center gap-1 rounded-row p-1.5 text-meta hover:bg-ink/5 aria-pressed:bg-paper aria-pressed:font-semibold aria-pressed:ring-[0.1rem] aria-pressed:ring-ink"
              onClick={() => {
                select(file.id)
                if (file.kind === 'video' || compare === file.id) setCompare(undefined)
                setConfirmId(undefined)
                change.reset()
              }}
              disabled={change.isPending}
            >
              <MediaThumb file={file} files={list} url={url} />
              <span className="mt-0.5 max-w-full truncate">{names.get(file.id)}</span>
              <span className="font-normal text-ink-muted">{bytes(file.bytes)}</span>
            </button>
          ))}
        </div>
      )}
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
