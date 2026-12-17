import type { ChangeOutcome } from '../core/hand'
import type { SpaceFields } from '../core/spaces'
import type { Ref } from '../core/types'

/*
 * Knowledge's spaces in the island (web/API.md, "Spaces"): the changes of spaces made by
 * hand. A space opened, and the screens that make one, add to it, edit it or set a thing's
 * spaces, are Knowledge's pages (KnowledgePage.tsx). Every change goes through the
 * island's hand changes (useHandChanges), which say how it was taken.
 */

/** The changes of spaces made by hand, each answered with how it was taken. */
export interface SpaceChanges {
  /** The space open edited (`fields`), archived, brought back or deleted. */
  change: (action: 'edit' | 'archive' | 'restore' | 'delete', fields?: SpaceFields) => Promise<ChangeOutcome>
  /** The thing `thing` (a memory, a person, a file) filed into the space `space`, or taken out. */
  file: (thing: Ref, space: Ref, action: 'file' | 'unfile') => Promise<ChangeOutcome>
  /** The things `things` added to the space `space` at once. */
  add: (space: Ref, things: Ref[]) => Promise<ChangeOutcome>
  /** Set membership to `spaces` if it still matches the original selection. */
  place: (thing: Ref, spaces: Ref[], before: Ref[]) => Promise<ChangeOutcome>
  /** A space made of the person's fields, with its ref once made (`made`). */
  make: (fields: SpaceFields) => Promise<ChangeOutcome & { made?: Ref }>
}
