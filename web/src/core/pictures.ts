import type { Attachment, PictureIntent, Turn } from './types'

/** Copy only the explicit operation, never an edit selection into an animation. */
export function pictureIntent(source?: PictureIntent): PictureIntent {
  if (source?.animate) return { animate: true }
  if (source?.edit) return { edit: true, region: source.region }
  return {}
}

/** Reconstruct only the chain leading to this revision, excluding secondary references. */
export function pictureHistory(
  result: Attachment,
  parent: string | undefined,
  turns: Pick<Turn, 'user_attachments' | 'reply_attachments' | 'jobs'>[],
): Attachment[] {
  const versions = [result]
  if (!parent) return versions
  const pictures = new Map<string, Attachment>()
  const parents = new Map<string, string>()
  for (const turn of turns) {
    for (const item of [...turn.user_attachments, ...turn.reply_attachments]) {
      if (item.kind === 'image') pictures.set(item.id, item)
    }
    for (const job of turn.jobs) {
      if (job.kind !== 'picture' || !job.attachment) continue
      pictures.set(job.attachment.id, job.attachment)
      if (job.source_ids?.[0]) parents.set(job.attachment.id, job.source_ids[0])
    }
  }
  pictures.delete(result.id)
  while (parent) {
    const picture = pictures.get(parent)
    if (!picture) break
    versions.push(picture)
    pictures.delete(parent)
    parent = parents.get(parent)
  }
  return versions.reverse()
}

/** Keep ordinary camera photos intact for editing and respect the upload limit. */
export const LONGEST_SIDE = 4096
export const LARGEST_BYTES = 5 * 1024 * 1024

/** The pictures a message takes, by their type. */
export const PICTURE_TYPES = ['image/jpeg', 'image/png', 'image/webp'] as const

/** The most pictures one message carries. */
export const MOST_PICTURES = 4

export const isPictureType = (type: string): boolean => (PICTURE_TYPES as readonly string[]).includes(type)

/**
 * The size a picture of `width` by `height` pixels and `bytes` bytes is uploaded at, or
 * `null` when it goes as it is.
 */
export function shrunkSize(width: number, height: number, bytes: number): { width: number; height: number } | null {
  const longer = Math.max(width, height)
  if (longer <= LONGEST_SIDE && bytes <= LARGEST_BYTES) return null
  // A large file whose sides are short already keeps its size; it is only saved again.
  const scale = Math.min(1, LONGEST_SIDE / longer)
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) }
}

/**
 * Preserve transparency on oversized WebP and PNG files. Each size is drawn from the
 * original bitmap so compression artifacts do not accumulate.
 */
export async function preparePicture(file: Blob): Promise<Blob> {
  const bitmap = await createImageBitmap(file)
  try {
    const size = shrunkSize(bitmap.width, bitmap.height, file.size)
    if (size === null) return file
    const canvas = document.createElement('canvas')
    const context = canvas.getContext('2d')
    if (!context) throw new Error('no canvas to draw the picture on')
    const type = file.type === 'image/jpeg' ? 'image/jpeg' : 'image/webp'
    for (let scale = 1; scale > 0.05; scale *= 0.8) {
      canvas.width = Math.max(1, Math.round(size.width * scale))
      canvas.height = Math.max(1, Math.round(size.height * scale))
      context.drawImage(bitmap, 0, 0, canvas.width, canvas.height)
      const result = await new Promise<Blob>((resolve, reject) => {
        canvas.toBlob(
          (blob) => (blob ? resolve(blob) : reject(new Error('the picture could not be saved again'))),
          type,
          0.93,
        )
      })
      if (result.size <= LARGEST_BYTES) return result
    }
    throw new Error('the picture could not fit the upload limit')
  } finally {
    bitmap.close()
  }
}
