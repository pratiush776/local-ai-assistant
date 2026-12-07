import type { TrayPicture } from '../core/tray'
import { CloseIcon, RetryIcon } from './Icons'

interface Props {
  pictures: readonly TrayPicture[]
  onRemove: (key: number) => void
  onRetry: (key: number) => void
}

/**
 * The pictures attached to the message being written, as small thumbnails in a row above
 * the field, wrapping where the box is narrow. Each arrives with a short fade and grows a
 * little into place. One still uploading ebbs (muted where motion is reduced); one that
 * did not upload is dimmed under a button to try it again. Each has its remove button.
 */
export function PictureTray({ pictures, onRemove, onRetry }: Props) {
  return (
    <ul aria-label="Attached pictures" className="flex flex-wrap gap-3 pt-2.5 pr-3">
      {pictures.map((picture, index) => {
        const n = index + 1
        const uploading = picture.state === 'uploading'
        const failed = picture.state === 'failed'
        return (
          <li
            key={picture.key}
            aria-busy={uploading || undefined}
            className="relative size-16 shrink-0 transition-[opacity,scale] duration-(--motion-fast) ease-out starting:scale-96 starting:opacity-0"
          >
            <img
              src={picture.url}
              alt={`Picture ${n}${uploading ? ', uploading' : failed ? ", didn't upload" : ''}`}
              className={`size-full rounded-row border border-rule object-cover ${
                uploading ? 'animate-ebb motion-reduce:animate-none motion-reduce:opacity-60' : ''
              } ${failed ? 'opacity-40' : ''}`}
            />
            {failed && (
              <button
                type="button"
                aria-label={`Try picture ${n} again`}
                onClick={() => onRetry(picture.key)}
                className="absolute inset-0 grid cursor-pointer place-items-center rounded-row text-ink"
              >
                <span className="grid size-8 place-items-center rounded-full border border-rule bg-paper">
                  <RetryIcon />
                </span>
              </button>
            )}
            {/* A full-size target centred on the picture's corner; the circle drawn in it is small. */}
            <button
              type="button"
              aria-label={`Remove picture ${n}`}
              onClick={() => onRemove(picture.key)}
              className="absolute -top-3 -right-3 grid size-11 cursor-pointer place-items-center rounded-full"
            >
              <span className="grid size-6 place-items-center rounded-full border border-rule bg-paper text-ink [&_svg]:size-3">
                <CloseIcon />
              </span>
            </button>
          </li>
        )
      })}
    </ul>
  )
}
