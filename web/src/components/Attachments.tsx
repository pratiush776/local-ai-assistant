import { useEffect, useState, useSyncExternalStore } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import type { Attachment } from '../core/types'
import { useServices } from '../services'
import { CloseIcon } from './Icons'

interface Props {
  threadId: string
  attachments: Attachment[]
  /** Whose message they are on: the person's sit at the right, Splash's at the left. */
  side: 'person' | 'answer'
  /** The message as the chat recorded it: its pictures come from the backend from now on. */
  recorded?: boolean
}

/**
 * The files attached to a message, above its text, in their order: a picture as a
 * thumbnail that opens larger, sound as an audio player, video as a video player.
 */
export function AttachmentList({
  threadId,
  attachments,
  side,
  recorded = false,
}: Props) {
  const { api } = useServices()
  const pictures = attachments.filter((attachment) => attachment.kind === 'image')
  const sounds = attachments.filter((attachment) => attachment.kind === 'audio')
  const videos = attachments.filter((attachment) => attachment.kind === 'video')
  const label = (list: Attachment[], noun: string, attachment: Attachment) =>
    `${noun} ${list.indexOf(attachment) + 1} of ${list.length}`
  return (
    <div className={`flex max-w-full flex-wrap gap-2 ${side === 'person' ? 'justify-end' : ''}`}>
      {attachments.map((attachment) => {
        if (attachment.kind === 'image') {
          return (
            <Picture
              key={attachment.id}
              threadId={threadId}
              attachment={attachment}
              label={label(pictures, 'Picture', attachment)}
              recorded={recorded}
              square={false}
              arriving={false}
            />
          )
        }
        return (
          <MediaPlayer
            key={attachment.id}
            kind={attachment.kind}
            label={attachment.kind === 'audio' ? label(sounds, 'Sound', attachment) : label(videos, 'Video', attachment)}
            src={api.attachmentUrl(threadId, attachment.id)}
          />
        )
      })}
    </div>
  )
}

/**
 * Where a picture is drawn from: the file on this device while the page has it (a message
 * sent from here), else the backend. Once the message is recorded, the backend's copy is
 * read and made ready to draw, and only then takes the place of the file on this device, so
 * the picture does not flash as it changes source.
 */
function usePictureSource(threadId: string, id: string, recorded: boolean): string {
  const { api, pictures } = useServices()
  const local = useSyncExternalStore(pictures.subscribe, () => pictures.get(id))
  const server = api.attachmentUrl(threadId, id)
  useEffect(() => {
    if (!recorded || local === undefined) return
    let gone = false
    const ready = new Image()
    ready.src = server
    ready.decode().then(
      () => {
        if (!gone) pictures.release(id)
      },
      () => {}, // Not read: the file on this device stays.
    )
    return () => {
      gone = true
    }
  }, [recorded, local, server, pictures, id])
  return local ?? server
}

/**
 * A picture: a thumbnail of a fixed height (its box is there before the picture loads, so
 * the chat does not move), its own width (a square one's width too), rounded as a bubble.
 * One that arrives on this screen fades in once it has loaded, so its empty box never
 * shows (one that can not be loaded shows its box, as any other does). Pressed, it opens larger in a dialog over the dimmed page; Escape, the close button
 * or a press outside closes it, and the focus goes back to the thumbnail.
 */
export function Picture({
  threadId,
  attachment,
  label,
  recorded,
  square,
  arriving,
}: {
  threadId: string
  attachment: Attachment
  label: string
  recorded: boolean
  square: boolean
  arriving: boolean
}) {
  const src = usePictureSource(threadId, attachment.id, recorded)
  // Whether it came in on this screen is taken once: it keeps fading in when the chat is
  // read again and the picture is listed with the turn's attachments.
  const [fades] = useState(arriving)
  const [settled, setSettled] = useState(false)
  const hidden = fades && !settled
  return (
    <Dialog.Root>
      <Dialog.Trigger className="max-w-full cursor-pointer rounded-bubble">
        <img
          ref={(img) => {
            if (img?.complete && img.naturalWidth > 0) setSettled(true)
          }}
          onLoad={() => setSettled(true)}
          onError={() => setSettled(true)}
          src={src}
          alt={label}
          loading="lazy"
          decoding="async"
          className={`block h-36 max-w-full rounded-bubble border border-rule bg-tint object-cover ${
            square ? 'w-36' : 'w-auto min-w-16'
          } ${fades ? 'transition-opacity duration-(--motion-base) ease-out' : ''} ${hidden ? 'opacity-0' : ''}`}
        />
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 bg-bone/80 transition-opacity duration-(--motion-base) ease-out data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:opacity-0" />
        {/* Grows into place as it fades in, from its own centre; leaves the same way, faster. */}
        <Dialog.Popup className="fixed top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 transition-[opacity,scale] duration-(--motion-base) ease-out data-ending-style:scale-96 data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:scale-96 data-starting-style:opacity-0">
          <Dialog.Title className="sr-only">{label}</Dialog.Title>
          <img
            src={src}
            alt={label}
            className="block h-auto max-h-[calc(100dvh-2rem)] w-auto max-w-[calc(100vw-2rem)] rounded-panel border border-rule bg-paper object-contain"
          />
          <Dialog.Close
            aria-label="Close"
            className="absolute top-2 right-2 grid size-11 cursor-pointer place-items-center rounded-full border border-rule bg-paper text-ink"
          >
            <CloseIcon />
          </Dialog.Close>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

// Retry a failed attachment read locally, without submitting another generation request.
export function MediaPlayer({
  kind,
  label,
  src,
  tile = false,
}: {
  kind: 'audio' | 'video'
  label: string
  src: string
  tile?: boolean
}) {
  const [failed, setFailed] = useState<HTMLMediaElement | null>(null)
  const player = {
    controls: true,
    preload: 'metadata',
    'aria-label': label,
    src,
    onError: (event: React.SyntheticEvent<HTMLMediaElement>) => setFailed(event.currentTarget),
  }
  const width = kind === 'audio' ? 'max-w-80' : tile ? 'mt-1 aspect-[16/10]' : 'max-w-md'
  return (
    <div className={`grid w-full min-w-0 ${width}`}>
      {kind === 'audio' ? (
        <audio {...player} className={failed ? 'hidden' : 'w-full min-w-0'} />
      ) : (
        <video
          {...player}
          playsInline
          className={failed ? 'hidden' : `block w-full rounded-bubble border border-rule bg-tint ${tile ? 'h-full aspect-[16/10]' : 'max-h-72'}`}
        />
      )}
      {failed && (
        <div className="flex flex-wrap items-center justify-center gap-x-3 rounded-bubble border border-rule bg-tint px-3 py-1 text-meta">
          <span role="status">Couldn't play this {kind}.</span>
          <button
            type="button"
            className="min-h-11 cursor-pointer font-semibold text-ink underline underline-offset-[0.1875rem]"
            onClick={() => {
              setFailed(null)
              failed.load()
            }}
          >
            Retry {kind}
          </button>
        </div>
      )}
    </div>
  )
}
