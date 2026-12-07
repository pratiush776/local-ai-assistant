/**
 * A picture is made ready for upload here, in the page: one whose longer side is over
 * `LONGEST_SIDE` pixels, or whose file is over `LARGEST_BYTES`, is drawn at `LONGEST_SIDE`
 * on its longer side and saved again as JPEG; any other goes as it is.
 */

/** The longer side a picture is drawn at when it is made smaller, in pixels. */
export const LONGEST_SIDE = 1568

/** The largest file that goes as it is: 2 MB. */
export const LARGEST_BYTES = 2 * 1024 * 1024

/** The quality a picture made smaller is saved at, as JPEG. */
export const JPEG_QUALITY = 0.85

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
 * The picture as it is uploaded: `file` itself, or drawn smaller and saved as JPEG (on
 * white, as JPEG has no transparency). Throws when the file can not be read as a picture.
 */
export async function preparePicture(file: Blob): Promise<Blob> {
  const bitmap = await createImageBitmap(file)
  try {
    const size = shrunkSize(bitmap.width, bitmap.height, file.size)
    if (size === null) return file
    const canvas = document.createElement('canvas')
    canvas.width = size.width
    canvas.height = size.height
    const context = canvas.getContext('2d')
    if (!context) throw new Error('no canvas to draw the picture on')
    context.fillStyle = 'white'
    context.fillRect(0, 0, size.width, size.height)
    context.drawImage(bitmap, 0, 0, size.width, size.height)
    return await new Promise<Blob>((resolve, reject) => {
      canvas.toBlob(
        (blob) => (blob ? resolve(blob) : reject(new Error('the picture could not be saved again'))),
        'image/jpeg',
        JPEG_QUALITY,
      )
    })
  } finally {
    bitmap.close()
  }
}
