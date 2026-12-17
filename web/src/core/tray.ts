import { isPictureType, MOST_PICTURES, pictureIntent } from './pictures'
import type { Attachment, EditRegion, PictureIntent } from './types'

export const TOO_MANY = `A message can carry ${MOST_PICTURES} pictures at most.`
export const NOT_A_PICTURE = 'Only JPEG, PNG and WebP pictures can be attached.'
export const UNREADABLE = "That picture couldn't be read."
export const UPLOAD_FAILED = "A picture didn't upload. Try it again, or remove it."
export const ONE_FRAME = 'Animate one picture at a time. Remove the other pictures first.'

/**
 * The pictures of messages sent from this page, by attachment id: drawn from the file on
 * this device until the backend's copy is ready to take its place (`release`), so a
 * message just sent shows its pictures at once.
 */
export class LocalPictures {
  private readonly urls = new Map<string, string>()
  private readonly listeners = new Set<() => void>()
  private readonly revoke: (url: string) => void

  constructor(revoke: (url: string) => void = (url) => URL.revokeObjectURL(url)) {
    this.revoke = revoke
  }

  get = (id: string): string | undefined => this.urls.get(id)

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  keep(id: string, url: string): void {
    this.urls.set(id, url)
    this.emit()
  }

  /** Gives `id`'s URL back, still drawing (a message not taken returns to its tray). */
  handBack(id: string): void {
    if (this.urls.delete(id)) this.emit()
  }

  /** The backend's copy of `id` is drawn now: the file on this device is let go. */
  release(id: string): void {
    const url = this.urls.get(id)
    if (url === undefined) return
    this.urls.delete(id)
    this.revoke(url)
    this.emit()
  }

  private emit(): void {
    for (const listener of this.listeners) listener()
  }
}

/** A picture in the tray: on its way up (`uploading`), uploaded (`ready`), or not uploaded (`failed`). */
export interface TrayPicture extends PictureIntent {
  key: number
  /** A local preview URL, or an existing attachment in this conversation. */
  url: string
  state: 'uploading' | 'ready' | 'failed'
  /** The attachment the backend keeps, once uploaded. */
  attachment: Attachment | null
}

export interface TrayHooks {
  /** The chat the pictures go to; on the new-chat screen it is made with the first picture. */
  chat: () => Promise<string>
  /** The picture as uploaded (pictures.ts). Throws when the file is not a picture it can read. */
  prepare: (file: File) => Promise<Blob>
  upload: (threadId: string, picture: Blob) => Promise<Attachment>
  /** A URL that draws `file` on this page; `revoke` lets it go. */
  preview: (file: Blob) => string
  revoke: (url: string) => void
  /** Says why a picture was not attached, in one line under the message box. */
  notice: (line: string) => void
  /** Where the pictures of a sent message are drawn from until the backend's copy is. */
  local: LocalPictures
}

/**
 * The pictures attached to the message being written: at most `MOST_PICTURES`, of the
 * types a message takes. Each uploads as it is attached (made smaller first where it is
 * large); one that fails says so on its thumbnail and can be tried again or removed. The
 * message can be sent once every picture is uploaded (`ready`).
 */
export class Tray {
  private pictures: TrayPicture[] = []
  private readonly files = new Map<number, File>()
  private readonly listeners = new Set<() => void>()
  private readonly hooks: TrayHooks
  private lastKey = 0

  constructor(hooks: TrayHooks) {
    this.hooks = hooks
  }

  current = (): readonly TrayPicture[] => this.pictures

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  /** True while a picture is still uploading or did not upload: the message waits. */
  get waiting(): boolean {
    return this.pictures.some((picture) => picture.state !== 'ready')
  }

  /**
   * Attaches `files`: the pictures among them, up to `MOST_PICTURES` in all. A file of
   * another type, or one past the most, is not attached, and the line says why.
   */
  add(files: File[]): void {
    if (this.pictures[0]?.animate) {
      this.hooks.notice(ONE_FRAME)
      return
    }
    const pictures = files.filter((file) => isPictureType(file.type))
    const room = MOST_PICTURES - this.pictures.length
    if (pictures.length > room) this.hooks.notice(TOO_MANY)
    else if (pictures.length < files.length) this.hooks.notice(NOT_A_PICTURE)
    const taken = pictures.slice(0, Math.max(room, 0))
    if (taken.length === 0) return
    const added = taken.map((file) => {
      const key = ++this.lastKey
      this.files.set(key, file)
      return { key, url: this.hooks.preview(file), state: 'uploading', attachment: null } satisfies TrayPicture
    })
    this.set([...this.pictures, ...added])
    for (const picture of added) void this.upload(picture.key)
  }

  remove(key: number): void {
    const picture = this.find(key)
    if (!picture) return
    if (this.files.delete(key)) this.hooks.revoke(picture.url)
    this.set(this.pictures.filter((p) => p.key !== key))
  }

  /** Reuse an immutable chat picture without re-uploading or owning its URL. */
  reuse(attachment: Attachment, url: string, action: 'edit' | 'animate' = 'edit'): void {
    const existing = this.pictures.find(p => p.attachment?.id === attachment.id)
    if (action === 'animate' && this.pictures.length > (existing ? 1 : 0)) {
      this.hooks.notice(ONE_FRAME)
      return
    }
    if (existing) {
      if (action === 'animate') this.animate()
      else this.edit(existing.key, existing.region)
      return
    }
    if (this.pictures.length >= MOST_PICTURES) {
      this.hooks.notice(TOO_MANY)
      return
    }
    const key = ++this.lastKey
    const source: TrayPicture = { key, url, attachment, state: 'ready' }
    if (action === 'animate') this.set([{ ...source, animate: true }])
    else this.select(source)
  }

  animate(): void {
    if (this.pictures.length !== 1) return
    this.set([{ ...this.pictures[0], animate: true, edit: undefined, region: undefined }])
  }

  /** Keep the source first. Each region belongs only to the picture it was drawn on. */
  edit(key: number, region?: EditRegion): void {
    const picture = this.find(key)
    if (picture) this.select(picture, region)
  }

  private select(source: TrayPicture, region?: EditRegion): void {
    const references = this.pictures
      .filter(p => p.key !== source.key)
      .map(p => p.edit || p.animate ? { ...p, animate: undefined, edit: undefined, region: undefined } : p)
    this.set([{ ...source, animate: undefined, edit: true, region }, ...references])
  }

  stopEditing(): void {
    const source = this.pictures[0]
    if (source) this.update(source.key, { animate: undefined, edit: undefined, region: undefined })
  }

  /** Uploads a picture that did not upload again. */
  retry(key: number): void {
    if (this.find(key)?.state !== 'failed') return
    this.update(key, { state: 'uploading' })
    void this.upload(key)
  }

  /**
   * Empties the tray for a message being sent: its attachments, in order. Their pictures
   * are drawn from this device until the backend's copies are (`LocalPictures`).
   * `putBack` returns them to the tray, as they were, when the message is not taken.
   */
  take(): PictureIntent & { attachments: Attachment[]; putBack: () => void } {
    const taken = this.pictures
    const files = new Map(this.files)
    const attachments = taken.flatMap((picture) => (picture.attachment ? [picture.attachment] : []))
    for (const picture of taken) {
      if (picture.attachment && files.has(picture.key)) this.hooks.local.keep(picture.attachment.id, picture.url)
    }
    this.files.clear()
    this.set([])
    return {
      attachments,
      ...pictureIntent(taken[0]),
      putBack: () => {
        for (const [key, file] of files) this.files.set(key, file)
        for (const picture of taken) {
          if (picture.attachment && files.has(picture.key)) this.hooks.local.handBack(picture.attachment.id)
        }
        this.set([...taken, ...this.pictures])
      },
    }
  }

  /** Lets every picture still in the tray go (the message box is gone). */
  clear(): void {
    for (const picture of this.pictures) {
      if (this.files.has(picture.key)) this.hooks.revoke(picture.url)
    }
    this.files.clear()
    this.set([])
  }

  private async upload(key: number): Promise<void> {
    const file = this.files.get(key)
    if (!file) return
    let picture: Blob
    try {
      picture = await this.hooks.prepare(file)
    } catch {
      if (!this.find(key)) return
      this.hooks.notice(UNREADABLE)
      this.remove(key)
      return
    }
    try {
      const threadId = await this.hooks.chat()
      const attachment = await this.hooks.upload(threadId, picture)
      this.update(key, { state: 'ready', attachment })
    } catch {
      if (!this.find(key)) return
      this.update(key, { state: 'failed' })
      this.hooks.notice(UPLOAD_FAILED)
    }
  }

  private find(key: number): TrayPicture | undefined {
    return this.pictures.find((picture) => picture.key === key)
  }

  /** Changes a picture still in the tray; one removed meanwhile is left as it is. */
  private update(key: number, change: Partial<TrayPicture>): void {
    if (!this.find(key)) return
    this.set(this.pictures.map((picture) => (picture.key === key ? { ...picture, ...change } : picture)))
  }

  private set(pictures: TrayPicture[]): void {
    this.pictures = pictures
    for (const listener of this.listeners) listener()
  }
}
