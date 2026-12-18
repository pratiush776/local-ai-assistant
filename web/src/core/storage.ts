import type { Attachment } from './types'

export interface Media extends Attachment {
  kind: 'image' | 'video'
  origin: 'upload' | 'generation' | 'edit' | 'video' | 'kept'
  bytes: number
  source_ids: string[]
  root_id?: string
  /** Permanent names survive deletion of a previous edit. Kept files omit lineage. */
  version?: string
  label?: string
  source_label?: string
  duration_s?: number
  kept: boolean
  created_at: string
}

export interface ChatStorage {
  thread_id: string
  title: string
  pinned: boolean
  expires_at: string | null
  extracted: boolean
  bytes: number
  files: Media[]
}

export interface Pressure {
  free_bytes: number
  low_space: boolean
}

export interface Usage extends Pressure {
  total_bytes: number
  media_bytes: number
  knowledge_bytes: number
  temporary_bytes: number
  models_bytes: number
  other_bytes: number
  /** Bytes held only by Keep. An original linked in both places counts once. */
  kept_bytes: number
  threads: ChatStorage[]
  kept: Media[]
}

/** Models can be orders of magnitude larger than the media a person can
 * clean up. Scale the media bar to this group, not the entire disk. */
export function mediaTotals(chats: ChatStorage[]) {
  const totals = { upload: 0, generation: 0, edit: 0, video: 0, kept: 0 }
  for (const chat of chats) {
    for (const file of chat.files) totals[file.origin] += file.bytes
  }
  return totals
}

export class StorageError extends Error {
  readonly status: number
  constructor(status: number) {
    super('Storage request failed')
    this.status = status
  }
}

/** Media stays on this profile. No path or prompt is needed to review it. */
export function storageApi(url: (path: string) => string) {
  const root = '/v0/storage'
  const thread = (id: string) => root + '/threads/' + encodeURIComponent(id)
  const file = (id: string, media: string) => thread(id) + '/files/' + encodeURIComponent(media)
  const kept = (media: string) => root + '/kept/' + encodeURIComponent(media)
  async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
    const res = await fetch(url(path), { cache: 'no-store', signal })
    if (!res.ok) throw new StorageError(res.status)
    return res.json()
  }
  async function change(path: string, method: 'PUT' | 'DELETE', body?: { pinned: boolean }) {
    const res = await fetch(url(path), {
      method,
      ...(body && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
    })
    if (res.status !== 204) throw new StorageError(res.status)
  }
  return {
    usage: (signal?: AbortSignal) => get<Usage>(root, signal),
    pressure: (signal?: AbortSignal) => get<Pressure>(root + '/pressure', signal),
    thread: (id: string, signal?: AbortSignal) => get<ChatStorage>(thread(id), signal),
    pin: (id: string, pinned: boolean) => change(thread(id) + '/pin', 'PUT', { pinned }),
    keep: (id: string, media: string) => change(file(id, media) + '/keep', 'PUT'),
    remove: (id: string, media: string) => change(file(id, media), 'DELETE'),
    unkeep: (media: string) => change(kept(media), 'DELETE'),
    keptUrl: (media: string) => url(kept(media)),
  }
}

const units = ['B', 'KB', 'MB', 'GB', 'TB']
const number = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 })
export function bytes(size: number) {
  const unit = Math.min(units.length - 1, Math.floor(Math.log10(Math.max(size, 1)) / 3))
  return number.format(size / 1000 ** unit) + ' ' + units[unit]
}

/** Collect the whole family including forks, never secondary reference photos.
 * A missing parent can still connect its surviving edits without being rendered. */
export function relatedFiles(files: Media[], id: string) {
  const neighbours = new Map<string, Set<string>>()
  for (const file of files) {
    for (const parent of [file.source_ids[0], file.root_id]) {
      if (!parent || parent === file.id) continue
      for (const [a, b] of [[file.id, parent], [parent, file.id]]) {
        if (!neighbours.has(a)) neighbours.set(a, new Set())
        neighbours.get(a)!.add(b)
      }
    }
  }
  const ids = new Set([id])
  for (const key of ids) {
    for (const adjacent of neighbours.get(key) ?? []) ids.add(adjacent)
  }
  return files.filter(file => ids.has(file.id))
}

const names = { upload: 'Original', generation: 'Generated', edit: 'Edit', video: 'Video', kept: 'Kept file' }
/** Number peers consistently, including when editing an earlier version created a fork. */
export function fileNames(files: Media[]): Map<string, string> {
  const counts = { upload: 0, generation: 0, edit: 0, video: 0, kept: 0 }
  const namesById = new Map<string, string>()
  for (const { id, origin, version } of files) {
    const n = ++counts[origin]
    namesById.set(id, version || names[origin] + (n > 1 || origin === 'edit' ? ' ' + n : ''))
  }
  return namesById
}

const dateFormat = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' })

export function expiry(chat: ChatStorage, now = Date.now()) {
  if (chat.pinned) return 'Pinned'
  if (!chat.extracted) return 'Awaiting memory save'
  if (!chat.expires_at) return 'No expiry scheduled'
  const expires = new Date(chat.expires_at)
  const days = Math.ceil((expires.getTime() - now) / 86_400_000)
  if (days <= 0) return 'Eligible for deletion'
  if (days <= 30) return days === 1 ? '1 day until deletion' : days + ' days until deletion'
  return 'Expires ' + dateFormat.format(expires)
}
