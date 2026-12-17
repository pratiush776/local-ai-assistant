import type { TrayPicture } from '../core/tray'
import type { EditRegion } from '../core/types'
import { CloseIcon, KindIcon, PencilIcon, RetryIcon } from './Icons'
import { RegionPicker } from './RegionPicker'

interface Props {
  pictures: readonly TrayPicture[]
  onRemove: (key: number) => void
  onRetry: (key: number) => void
  onEdit: (key: number, region?: EditRegion) => void
  onStopEditing: () => void
  onAnimate?: () => void
}

/**
 * The pictures attached to the message being written, as small thumbnails in a row above
 * the field, wrapping where the box is narrow. Each arrives with a short fade and grows a
 * little into place. One still uploading ebbs (muted where motion is reduced); one that
 * did not upload is dimmed under a button to try it again. Each has its remove button.
 */
export function PictureTray({ pictures, onRemove, onRetry, onEdit, onStopEditing, onAnimate }: Props) {
  const first = pictures[0]
  const refs = pictures.length - 1
  return (
    <>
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
            <button
              type="button"
              disabled={failed}
              aria-label={`Edit picture ${n}`}
              aria-pressed={picture.edit === true}
              title={picture.edit ? 'Stop editing' : 'Edit this picture'}
              onClick={() => picture.edit ? onStopEditing() : onEdit(picture.key)}
              className="size-full cursor-pointer rounded-row aria-pressed:ring-2 aria-pressed:ring-ink aria-pressed:ring-offset-2"
            >
              <img
                src={picture.url}
                alt={`Picture ${n}${uploading ? ', uploading' : failed ? ", didn't upload" : ''}`}
                className={`size-full rounded-row border border-rule object-cover ${
                  uploading ? 'animate-ebb motion-reduce:animate-none motion-reduce:opacity-60' : ''
                } ${failed ? 'opacity-40' : ''}`}
              />
            </button>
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
    <div className="flex flex-wrap items-center gap-x-3 pt-1 text-meta text-ink-muted">
      <button
        type="button"
        disabled={first.state === 'failed'}
        onClick={() => first.edit ? onStopEditing() : onEdit(first.key)}
        className="flex min-h-11 cursor-pointer items-center gap-1.5 font-semibold text-ink"
      >
        {first.edit ? <CloseIcon /> : <PencilIcon />}
        {first.edit ? 'Stop editing' : 'Edit'}
        {refs > 0 && ' picture 1'}
      </button>
      {!first.animate && (
        <RegionPicker
          key={first.key}
          source={first}
          onSelect={region => onEdit(first.key, region)}
        />
      )}
      {refs === 0 && onAnimate && (
        <button
          type="button"
          disabled={first.state === 'failed'}
          aria-pressed={first.animate === true}
          onClick={first.animate ? onStopEditing : onAnimate}
          className="flex min-h-11 cursor-pointer items-center gap-1.5 font-semibold text-ink"
        >
          {first.animate ? <CloseIcon /> : <KindIcon kind="video" />}
          {first.animate ? 'Stop animating' : 'Animate'}
        </button>
      )}
      {first.animate && <span>4 seconds by default</span>}
      {first.edit && refs > 0 && <span>{refs} {refs === 1 ? 'reference' : 'references'}</span>}
    </div>
    </>
  )
}
