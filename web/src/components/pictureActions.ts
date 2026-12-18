import { createContext, type RefObject } from 'react'
import type { Attachment, Turn } from '../core/types'

/** Scoped to a single conversation. An edit never moves a picture between chats. */
export const PictureActions = createContext<{
  home?: RefObject<HTMLElement | null>
  turns: Turn[]
  edit: (attachment: Attachment) => void
  animate?: (attachment: Attachment) => void
} | null>(null)
