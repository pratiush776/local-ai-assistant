import { useState, type RefObject } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError, type ActResult, type ListQuery, type SendResult } from '../core/api'
import { APP_CLOSE_ID, failureLine, REFUSED_LINE } from '../core/apps'
import { focusAfterEventEdit, refusedEvent, type EventFields } from '../core/calendar'
import type { ChangeOutcome } from '../core/hand'
import { sendAfterAnswer } from '../core/held'
import { afterErase, ITEM_HEADING_ID, knowledgeRowId, listAfterAdding, refusedChange, refusedFile } from '../core/knowledge'
import { sameRef, type Look } from '../core/looks'
import {
  DRAFT_EDIT_ID,
  MAIL_HEADING_ID,
  mailRowId,
  refusedDraft,
  refusedSend,
  startsNewEmail,
  type DraftAction,
  type DraftFields,
} from '../core/mail'
import { focusAfterEdit, focusAfterTick, refusedReminder, type ReminderFields } from '../core/reminders'
import { refusedFiling, refusedSpace, type SpaceFields } from '../core/spaces'
import type { AppInfo, AppTab, CalendarRow, OpenDraft, ReminderRow, Ref, ShownList } from '../core/types'
import {
  addHandLine,
  invalidateRefs,
  itemQuery,
  itemsGone,
  itemsQuery,
  knowledgeChanged,
  rowsOf,
  useServices,
  waitingQuery,
} from '../services'
import { handFocusTo, handFocusToFirst } from '../theme/panel'

/** A Reminders or Calendar row's app's words for a refused change, and where the focus goes after a change. */
interface RowChange<R> {
  refused: (action: 'edit' | 'delete', word: string | null) => ChangeOutcome
  focusAfter: (after: R[] | null, row: R) => string
}
const REMINDER_CHANGE: RowChange<ReminderRow> = { refused: refusedReminder, focusAfter: focusAfterEdit }
const EVENT_CHANGE: RowChange<CalendarRow> = { refused: refusedEvent, focusAfter: focusAfterEventEdit }

/** A change held for a turn that went on too long: taken as the backend's refusal of it would be. */
const BUSY = { kind: 'refused', reason: 'busy' } as const

/**
 * The changes made by hand in a place's island (ChatApp): a reminder ticked, a reminder or an
 * event edited or deleted, a memory corrected or erased, a draft edited, deleted or sent, a
 * file added to Knowledge, a space made, edited, archived, brought back or deleted, a
 * memory, a person or a file filed into a space or taken out, several things added to a
 * space at once, and a thing's spaces set at once. Each is sent with the chat on the screen (`threadId`) and answered
 * with how it was taken; its quiet line is drawn in that chat at once, the lists it touched
 * are read again and the focus is handed on. A refusal or a failure the island says is set
 * with `setSaid`, for the look it was made on.
 * A change made while the chat's turn stands on a step's line as its answer is held until
 * that turn ends, then sent once (`sendAfterAnswer`): its control shows it being made
 * meanwhile, and a turn that goes on too long has it refused as busy.
 */
export function useHandChanges({
  place,
  threadId,
  look,
  apps,
  ask,
  shownList,
  tabs,
  island,
  show,
  setSaid,
  setArriving,
}: {
  place: string
  threadId: string | null
  look: Look
  apps: AppInfo[] | undefined
  /** What the list drawn asks for; `null` for a list the assistant showed. */
  ask: ListQuery | null
  shownList: ShownList | null
  tabs: AppTab[]
  island: RefObject<HTMLElement | null>
  show: (next: Look | null, focus: string | null) => void
  setSaid: (said: { look: Look; line: string } | null) => void
  setArriving: (key: string | null) => void
}) {
  const { api, looks, live } = useServices()
  const queryClient = useQueryClient()
  // A file is being added to Knowledge.
  const [adding, setAdding] = useState(false)

  /** Sends `send` once the chat's turn, if it stands on a step's line, has ended; else `busy` (`sendAfterAnswer`). */
  function held<T, B>(send: () => Promise<T>, busy: B): Promise<T | B> {
    return sendAfterAnswer(() => (threadId === null ? undefined : live.get(threadId)?.turn), send, busy)
  }

  /** Refused because a question waits on the item, which the page did not know of: its row is locked now. */
  function lockIfWaiting(reason: string) {
    if (reason === 'waiting') void queryClient.invalidateQueries({ queryKey: waitingQuery(api).queryKey })
  }

  /** The quiet line of a change made by hand, drawn at once in the chat on the screen. */
  function drawHandLine(result: { line: string | null; changed: Ref[] }) {
    if (result.line !== null && threadId !== null) addHandLine(queryClient, api, threadId, result.line, result.changed)
  }

  /**
   * Ticks the reminder of `row` done or not done; true once it is made. The lists of
   * reminders are read again, and the focus goes to the row that took its place (a ticked
   * row leaves its tab).
   */
  async function tick(action: 'done' | 'undone', row: ReminderRow): Promise<boolean> {
    const on = look
    setSaid(null)
    let result: ActResult
    try {
      result = await held(() => api.act(on.app, row.ref.id, action, threadId), BUSY)
    } catch {
      setSaid({ look: on, line: failureLine('list', on.app) })
      return false
    }
    if (result.kind === 'refused') {
      setSaid({ look: on, line: REFUSED_LINE[result.reason] })
      lockIfWaiting(result.reason)
      return false
    }
    drawHandLine(result)
    // A list the assistant showed is not read again: the row ticked is ticked in it here.
    if (shownList && looks.get(place) === on) {
      const ticked = shownList.rows.map((each) =>
        sameRef(each.ref, row.ref) ? { ...(each as ReminderRow), done: action === 'done' } : each,
      )
      looks.set(place, { ...on, list: { shown: { ...shownList, rows: ticked } } })
    }
    await invalidateRefs(queryClient, apps, result.changed)
    const after = ask && queryClient.getQueryData(itemsQuery(api, on.app, ask).queryKey)
    const rowsAfter = shownList ? (shownList.rows as ReminderRow[]) : after ? rowsOf<ReminderRow>(after) : null
    handFocusTo(focusAfterTick(rowsAfter, row.pos))
    return true
  }

  /**
   * Edits the item of a Reminders or a Calendar row (`row`) with the person's fields, or
   * deletes it; how it was taken (`how`: the app's words for a refusal, and where the focus
   * goes after). Made, its quiet line is drawn in the chat on the screen and the app's lists
   * are read again (a list the assistant showed, which is not read again, lets the row go).
   * A question waiting on it that the page did not know of locks its row.
   */
  async function changeRow<R extends ReminderRow | CalendarRow>(
    how: RowChange<R>,
    action: 'edit' | 'delete',
    row: R,
    fields?: Readonly<Record<string, string>>,
  ): Promise<ChangeOutcome> {
    const on = look
    setSaid(null)
    let result: ActResult
    try {
      result = await held(
        () => api.act(on.app, row.ref.id, action, threadId, undefined, fields ? { ...fields } : undefined),
        BUSY,
      )
    } catch (error) {
      return rowRefused(how, on, row, action, error instanceof ApiError ? error.error : null)
    }
    if (result.kind === 'refused') {
      lockIfWaiting(result.reason)
      return how.refused(action, result.reason)
    }
    drawHandLine(result)
    if (action === 'delete') itemsGone(queryClient, on.app, result.changed)
    looks.dropRows(result.changed)
    await rowSettled(how, on, row, result.changed)
    return { done: true }
  }

  /**
   * A change of a row's item refused (`word`): said under its form or confirm; or, when the
   * answer closes it (the item as it was, changed meanwhile, or gone), said by the island,
   * the item read again.
   */
  async function rowRefused<R extends ReminderRow | CalendarRow>(
    how: RowChange<R>,
    on: Look,
    row: R,
    action: 'edit' | 'delete',
    word: string | null,
  ) {
    const outcome = how.refused(action, word)
    if (outcome.done || !outcome.close) return outcome
    if (outcome.line !== null) setSaid({ look: on, line: outcome.line })
    if (word === 'not_found') looks.dropRows([row.ref])
    await rowSettled(how, on, row, [row.ref])
    return outcome
  }

  /**
   * The lists holding `refs` are read again after a change of the item of `row`; the focus
   * follows it to where it is now, else goes to the row that took its place.
   */
  async function rowSettled<R extends ReminderRow | CalendarRow>(how: RowChange<R>, on: Look, row: R, refs: Ref[]) {
    await invalidateRefs(queryClient, apps, refs)
    const after = ask && queryClient.getQueryData(itemsQuery(api, on.app, ask).queryKey)
    const now = looks.get(place)
    const rowsAfter = now && 'shown' in now.list ? (now.list.shown.rows as R[]) : after ? rowsOf<R>(after) : null
    handFocusTo(how.focusAfter(rowsAfter, row))
  }

  /**
   * Corrects the memory open with the person's words (`text`), or erases it; how it was
   * taken. Made, its quiet line is drawn in the chat on the screen, Knowledge's lists and
   * items are read again, and an erased memory's island goes back to where the person came
   * from, the memory out of its list and of the way back. A memory that changed meanwhile
   * is read again; a question waiting on it that the page did not know of locks its row.
   */
  async function change(action: 'correct' | 'erase', text?: string): Promise<ChangeOutcome> {
    const on = look
    const ref = on.open?.ref
    if (!ref) return { done: false, line: null, close: true }
    let result: ActResult
    try {
      result = await held(() => api.act(on.app, ref.id, action, threadId, text), BUSY)
    } catch (error) {
      const word = error instanceof ApiError ? error.error : null
      if (word === 'changed') void queryClient.invalidateQueries({ queryKey: itemQuery(api, 'knowledge', ref.id).queryKey })
      return refusedChange(action, word, text ?? '')
    }
    if (result.kind === 'refused') {
      lockIfWaiting(result.reason)
      return refusedChange(action, result.reason, text ?? '')
    }
    drawHandLine(result)
    if (action === 'correct') {
      await knowledgeChanged(queryClient, apps, result.changed, false)
      return { done: true }
    }
    await leaveGone(on, result.changed)
    return { done: true }
  }

  /**
   * The Knowledge item open on `on` is gone (a memory erased, a space deleted): back where
   * the person came from, if they are still on it, the item out of its lists and of the way
   * back; the focus on the row that took its place, or the one before, or the item it was
   * opened from.
   */
  async function leaveGone(on: Look, changed: Ref[]) {
    const back = looks.get(place) === on ? afterErase(on) : null
    if (back !== null) {
      setArriving(null)
      looks.set(place, back)
    }
    await knowledgeChanged(queryClient, apps, changed, true)
    if (back !== null) {
      const pos = on.open?.pos ?? null
      const ids = back.open !== null ? [ITEM_HEADING_ID] : pos === null ? [] : [knowledgeRowId(pos), knowledgeRowId(pos - 1)]
      handFocusToFirst([...ids, APP_CLOSE_ID])
    }
  }

  /**
   * Edits the space open with the person's fields, archives it, brings it back or deletes
   * it; how it was taken. Made, its quiet line is drawn in the chat on the screen and
   * Knowledge's lists and items are read again; a space deleted takes the island back where
   * the person came from, as a memory erased does. A space that changed meanwhile, or is
   * gone, is read again.
   */
  async function changeSpace(action: 'edit' | 'archive' | 'restore' | 'delete', fields?: SpaceFields) {
    const on = look
    const ref = on.open?.ref
    if (!ref) return { done: false, line: null, close: true } satisfies ChangeOutcome
    let result: ActResult
    try {
      result = await held(
        () => api.act(on.app, ref.id, action, threadId, undefined, fields ? { ...fields } : undefined),
        BUSY,
      )
    } catch (error) {
      const word = error instanceof ApiError ? error.error : null
      if (word === 'changed' || word === 'not_found') void knowledgeChanged(queryClient, apps, [ref], false)
      return refusedSpace(action, word, fields)
    }
    if (result.kind === 'refused') {
      lockIfWaiting(result.reason)
      return refusedSpace(action, result.reason, fields)
    }
    drawHandLine(result)
    if (action === 'delete') await leaveGone(on, result.changed)
    else await knowledgeChanged(queryClient, apps, result.changed, false)
    return { done: true } satisfies ChangeOutcome
  }

  /**
   * Files the thing `thing` (a memory, a person, a file) into the space `space`, or takes it
   * out; how it was taken. Made, its quiet line is drawn in the chat on the screen, and
   * Knowledge's lists and items are read again (the thing's Spaces, the space's things).
   */
  async function fileInSpace(thing: Ref, space: Ref, action: 'file' | 'unfile'): Promise<ChangeOutcome> {
    let result: ActResult
    try {
      result = await held(() => api.act('knowledge', thing.id, action, threadId, space.id), BUSY)
    } catch (error) {
      const word = error instanceof ApiError ? error.error : null
      if (word === 'changed' || word === 'not_found') void knowledgeChanged(queryClient, apps, [thing, space], false)
      return refusedFiling(word)
    }
    if (result.kind === 'refused') {
      lockIfWaiting(result.reason)
      return refusedFiling(result.reason)
    }
    drawHandLine(result)
    await knowledgeChanged(queryClient, apps, result.changed, false)
    return { done: true }
  }

  /**
   * Adds the things `things` (memories, people, files) to the space `space` at once
   * ("Add knowledge"), or sets the spaces the thing `thing` is in to `spaces` at once (its
   * "Spaces"); how it was taken. Made, its one quiet line is drawn in the chat on the
   * screen, and Knowledge's lists and items are read again.
   */
  async function fileMany(on: Ref, action: 'add' | 'spaces', items: Ref[], before?: Ref[]): Promise<ChangeOutcome> {
    const ids = items.map((each) => each.id)
    const original = before?.map((each) => each.id)
    let result: ActResult
    try {
      result = await held(() => api.act('knowledge', on.id, action, threadId, undefined, undefined, ids, original), BUSY)
    } catch (error) {
      const word = error instanceof ApiError ? error.error : null
      if (action === 'spaces' && word === 'changed') {
        await knowledgeChanged(queryClient, apps, [on, ...items], false)
        return { done: false, line: 'Spaces changed elsewhere. Review them and try again.', close: true }
      }
      if (word === 'changed' || word === 'not_found') void knowledgeChanged(queryClient, apps, [on, ...items], false)
      return refusedFiling(word)
    }
    if (result.kind === 'refused') {
      lockIfWaiting(result.reason)
      return refusedFiling(result.reason)
    }
    drawHandLine(result)
    await knowledgeChanged(queryClient, apps, [on, ...items, ...result.changed], false)
    return { done: true }
  }

  /**
   * Makes a space of the person's fields; how it was taken, with the new space's ref
   * (`made`). Made, its quiet line is drawn in the chat on the screen and Knowledge's lists
   * are read again. Where the focus goes next is the screen's: the space made opens (the
   * Spaces tab's New space), or is ticked (a thing's spaces).
   */
  async function makeSpace(fields: SpaceFields): Promise<ChangeOutcome & { made?: Ref }> {
    let result: ActResult
    try {
      result = await held(() => api.makeSpace(fields, threadId), BUSY)
    } catch (error) {
      return refusedSpace('make', error instanceof ApiError ? error.error : null, fields)
    }
    if (result.kind === 'refused') return refusedSpace('make', result.reason, fields)
    drawHandLine(result)
    const [made] = result.changed
    await knowledgeChanged(queryClient, apps, result.changed, false)
    return made === undefined ? { done: true } : { done: true, made }
  }

  /**
   * Edits the draft `draft` (the one open, or one at the end of the conversation open) with
   * the person's fields, deletes it, or sends it (with its fields as shown); how it was
   * taken. Made, its quiet line is drawn in the chat on the screen and Mail's lists, the
   * draft and the conversation it answers are read again; a draft deleted or sent leaves the
   * lists. The draft open deleted or sent takes the island back to the list, the focus on
   * the row that took its place; one in the conversation open leaves the conversation open,
   * the focus on its subject. A draft that changed meanwhile is read again; a question
   * waiting on it that the page did not know of locks its row. A send may wait on Gmail's
   * own question (the outcome's `asks`), which the person answers ("send_answer", with
   * `answer`; sent as the page goes away when `answer.keepalive`); a send made carrying a
   * line for the person (`note`) has it said once by the island.
   */
  async function changeDraft(
    draft: OpenDraft,
    action: DraftAction | 'send_answer',
    fields?: DraftFields,
    answer?: { id: string; accept: boolean; choice?: number; keepalive?: boolean },
  ): Promise<ChangeOutcome> {
    const refused = (word: string | null, detail: string | null = null) =>
      action === 'edit' || action === 'delete' ? refusedDraft(action, word) : refusedSend(word, detail)
    const on = look
    const ref = draft.ref
    // The conversation it answers, read again with it: a send adds the reply to it.
    const around = draft.reply ? [draft.reply.ref] : []
    let result: ActResult | SendResult
    try {
      if (action === 'check_send') {
        await invalidateRefs(queryClient, apps, [ref, ...around])
        return { done: true }
      }
      if (action === 'acknowledge_send') {
        if (!draft.unconfirmed) return refused('changed')
        result = await held(
          () => api.act('mail', ref.id, action, threadId, draft.unconfirmed),
          BUSY,
        )
      } else if (action === 'send_answer') {
        if (answer === undefined) return refused(null)
        // Sent as the page goes away is sent at once: nothing is left to wait.
        const sent = () => api.sendDraft(ref.id, threadId, { answer }, answer.keepalive)
        result = answer.keepalive ? await sent() : await held(sent, BUSY)
      } else if (action === 'send') {
        result = await held(() => api.sendDraft(ref.id, threadId, { fields: fields ? { ...fields } : {} }), BUSY)
      } else {
        result = await held(
          () => api.act(on.app, ref.id, action, threadId, undefined, fields ? { ...fields } : undefined),
          BUSY,
        )
      }
    } catch (error) {
      const word = error instanceof ApiError ? error.error : null
      if (
        word === 'changed' ||
        word === 'not_found' ||
        word === 'sending' ||
        word === 'unconfirmed' ||
        (word === null && action !== 'edit' && action !== 'delete')
      ) {
        void invalidateRefs(queryClient, apps, [ref, ...around])
      }
      return refused(word, error instanceof ApiError ? error.detail : null)
    }
    if (result.kind === 'refused') {
      lockIfWaiting(result.reason)
      return refused(result.reason)
    }
    if (result.kind === 'asks') return { done: false, line: null, close: false, asks: result.asks }
    drawHandLine(result)
    if (action === 'acknowledge_send') {
      await invalidateRefs(queryClient, apps, [ref, ...around])
      return { done: true }
    }
    if (action === 'edit') {
      await invalidateRefs(queryClient, apps, [...result.changed, ...around])
      // A new subject made it a new email: it leaves its conversation, as in Gmail. The focus
      // goes to its Edit, the draft open alone; else to the subject of the conversation open.
      if (fields && startsNewEmail(draft, fields.subject) && looks.get(place) === on) {
        const opened = on.open !== null && sameRef(on.open.ref, ref)
        handFocusTo(opened ? DRAFT_EDIT_ID : MAIL_HEADING_ID)
      }
      return { done: true }
    }
    // Back to the list, if the person is still on the draft deleted or sent; a draft in the
    // conversation open leaves the conversation open.
    const opened = on.open !== null && sameRef(on.open.ref, ref)
    const back = opened && looks.get(place) === on
    if (back) looks.set(place, { ...on, open: null })
    // Said once, where the draft was: the island's line, on what the island shows now.
    const note = 'note' in result ? result.note : null
    const shown = looks.get(place)
    if (note !== null && shown !== null && (back || shown === on)) setSaid({ look: shown, line: note })
    itemsGone(queryClient, 'mail', result.changed)
    // Gmail stopped asking: every draft is read again, so its foot asks the app's own question.
    if (note !== null) void queryClient.invalidateQueries({ queryKey: ['item', 'mail'] })
    await invalidateRefs(queryClient, apps, [...result.changed, ...around])
    if (!opened) {
      if (looks.get(place) === on) handFocusTo(MAIL_HEADING_ID)
      return { done: true }
    }
    const pos = on.open?.pos ?? null
    if (back) {
      // The row that took its place, or the one before; else the close button.
      const ids = pos === null ? [] : [mailRowId(pos), mailRowId(pos - 1)]
      handFocusToFirst([...ids, APP_CLOSE_ID])
    }
    return { done: true }
  }

  /**
   * Adds the file the person picked to Knowledge. Added, its quiet line is drawn in the
   * chat on the screen, and Knowledge's list (All, in place of a search or a tab the file
   * is not on: `listAfterAdding`) is read again and shown from its top, where the file's
   * row is; refused or failed, the island's line says why. One file at a time.
   */
  async function addFile(file: File) {
    if (adding) return
    const on = look
    setSaid(null)
    setAdding(true)
    try {
      let result
      try {
        result = await held(() => api.addFile(file, threadId), null)
      } catch (error) {
        setSaid({ look: on, line: refusedFile(error instanceof ApiError ? error.error : null) })
        return
      }
      if (result === null) {
        setSaid({ look: on, line: refusedFile('busy') })
        return
      }
      drawHandLine(result)
      const list = looks.get(place) === on ? listAfterAdding(on.list, tabs[0]?.id) : null
      if (list !== null) show({ ...on, list }, null)
      await invalidateRefs(queryClient, apps, result.changed)
      island.current?.querySelector<HTMLElement>('.island-scroll')?.scrollTo({ top: 0 })
    } finally {
      setAdding(false)
    }
  }

  return {
    adding,
    tick,
    changeReminder: (action: 'edit' | 'delete', row: ReminderRow, fields?: ReminderFields) =>
      changeRow(REMINDER_CHANGE, action, row, fields ? { ...fields } : undefined),
    changeEvent: (action: 'edit' | 'delete', row: CalendarRow, fields?: EventFields) =>
      changeRow(EVENT_CHANGE, action, row, fields ? { ...fields } : undefined),
    change,
    changeDraft,
    addFile,
    spaces: {
      change: changeSpace,
      file: fileInSpace,
      add: (space: Ref, things: Ref[]) => fileMany(space, 'add', things),
      place: (thing: Ref, spaces: Ref[], before: Ref[]) => fileMany(thing, 'spaces', spaces, before),
      make: makeSpace,
    },
  }
}
