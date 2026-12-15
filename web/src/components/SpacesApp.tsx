import type { ChangeOutcome } from '../core/hand'
import { ABOUT_LABEL, NAME_LABEL, spaceFieldId, type SpaceFields } from '../core/spaces'
import type { Ref } from '../core/types'
import { RowEdit, type RowField } from './RowEdit'

/*
 * Knowledge's spaces in the island (web/API.md, "Spaces"): the changes of spaces made by
 * hand, and the form that makes one in place on the Spaces tab. A space opened, and the
 * screens that add to it, edit it or set a thing's spaces, are Knowledge's pages
 * (KnowledgePage.tsx). Every change goes through the island's hand changes
 * (useHandChanges), which say how it was taken.
 */

/** The changes of spaces made by hand, each answered with how it was taken. */
export interface SpaceChanges {
  /** The space open edited (`fields`), archived, brought back or deleted. */
  change: (action: 'edit' | 'archive' | 'restore' | 'delete', fields?: SpaceFields) => Promise<ChangeOutcome>
  /** The thing `thing` (a memory, a person, a file) filed into the space `space`, or taken out. */
  file: (thing: Ref, space: Ref, action: 'file' | 'unfile') => Promise<ChangeOutcome>
  /** The things `things` added to the space `space` at once. */
  add: (space: Ref, things: Ref[]) => Promise<ChangeOutcome>
  /** The spaces the thing `thing` is in set to `spaces` at once. */
  place: (thing: Ref, spaces: Ref[]) => Promise<ChangeOutcome>
  /** A space made of the person's fields, with its ref once made (`made`). */
  make: (fields: SpaceFields) => Promise<ChangeOutcome & { made?: Ref }>
}

const FIELDS: readonly RowField<SpaceFields>[] = [
  { name: 'name', label: NAME_LABEL, type: 'text' },
  { name: 'description', label: ABOUT_LABEL, type: 'text' },
]
const EMPTY: SpaceFields = { name: '', description: '' }

/**
 * A space's form, in place (RowEdit): its name and what it is for, "Save" and "Cancel",
 * the line of a refusal under them. Enter saves; Escape cancels and leaves the island open.
 * `form` names the one form open (its fields' ids); `start` is the space as it is, or empty
 * for a new one.
 */
export function SpaceForm({
  form,
  label,
  start = EMPTY,
  onSave,
  onCancel,
}: {
  form: string
  label: string
  start?: SpaceFields
  onSave: (fields: SpaceFields) => Promise<ChangeOutcome>
  onCancel: () => void
}) {
  return (
    <RowEdit<SpaceFields>
      label={label}
      fields={FIELDS}
      start={start}
      fieldId={spaceFieldId(form)}
      onChange={(_, fields) => onSave(fields ?? start)}
      onCancel={onCancel}
    />
  )
}
