import { useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { ApiError, type ActResult, type SendResult } from '../core/api'
import { APP_CLOSE_ID, APP_SWITCHER_ID, appName, failureLine, REFUSED_LINE } from '../core/apps'
import { refusedNotConnected } from '../core/connections'
import {
  afterErase,
  backName,
  followed,
  ITEM_HEADING_ID,
  knowledgeLinkId,
  knowledgeRowId,
  listAfterAdding,
  readingEnded,
  readingEndedLine,
  refusedChange,
  refusedFile,
  stepBack,
} from '../core/knowledge'
import type { ChangeOutcome } from '../core/hand'
import { loadedLine } from '../core/lists'
import { listName, listQuery, refKey, sameRef, screenOf, type Look } from '../core/looks'
import {
  DRAFT_EDIT_ID,
  MAIL_BACK_ID,
  MAIL_HEADING_ID,
  DraftAnswers,
  mailRowId,
  refusedDraft,
  refusedSend,
  startsNewEmail,
  type DraftFields,
  type Leaving,
} from '../core/mail'
import { doneChanging, focusAfterEdit, focusAfterTick, refusedReminder } from '../core/reminders'
import { focusAfterEventEdit, refusedEvent } from '../core/calendar'
import type {
  CalendarRow,
  KnowledgeRow,
  OpenDraft,
  OpenEmail,
  OpenItem,
  ReminderRow,
  Ref,
  Row,
  Screen,
} from '../core/types'
import {
  addHandLine,
  appsQuery,
  invalidateRefs,
  itemQuery,
  itemsGone,
  itemsQuery,
  knowledgeChanged,
  rowsOf,
  useLiveTurn,
  useServices,
  useShell,
  waitingQuery,
} from '../services'
import type { IslandPhase } from '../theme/island'
import { handFocusTo } from '../theme/panel'
import type { ListFeed } from './AppList'
import { AppShell, type RowWait } from './AppShell'
import { APPS_MENU } from './AppsMenu'
import { MESSAGE_FIELD_ID } from './Composer'

/** The rows of a list not drawn: one array, so it compares as unchanged. */
const NO_ROWS: readonly Row[] = []

/**
 * The attribute on each turn of a chat (your message and its answer, with its cards): a
 * press on one is not a press outside the island, so answering a card, or selecting what
 * was said, keeps the app in view. The room between and around the turns is the page.
 */
export const TRANSCRIPT = 'data-transcript'

/** A Reminders or Calendar row's app's words for a refused change, and where the focus goes after a change. */
interface RowChange<R> {
  refused: (action: 'edit' | 'delete', word: string | null) => ChangeOutcome
  focusAfter: (after: R[] | null, row: R) => string
}
const REMINDER_CHANGE: RowChange<ReminderRow> = { refused: refusedReminder, focusAfter: focusAfterEdit }
const EVENT_CHANGE: RowChange<CalendarRow> = { refused: refusedEvent, focusAfter: focusAfterEventEdit }

/** The first letter of `words` made capital, for a label that begins a line. */
const capital = (words: string) => words.charAt(0).toUpperCase() + words.slice(1)

/**
 * The app in a place's island (`place`: a chat, or the new-chat screen), drawn from how
 * the island looks there (`look`) and the lists the page keeps. Everything the person does
 * in it changes the look on this page alone: opening an email or a Knowledge item (and,
 * in Knowledge, a link of one, which keeps the way back), going back, a tab, a search,
 * closing; nothing of it is sent. Only a tick, and a memory corrected or erased, is a
 * change, sent by hand (`POST .../act`), with the chat on the screen (`threadId`) for its
 * quiet line, which is drawn in that chat at once; a tick refused says why in the island's
 * line, and one that fails says the app could not be reached (a memory's change says so
 * under it). A file added to Knowledge is sent too (`POST /v0/apps/knowledge/files`), its
 * quiet line drawn the same way, its refusal said in the island's line. A list, or an
 * item, that can not be read says so in the same line, and the rows the page kept stay.
 * As a file of Knowledge's list ends being read, that is said politely, once.
 *
 * The app closes from its close button, from Escape while the focus is inside the island,
 * and from a press anywhere outside the island (`island`), the message box, the chat's
 * turns and the Apps menus while the island is open or the pill: on the page around them.
 * The button and Escape hand the focus to the message field, or back to the Open button
 * or the source the island was opened from (`opener`); a press outside leaves it where the
 * press put it.
 * A press on the message box is not outside: an app is open to be looked at while you type
 * about it. Nor is a press on a turn (`TRANSCRIPT`): a card answered, or a message
 * selected, beside the app it is about. A press on an Apps menu is not outside either:
 * another app chosen there takes this one's place in the island, through the pill; chosen
 * from the menu under the app's name, the focus is back on that name once the island is
 * open again.
 *
 * The list loads its next batch as it scrolls, up to the ceiling; a polite line says how
 * many came. The rows in sight are watched (AppList), and `screenRef` is set to what says
 * what is on the screen, for a message sent from this place.
 */
export function ChatApp({
  place,
  threadId,
  look,
  island,
  phase,
  screenRef,
  opener,
}: {
  place: string
  /** The chat on the screen; `null` on the new-chat screen. */
  threadId: string | null
  /** The look the island draws. */
  look: Look
  island: RefObject<HTMLElement | null>
  phase: IslandPhase
  /** Set to what says what is on the screen (`screenOf`), while this app is drawn. */
  screenRef: RefObject<(() => Screen | null) | null>
  /**
   * The control the island was opened from, when it was Open on a turn's line or a source of an
   * answer: closing the island from its button or Escape gives the focus back to it, not to
   * the message field.
   */
  opener?: RefObject<HTMLElement | null>
}) {
  const { api, looks } = useServices()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { openApp } = useShell()
  const { data: apps } = useQuery(appsQuery(api))
  const info = apps?.find((app) => app.app === look.app)
  const ask = listQuery(look, info)
  const name = listName(ask === null ? look : { ...look, list: ask })
  const shownList = 'shown' in look.list ? look.list.shown : null

  // The list the page keeps. A new list of the same app (a tab, a search) is asked for
  // with the rows of the one before kept on the screen, quiet, until it comes.
  const items = useInfiniteQuery({
    ...itemsQuery(api, look.app, ask ?? { tab: null }),
    enabled: ask !== null,
    placeholderData: (previous, previousQuery) => (previousQuery?.queryKey[1] === look.app ? previous : undefined),
  })
  // The look's own rows are in (read, kept, or the assistant's list). Until they are, the
  // list drawn is the one before, `drawnLook`, under its own name and quiet, when it was a
  // tab or a search of this app (`before`); else no list is drawn, and no list is said to
  // be empty.
  const listIn = ask === null || (items.data !== undefined && !items.isPlaceholderData)
  const [drawnLook, setDrawnLook] = useState(look)
  if (listIn && drawnLook !== look) setDrawnLook(look)
  const drawnAsk = listQuery(drawnLook, info)
  const before = items.isPlaceholderData && drawnAsk !== null
  const onScreen = before ? drawnLook : look
  const drawnName = before ? listName({ ...drawnLook, list: drawnAsk }) : name
  const rows = useMemo(
    () => (shownList ? shownList.rows : listIn || before ? rowsOf(items.data) : NO_ROWS),
    [shownList, listIn, before, items.data],
  )
  // The item open, by its app's own shape: an email, or a Knowledge item.
  const openId = look.open?.ref.id ?? ''
  const email = useQuery({ ...itemQuery(api, 'mail', openId), enabled: look.open !== null && look.app === 'mail' })
  const known = useQuery({
    ...itemQuery(api, 'knowledge', openId),
    enabled: look.open !== null && look.app === 'knowledge',
  })
  const open: OpenItem | undefined =
    look.app === 'mail' && email.data
      ? { app: 'mail', item: email.data }
      : look.app === 'knowledge' && known.data
        ? { app: 'knowledge', item: known.data }
        : undefined
  // The conversation a reply draft open answers, which it is drawn in (as in Gmail); kept as
  // an email opened is, so a change to either reads it again. A copy kept from before the
  // draft was written, being read again, is not drawn: the draft would show alone, then move.
  const replied = email.data && email.data.ref.kind === 'draft' ? ((email.data as OpenDraft).reply?.ref ?? null) : null
  const thread = useQuery({ ...itemQuery(api, 'mail', replied?.id ?? ''), enabled: look.app === 'mail' && replied !== null })
  const held = thread.data as OpenEmail | undefined
  const holds = held?.drafts.some((each) => each.ref.id === email.data?.ref.id) ?? false
  const conversation =
    replied === null ? null : thread.isFetching && !holds ? undefined : (held ?? (thread.isError ? null : undefined))
  const openFailed = look.app === 'mail' ? email.isError : look.app === 'knowledge' && known.isError
  // The item the person has just opened (Knowledge): its heading takes the focus once drawn.
  const [arriving, setArriving] = useState<string | null>(null)
  const { data: waiting } = useQuery(waitingQuery(api))
  // The reminders the assistant's change, its yes given, marks done or not done: their rows leave ticked.
  const changing = doneChanging(useLiveTurn(threadId ?? undefined)?.turn.parts ?? [])

  // Each new list is a new wait, for the line that says it is on its way.
  const [runs, setRuns] = useState({ name, run: 1 })
  if (runs.name !== name) setRuns({ name, run: runs.run + 1 })
  const waitingForList = ask !== null && (items.isPlaceholderData || (items.isPending && items.fetchStatus === 'fetching'))
  const asking = waitingForList ? { run: runs.run, tab: 'q' in ask ? null : ask.tab } : null

  // The line of a tick that was refused or failed, for the look it was made on.
  const [said, setSaid] = useState<{ look: Look; line: string } | null>(null)
  // A file is being added to Knowledge.
  const [adding, setAdding] = useState(false)
  // What was said last of Knowledge's files whose reading ended.
  const [heard, setHeard] = useState('')
  // What the polite line last said of a batch that loaded, for this list.
  const [loaded, setLoaded] = useState<{ id: number; name: string; line: string } | null>(null)
  // Mail's list refused because Gmail isn't connected: the list says so in its place, with
  // the way to connect, not as a failure (the Drafts tab is never refused: drafts are local).
  const notConnected = look.app === 'mail' && ask !== null && refusedNotConnected(items.error)
  const failure =
    (said?.look === look ? said.line : null) ??
    (look.open !== null && openFailed
      ? failureLine('open', look.app, look.open.ref.kind)
      : ask !== null && items.isError && !items.isPlaceholderData && !notConnected
        ? failureLine('list', look.app)
        : null)

  // A file of Knowledge's list whose reading has ended (its progress gone) is said, once:
  // ready, or could not be read, as its item opened says.
  const readRows = useRef<readonly Row[]>(rows)
  useEffect(() => {
    const before = readRows.current
    readRows.current = rows
    if (look.app !== 'knowledge') return
    const ended = readingEnded(before as KnowledgeRow[], rows as KnowledgeRow[])
    if (ended.length === 0) return
    void Promise.all(
      ended.map(async (row) => {
        try {
          const item = await queryClient.fetchQuery({ ...itemQuery(api, 'knowledge', row.ref.id), staleTime: 0 })
          return readingEndedLine(row.title, item.subtitle)
        } catch {
          return null
        }
      }),
    ).then((lines) => {
      const said = lines.filter((line) => line !== null).join(' ')
      if (said !== '') setHeard(said)
    })
  }, [rows, look.app, queryClient, api])

  // The positions of the rows in sight, as the list last said them.
  const seen = useRef<number[]>([])
  const latest = useRef({ look: onScreen, apps, rows, phase })
  useEffect(() => {
    latest.current = { look: onScreen, apps, rows, phase }
  })
  useEffect(() => {
    // What is said is the list drawn: while a new list is on its way, the one before with
    // its rows in sight; with none drawn, the look's list and no rows (not known yet).
    // Between two apps (the island is the pill, before and after it has folded), it is the
    // app being opened, its rows not known yet.
    const say = () => {
      const now = latest.current
      const opening = looks.get(place)
      if (opening !== null && (now.phase === 'pill' || opening.app !== now.look.app)) {
        return screenOf(opening, now.apps?.find((each) => each.app === opening.app), [], [])
      }
      return screenOf(now.look, now.apps?.find((each) => each.app === now.look.app), now.rows, seen.current)
    }
    screenRef.current = say
    return () => {
      if (screenRef.current === say) screenRef.current = null
    }
  }, [screenRef, looks, place])

  // Back from an open item to its list, by hand or by the assistant: the row that was
  // open is brought into sight, near where the list was when it was opened (the list is
  // drawn again from its top). The focus is not moved here.
  const lastLook = useRef(look)
  useEffect(() => {
    const was = lastLook.current
    lastLook.current = look
    const pos = was.open?.pos ?? null
    if (look.open !== null || pos === null || listName(was) !== listName(look)) return
    document.querySelector(`[data-row="${pos}"]`)?.scrollIntoView({ block: 'nearest' })
  }, [look])

  // Knowledge's list, back from an item opened from it, is where it was scrolled to, at
  // once (`listScroll`, read as the item was opened).
  const listScroll = useRef<{ name: string; top: number } | null>(null)
  const lastDrawn = useRef(look)
  useLayoutEffect(() => {
    const was = lastDrawn.current
    lastDrawn.current = look
    const kept = listScroll.current
    if (look.app !== 'knowledge' || look.open !== null || was.open === null || kept?.name !== listName(look)) return
    const scroller = island.current?.querySelector<HTMLElement>('.island-scroll')
    if (scroller) scroller.scrollTop = kept.top
  }, [look, island])

  // Another app was chosen from the menu under the app's name: its name takes the focus
  // once the island is open again.
  const refocus = useRef(false)
  useEffect(() => {
    if (phase === 'open' && refocus.current) handFocusTo(APP_SWITCHER_ID)
    if (phase !== 'pill') refocus.current = false
  }, [phase])

  const wait: RowWait = (ref) => {
    const question = waiting?.find((asked) => asked.refs.some((each) => sameRef(each, ref)))
    if (!question) return null
    const there = question.thread_id
    return { onGoTo: there === threadId ? null : () => void navigate(`/c/${encodeURIComponent(there)}`) }
  }

  // Set by a draft open while its form holds changes not saved: leaving it asks first.
  const leavingRef = useRef<Leaving | null>(null)

  /**
   * Shows `next` in this place's island; the focus goes to `focus` once it is drawn, or,
   * closing an island Open or a source opened, back to that control. A draft whose changes are
   * not saved asks first (`leavingRef`), and is left only on the person's word.
   */
  function show(next: Look | null, focus: string | null) {
    if (leavingRef.current?.(() => shown(next, focus))) return
    shown(next, focus)
  }

  function shown(next: Look | null, focus: string | null) {
    setSaid(null)
    looks.set(place, next)
    const back = next === null && focus !== null ? opener?.current : null
    if (back?.isConnected) requestAnimationFrame(() => back.focus())
    else if (focus !== null) handFocusTo(focus)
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
      result = await api.act(on.app, row.ref.id, action, threadId)
    } catch {
      setSaid({ look: on, line: failureLine('list', on.app) })
      return false
    }
    if (result.kind === 'refused') {
      setSaid({ look: on, line: REFUSED_LINE[result.reason] })
      // A question waits on it that the page did not know of: the row is locked now.
      if (result.reason === 'waiting') void queryClient.invalidateQueries({ queryKey: waitingQuery(api).queryKey })
      return false
    }
    if (result.line !== null && threadId !== null) addHandLine(queryClient, api, threadId, result.line, result.changed)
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
      result = await api.act(on.app, row.ref.id, action, threadId, undefined, fields ? { ...fields } : undefined)
    } catch (error) {
      return rowRefused(how, on, row, action, error instanceof ApiError ? error.error : null)
    }
    if (result.kind === 'refused') {
      if (result.reason === 'waiting') void queryClient.invalidateQueries({ queryKey: waitingQuery(api).queryKey })
      return how.refused(action, result.reason)
    }
    if (result.line !== null && threadId !== null) addHandLine(queryClient, api, threadId, result.line, result.changed)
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
      result = await api.act(on.app, ref.id, action, threadId, text)
    } catch (error) {
      const word = error instanceof ApiError ? error.error : null
      if (word === 'changed') void queryClient.invalidateQueries({ queryKey: itemQuery(api, 'knowledge', ref.id).queryKey })
      return refusedChange(action, word, text ?? '')
    }
    if (result.kind === 'refused') {
      if (result.reason === 'waiting') void queryClient.invalidateQueries({ queryKey: waitingQuery(api).queryKey })
      return refusedChange(action, result.reason, text ?? '')
    }
    if (result.line !== null && threadId !== null) addHandLine(queryClient, api, threadId, result.line, result.changed)
    if (action === 'correct') {
      await knowledgeChanged(queryClient, apps, result.changed, false)
      return { done: true }
    }
    // Back where the person came from, if they are still on the memory erased.
    const back = looks.get(place) === on ? afterErase(on) : null
    if (back !== null) {
      setArriving(null)
      looks.set(place, back)
    }
    await knowledgeChanged(queryClient, apps, result.changed, true)
    if (back !== null) {
      // The row that took its place, or the one before; the item it was opened from.
      const pos = on.open?.pos ?? null
      const ids = back.open !== null ? [ITEM_HEADING_ID] : pos === null ? [] : [knowledgeRowId(pos), knowledgeRowId(pos - 1)]
      requestAnimationFrame(() => {
        const target = [...ids, APP_CLOSE_ID].map((id) => document.getElementById(id)).find((element) => element !== null)
        target?.focus()
      })
    }
    return { done: true }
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
    action: 'edit' | 'delete' | 'send' | 'send_answer',
    fields?: DraftFields,
    answer?: { id: string; accept: boolean; keepalive?: boolean },
  ): Promise<ChangeOutcome> {
    const refused = (word: string | null, detail: string | null = null) =>
      action === 'edit' || action === 'delete' ? refusedDraft(action, word) : refusedSend(word, detail)
    const on = look
    const ref = draft.ref
    // The conversation it answers, read again with it: a send adds the reply to it.
    const around = draft.reply ? [draft.reply.ref] : []
    let result: ActResult | SendResult
    try {
      if (action === 'send_answer') {
        if (answer === undefined) return refused(null)
        result = await api.sendDraft(ref.id, threadId, { answer }, answer.keepalive)
      } else if (action === 'send') {
        result = await api.sendDraft(ref.id, threadId, { fields: fields ? { ...fields } : {} })
      } else {
        result = await api.act(on.app, ref.id, action, threadId, undefined, fields ? { ...fields } : undefined)
      }
    } catch (error) {
      const word = error instanceof ApiError ? error.error : null
      if (word === 'changed' || word === 'not_found') {
        void invalidateRefs(queryClient, apps, [ref, ...around])
      }
      return refused(word, error instanceof ApiError ? error.detail : null)
    }
    if (result.kind === 'refused') {
      if (result.reason === 'waiting') void queryClient.invalidateQueries({ queryKey: waitingQuery(api).queryKey })
      return refused(result.reason)
    }
    if (result.kind === 'asks') return { done: false, line: null, close: false, asks: result.asks }
    if (result.line !== null && threadId !== null) addHandLine(queryClient, api, threadId, result.line, result.changed)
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
      requestAnimationFrame(() => {
        const target = [...ids, APP_CLOSE_ID].map((id) => document.getElementById(id)).find((element) => element !== null)
        target?.focus()
      })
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
        result = await api.addFile(file, threadId)
      } catch (error) {
        setSaid({ look: on, line: refusedFile(error instanceof ApiError ? error.error : null) })
        return
      }
      if (result.line !== null && threadId !== null) addHandLine(queryClient, api, threadId, result.line, result.changed)
      const list = looks.get(place) === on ? listAfterAdding(on.list, tabs[0]?.id) : null
      if (list !== null) show({ ...on, list }, null)
      await invalidateRefs(queryClient, apps, result.changed)
      island.current?.querySelector<HTMLElement>('.island-scroll')?.scrollTo({ top: 0 })
    } finally {
      setAdding(false)
    }
  }

  /**
   * Opens the item `ref` of a row at `pos`: the focus goes to the way back (Mail; a reply
   * draft drawn in its conversation then takes it), or to its heading once drawn (Knowledge).
   */
  function openRow(ref: Ref, pos: number) {
    if (look.app !== 'knowledge') {
      setArriving(refKey(ref))
      show({ ...look, open: { ref, pos } }, MAIL_BACK_ID)
      return
    }
    const scroller = island.current?.querySelector<HTMLElement>('.island-scroll')
    listScroll.current = scroller ? { name: listName(look), top: scroller.scrollTop } : null
    setArriving(refKey(ref))
    show({ ...look, open: { ref, pos, trail: [] } }, null)
  }

  /**
   * Back from the item open: to the list (the focus on its row, else the close button),
   * or, in Knowledge, to the item it was opened from (the focus on the link that was
   * followed).
   */
  function goBack() {
    const here = look.open
    if (here === null) return
    const row = here.pos !== null ? (look.app === 'knowledge' ? knowledgeRowId : mailRowId)(here.pos) : APP_CLOSE_ID
    if (look.app !== 'knowledge') {
      setArriving(null)
      show({ ...look, open: null }, row)
      return
    }
    const back = stepBack(look)
    setArriving(null)
    show(back, back.open !== null ? knowledgeLinkId(here.ref) : row)
  }

  async function loadMore() {
    const before = rows.length
    const result = await items.fetchNextPage()
    const count = rowsOf(result.data).length - before
    if (count > 0) setLoaded((last) => ({ id: (last?.id ?? 0) + 1, name, line: loadedLine(look.app, count) }))
  }

  const feed: ListFeed = {
    batch: items.isFetchingNextPage ? 'loading' : items.isFetchNextPageError ? 'failed' : null,
    ready: phase === 'open' && ask !== null && !items.isPlaceholderData,
    loaded: loaded?.name === name ? { id: loaded.id, line: loaded.line } : null,
    onMore: () => void loadMore(),
    onSeen: (positions) => {
      seen.current = positions
    },
    asking,
  }

  const tabs = info?.tabs ?? []
  const chosen = ask !== null && 'tab' in ask ? ask.tab : null
  const back =
    look.app === 'knowledge'
      ? (backName(look) ?? appName(look.app))
      : capital(
          shownList?.what?.label ??
            items.data?.pages[0]?.what ??
            tabs.find((tab) => tab.id === chosen)?.label ??
            appName(look.app),
        )

  // The listeners below close the look drawn last.
  const latestClose = useRef((focus: string | null) => show(null, focus))
  useEffect(() => {
    latestClose.current = (focus) => show(null, focus)
  })

  // A mouse closes on its press; a finger on its tap (a click), so that scrolling the
  // conversation under the island does not close it.
  const dismissable = phase === 'open' || phase === 'pill'
  useEffect(() => {
    if (!dismissable) return
    const outside = (target: EventTarget | null) => {
      // The message box: its field, its button, anything in its form.
      const box = document.getElementById(MESSAGE_FIELD_ID)?.closest('form')
      return (
        target instanceof Node &&
        !island.current?.contains(target) &&
        !box?.contains(target) &&
        !(target instanceof Element && target.closest(`[${APPS_MENU}], [${TRANSCRIPT}]`))
      )
    }
    let tapping = false
    const onPress = (event: PointerEvent) => {
      tapping = false
      if (!outside(event.target)) return
      if (event.pointerType === 'mouse') latestClose.current(null)
      else tapping = true
    }
    const onClick = (event: MouseEvent) => {
      if (tapping && outside(event.target)) latestClose.current(null)
      tapping = false
    }
    const onKey = (event: KeyboardEvent) => {
      // Inside the island only: Escape in the Apps menu closes the menu alone.
      if (event.key === 'Escape' && event.target instanceof Node && island.current?.contains(event.target)) {
        latestClose.current(MESSAGE_FIELD_ID)
      }
    }
    document.addEventListener('pointerdown', onPress, true)
    document.addEventListener('click', onClick, true)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onPress, true)
      document.removeEventListener('click', onClick, true)
      document.removeEventListener('keydown', onKey)
    }
  }, [dismissable, island])

  return (
    // Gmail's own question about a draft's send is answered from the draft's foot (MailDrafts).
    <DraftAnswers.Provider value={(draft, answer) => changeDraft(draft, 'send_answer', undefined, answer)}>
      <AppShell
        look={look}
        name={drawnName}
        rows={rows}
        rowsIn={shownList !== null || listIn || before}
        tabs={tabs}
        chosen={chosen}
        more={ask !== null && items.hasNextPage}
        back={back}
        open={open}
        conversation={conversation}
        arriving={look.open !== null && arriving === refKey(look.open.ref)}
        failure={failure}
        notConnected={notConnected}
        feed={feed}
        wait={wait}
        changing={changing}
        onOpen={openRow}
        onFollow={(ref, from) => {
          setArriving(refKey(ref))
          show(followed(look, ref, from), null)
        }}
        onOpenChat={(id) => void navigate(`/c/${encodeURIComponent(id)}`)}
        onTick={tick}
        onReminder={(action, row, fields) => changeRow(REMINDER_CHANGE, action, row, fields ? { ...fields } : undefined)}
        onEvent={(action, row, fields) => changeRow(EVENT_CHANGE, action, row, fields ? { ...fields } : undefined)}
        onChange={change}
        onDraft={changeDraft}
        leavingRef={leavingRef}
        adding={adding}
        onAddFile={(file) => void addFile(file)}
        heard={heard}
        onBack={goBack}
        // The focus stays on the tab, or in the search box.
        onTab={(tab) => {
          if (tab !== chosen) show({ ...look, list: { tab }, open: null }, null)
        }}
        // A search keeps the tab it was made from, through each change of its words.
        onSearch={(q) => {
          const from = 'tab' in look.list ? look.list.tab : 'q' in look.list ? look.list.from : null
          show({ ...look, list: { q, from }, open: null }, null)
        }}
        onSwitch={(app) => {
          const go = () => {
            refocus.current = true
            openApp(app)
          }
          if (!leavingRef.current?.(go)) go()
        }}
        onClose={() => show(null, MESSAGE_FIELD_ID)}
      />
    </DraftAnswers.Provider>
  )
}
