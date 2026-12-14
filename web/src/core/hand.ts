/*
 * The foot of an item changed by hand in an app (web/API.md, "act"): a memory opened in
 * Knowledge, a draft opened in Mail. Its actions, the form where the item's words are
 * changed (`correcting`, holding what the form holds: a memory's words, a draft's fields),
 * the confirm before the item is removed (`erasing`: its Delete or Erase filled in the
 * danger colour, in place), and the confirm before a draft is sent (`confirming`). Each app writes its own words and its own lines for a refusal; the
 * steps are the same. A reminder's or an event's row edited in place (components/RowEdit.tsx),
 * and its delete confirm (components/RowControls.tsx), keep steps of their own, with the
 * same outcome and buttons.
 */

/**
 * A question the change's source asked before it goes on (Gmail's own confirmation of a
 * send), which the person answers in the foot: its id, which the answer names, and the
 * source's words, as plain text. Text from outside: never written into the chat.
 */
export interface SourceAsks {
  id: string
  text: string
  /**
   * The labels of the options, in the source's own words, when it asks a choice among a few
   * (Gmail's approval of a send: "Allow once", …); `null` for a plain yes or no. The answer
   * names an option by its position.
   */
  choices: string[] | null
}

/**
 * How a change or a removal was taken: made, or not, with the line that says why (`null`:
 * none), whether the foot closes, the field of the form the line is about, if one is, and
 * the source's own words for the refusal (`detail`: what Gmail said of a refused send), if
 * it gave any; or waiting on the person's answer to the source's question (`asks`).
 * `detail` is text from outside: shown to the person as plain text, never written into
 * the chat.
 */
export type ChangeOutcome =
  | { done: true }
  | { done: false; line: string | null; close: boolean; field?: string; detail?: string; asks?: SourceAsks }

/**
 * The foot: its actions (with the line of the last change refused, or none, and the
 * source's words for it, if any), the form of a change holding `D` (`draft`), the confirm
 * before a removal, or the confirm before a send: the app's own question, or the source's
 * (`asks`) that the send waits on. `saving` while the change, or the answer, is sent.
 */
export type Foot<D = string> =
  | { mode: 'actions'; line: string | null; detail?: string }
  | { mode: 'correcting'; draft: D; line: string | null; saving: boolean }
  | { mode: 'erasing'; line: string | null; saving: boolean }
  | { mode: 'confirming'; line: string | null; saving: boolean; asks?: SourceAsks }

export const FOOT_AT_START: Foot<never> = { mode: 'actions', line: null }

export type FootEvent<D = string> =
  /** "Correct" or "Edit": the form opens holding the item's words as they are. */
  | { type: 'correct'; text: D }
  | { type: 'edit'; draft: D }
  /** "Erase" or "Delete": the confirm takes the foot's place. */
  | { type: 'erase' }
  /** A draft's "Send": the question before it is sent takes the foot's place. */
  | { type: 'confirm' }
  /** A draft's "Send" where its source asks its own question: it is sent at once. */
  | { type: 'press' }
  /** "Cancel", "Not yet", or Escape. */
  | { type: 'cancel' }
  /** "Save", or the confirm's "Erase", "Delete" or "Send". */
  | { type: 'send' }
  | { type: 'answer'; outcome: ChangeOutcome }

/** The foot after `event`. */
export function footAfter<D>(foot: Foot<D>, event: FootEvent<D>): Foot<D> {
  switch (event.type) {
    case 'correct':
      return foot.mode === 'actions' ? { mode: 'correcting', draft: event.text, line: null, saving: false } : foot
    case 'edit':
      return foot.mode === 'correcting' && !foot.saving ? { ...foot, draft: event.draft } : foot
    case 'erase':
      return foot.mode === 'actions' ? { mode: 'erasing', line: null, saving: false } : foot
    case 'confirm':
      return foot.mode === 'actions' ? { mode: 'confirming', line: null, saving: false } : foot
    case 'press':
      return foot.mode === 'actions' ? { mode: 'confirming', line: null, saving: true } : foot
    case 'cancel':
      return foot.mode !== 'actions' && foot.saving ? foot : FOOT_AT_START
    case 'send':
      return foot.mode !== 'actions' && !foot.saving ? { ...foot, line: null, saving: true } : foot
    case 'answer': {
      const { outcome } = event
      if (outcome.done) return FOOT_AT_START
      if (outcome.asks !== undefined) return { mode: 'confirming', line: null, saving: false, asks: outcome.asks }
      if (outcome.close) {
        return outcome.detail === undefined
          ? { mode: 'actions', line: outcome.line }
          : { mode: 'actions', line: outcome.line, detail: outcome.detail }
      }
      return foot.mode === 'actions' ? foot : { ...foot, line: outcome.line, saving: false }
    }
  }
}

/** The look of the foot's buttons (web/DESIGN.md: pills; the one that does the thing is ink). */
const PILL = 'flex min-h-11 cursor-pointer items-center gap-2 rounded-full px-4.5 text-row font-semibold aria-disabled:cursor-default'
export const FILLED = `${PILL} bg-ink text-paper aria-disabled:bg-tint aria-disabled:text-ink-muted`
export const QUIET = `${PILL} bg-tint text-ink aria-disabled:text-ink-muted`
/** A Delete or an Erase asked to confirm: the same button, filled in the danger colour. */
export const DANGER = `${PILL} bg-danger text-on-danger aria-disabled:bg-tint aria-disabled:text-ink-muted`

/**
 * A button's handlers for a press that confirms, which must be a press of its own: the
 * second press of a double click and a held key's repeat are not taken (the press before
 * them put the confirm there, on the same spot or with the focus on it).
 */
export function ownPress(onPress: () => void) {
  return {
    onClick: (event: { detail: number }) => {
      if (event.detail > 1) return
      onPress()
    },
    onKeyDown: (event: { repeat: boolean; key: string; preventDefault: () => void }) => {
      if (event.repeat && (event.key === 'Enter' || event.key === ' ')) event.preventDefault()
    },
  }
}

/**
 * A keydown handler for a form, a confirm or a question in the island: while `on`, Escape
 * is its own (`onEscape`) and goes no further, so it leaves the island open. Any other key,
 * and Escape while it is not `on`, goes on as it would.
 */
export function escapeKey(onEscape: () => void, on = true) {
  return (event: { key: string; stopPropagation: () => void }) => {
    if (!on || event.key !== 'Escape') return
    event.stopPropagation()
    onEscape()
  }
}
