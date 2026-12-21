import type { Look } from './looks'

export const PROFILE = ['desktop-profile']
export const OWNER = ['owner']
export const MEETING = ['meeting']
export const ABOUT_TAB = 'about-me'

export interface OwnerNote {
  id: string
  kind: 'name' | 'interest' | 'project' | 'routine' | 'preference' | 'fact' | 'tomorrow'
  text: string
  source: string
  evidence?: string[]
  previous?: string | null
  state: 'pending' | 'saved'
  revision: number
  turn_id?: string | null
  memory_id?: string | null
  spaces?: string[]
  undoable?: boolean
  day?: string
  day_label?: string
  detail?: string
}

export interface NoteChange {
  action: 'save' | 'edit' | 'dismiss' | 'forget' | 'undo' | 'link'
  revision: number
  text?: string
  space_id?: string
}

export type IntroField = 'name' | 'project' | 'routine' | 'preference'
export type ReviewTime = 'now' | 'overnight' | 'skip'
export interface Draft {
  prompt?: string
  synthesis?: boolean
  state: 'active'
  notes: { kind: IntroField; text: string; turn_id: string }[]
  revision: number
  next: IntroField | null
  waiting: boolean
}
export interface PortraitIdea {
  id: string
  kind: Exclude<OwnerNote['kind'], 'tomorrow'>
  text: string
  evidence: string[]
  previous?: string
}

export interface PortraitSpace {
  id: string
  name: string
  description: string
  ideas: string[]
  existing: boolean
}

export interface Portrait {
  token: string
  ideas: PortraitIdea[]
  spaces: PortraitSpace[]
  limited: boolean
}

export interface PortraitChoice {
  token: string
  ideas: Pick<PortraitIdea, 'id' | 'text'>[]
  spaces: Pick<PortraitSpace, 'id' | 'name'>[]
}

export interface Reflection {
  mode: ReviewTime | null
  state: 'none' | 'queued' | 'running' | 'ready' | 'skipped' | 'failed'
  count: number
}

export interface Meeting {
  guide?: Draft | { state: 'finished' | 'declined' }
  reflection?: Reflection
  meeting: boolean
  busy: boolean
  notes: OwnerNote[]
}

export function aboutMe(look: Look | null) {
  return look?.app === 'knowledge' && 'tab' in look.list && look.list.tab === ABOUT_TAB
}

/** Start a new introduction only for a standalone, explicit request. */
export function asksForMeeting(text: string) {
  return /^(?:splash[ ,]+)?(?:(?:can|could|would) you |let[’']s )?(?:please )?(?:get to know me|start (?:an|the|my) introduction|(?:start|open) get to know me)(?:,? please)?[.!?]*$/iu
    .test(text.trim().replace(/\s+/g, ' '))
}
