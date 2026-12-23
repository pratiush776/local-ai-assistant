import type { Look } from './looks'

export const PROFILE = ['desktop-profile']
export const OWNER = ['owner']
export const ABOUT_TAB = 'about-me'

export interface OwnerNote {
  id: string
  kind: 'name' | 'interest' | 'project' | 'routine' | 'preference' | 'fact'
  text: string
  source: string
  state: 'saved'
  revision: number
  turn_id?: string | null
  memory_id?: string | null
  spaces?: string[]
  undoable?: boolean
}

export interface NoteChange {
  action: 'edit' | 'forget' | 'undo' | 'link'
  revision: number
  text?: string
  space_id?: string
}

export function aboutMe(look: Look | null) {
  return look?.app === 'knowledge' && 'tab' in look.list && look.list.tab === ABOUT_TAB
}
