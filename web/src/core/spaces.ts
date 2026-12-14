import { REFUSED_LINE } from './apps'
import type { ChangeOutcome } from './hand'
import type { Look } from './looks'
import type { OpenKnowledge, Ref } from './types'

/*
 * Knowledge's spaces (web/API.md, "Spaces"): an area of the person's life, its name and
 * what it is for, that memories, people and files are filed into by hand. The words of its
 * tab, of a space opened and of filing, and the lines of a refusal. Drawn by
 * components/SpacesApp.tsx and components/KnowledgeApp.tsx.
 */

/** Knowledge's tab of spaces, the one tab whose search reads its own items alone. */
export const SPACES_TAB = 'spaces'

/** The way back from a space opened from the Spaces tab, or from a search of it. */
export const SPACES_LABEL = 'Spaces'

/** Whether `look` is on Knowledge's Spaces tab, or a search made from it. */
export function onSpacesTab(look: Look): boolean {
  const { list } = look
  if (look.app !== 'knowledge') return false
  return ('tab' in list && list.tab === SPACES_TAB) || ('q' in list && list.from === SPACES_TAB)
}

/** The search box's name and placeholder on the Spaces tab. */
export const SEARCH_SPACES = 'Search spaces'

/** The control that makes a space, on the search box's row of the Spaces tab, and its form. */
export const NEW_SPACE = 'New space'
/** At the end of a thing's list of spaces: makes a space and files the thing into it. */
export const NEW_SPACE_MORE = 'New space…'
/** On a memory, a person or a file opened: opens its list of spaces. */
export const ADD_TO_SPACE = 'Add to a space'

/** The fields of a space's form, as the backend names them. */
export interface SpaceFields {
  name: string
  description: string
}

/** The labels of the form's two fields. */
export const NAME_LABEL = 'Name'
export const ABOUT_LABEL = "What it's for"

/** The most characters a space's name and what it is for may have (web/API.md). */
export const MOST_NAME_CHARS = 60
export const MOST_ABOUT_CHARS = 500

/** The confirm before a space is deleted, in its foot. */
export const DELETE_QUESTION = "Delete this space? What's filed in it stays in Knowledge."

/** The headings of the groups of what is filed in a space opened, by the kind of their things. */
export const GROUP_HEADING: Record<string, string> = { person: 'People', memory: 'Memories', file: 'Files' }

/** The ids the focus is handed to: the New space control, a thing's Add to a space, a space's Edit. */
export const NEW_SPACE_ID = 'new-space'
export const ADD_TO_SPACE_ID = 'add-to-space'
export const SPACE_EDIT_ID = 'space-edit'

/** The fields' ids of the one space form open: the Spaces tab's, a thing's list's, or a space's edit. */
export const spaceFieldId = (form: string) => (name: string) => `${form}-${name}`

/** Characters as the backend counts them: by code point. */
const length = (text: string) => [...text].length

/** The spaces a memory, a person or a file opened is filed in, by their refs ("Spaces", web/API.md). */
export function spacesHolding(item: OpenKnowledge): Ref[] {
  return item.sections.flatMap((section) =>
    section.blocks.flatMap((block) =>
      block.type === 'links' ? block.items.filter((each) => each.ref.kind === 'space').map((each) => each.ref) : [],
    ),
  )
}

/** The fields of a space opened, as its form starts from: its name, and what it is for ("What it's for"). */
export function fieldsOf(space: OpenKnowledge): SpaceFields {
  const about = space.sections.find((section) => section.heading === ABOUT_LABEL)?.blocks[0]
  return { name: space.title, description: about?.type === 'text' ? about.text : '' }
}

/**
 * Why a space was not made or changed, as the line under its form or in its foot, by the
 * refusal's word (web/API.md; `null` when the backend was not reached): words it can not
 * take (`text`: no name, a name or what it is for too long, by what was `sent`, the field
 * flagged), a name another space has, the space as it was (the form closes, saying nothing),
 * the space changed meanwhile or gone (the foot closes: the space is read again), the three
 * refusals of any hand change, and anything else.
 */
export function refusedSpace(
  action: 'make' | 'edit' | 'archive' | 'restore' | 'delete',
  word: string | null,
  sent?: SpaceFields,
): ChangeOutcome {
  const line = (said: string, field?: keyof SpaceFields): ChangeOutcome =>
    field === undefined ? { done: false, line: said, close: false } : { done: false, line: said, close: false, field }
  switch (word) {
    case 'text': {
      const name = sent?.name.trim() ?? ''
      if (name === '') return line('A space needs a name.', 'name')
      if (length(name) > MOST_NAME_CHARS) return line(`A name can be ${MOST_NAME_CHARS} characters at most.`, 'name')
      if (length(sent?.description.trim() ?? '') > MOST_ABOUT_CHARS) {
        return line(`What it's for can be ${MOST_ABOUT_CHARS} characters at most.`, 'description')
      }
      return line('A name is one line of words.', 'name')
    }
    case 'exists':
      return line("There's already a space with that name.", 'name')
    case 'unchanged':
      return { done: false, line: null, close: true }
    case 'changed':
      return { done: false, line: 'This space just changed. Look at it again.', close: true }
    case 'not_found':
      return { done: false, line: 'This space is no longer there.', close: true }
    case 'waiting':
    case 'busy':
    case 'away':
      return line(REFUSED_LINE[word])
    default:
      if (action === 'make' || action === 'edit') return line("Couldn't save that just now.")
      return line(action === 'delete' ? "Couldn't delete that just now." : "Couldn't change that just now.")
  }
}

/**
 * Why a thing was not filed into a space or taken out, by the refusal's word: the space
 * changed meanwhile (archived, gone, or it holds the thing already, or no longer), the
 * thing gone, the three refusals of any hand change, and anything else.
 */
export function refusedFiling(word: string | null): ChangeOutcome {
  const line = (said: string): ChangeOutcome => ({ done: false, line: said, close: false })
  switch (word) {
    case 'changed':
      return line('This space just changed. Look at it again.')
    case 'not_found':
      return line('That is no longer there.')
    case 'waiting':
    case 'busy':
    case 'away':
      return line(REFUSED_LINE[word])
    default:
      return line("Couldn't change that just now.")
  }
}
