import type { Attachment } from '../core/types'
import { AttachmentList } from './Attachments'

interface Props {
  threadId: string
  text: string
  attachments: Attachment[]
  /** Just sent: it rises a little into place as it fades in. */
  arriving?: boolean
  /** As the chat recorded it: its pictures come from the backend. */
  recorded?: boolean
}

const BUBBLE =
  'rounded-bubble rounded-br-tail bg-bubble px-4 py-3 text-message wrap-break-word whitespace-pre-wrap text-on-bubble'
const WIDTH = 'max-w-[84%] self-end wide:max-w-[78%]'
const ARRIVING =
  'transition-[opacity,translate] duration-(--motion-base) ease-out starting:translate-y-2 starting:opacity-0'

/**
 * Your message: a bubble, right-aligned, its tail at your side. What is attached to it sits
 * above it, at the same side; a message of pictures alone has no bubble.
 */
export function UserMessage({ threadId, text, attachments, arriving = false, recorded = false }: Props) {
  const motion = arriving ? ARRIVING : ''
  if (attachments.length === 0) return <p className={`${WIDTH} ${BUBBLE} ${motion}`}>{text}</p>
  return (
    <div className={`flex flex-col items-end gap-2 ${WIDTH} ${motion}`}>
      <AttachmentList threadId={threadId} attachments={attachments} side="person" recorded={recorded} />
      {text !== '' && <p className={BUBBLE}>{text}</p>}
    </div>
  )
}
