import { useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { APP_CLOSE_ID, APP_SWITCHER_ID, appName, failureLine } from '../core/apps'
import { refusedNotConnected } from '../core/connections'
import { followed, readingEnded, readingEndedLine, trailBefore } from '../core/knowledge'
import { loadedLine } from '../core/lists'
import { aboutMe, ABOUT_TAB } from '../core/meeting'
import { useDesktopProfile } from './useDesktopProfile'
import { AboutMe } from './OwnerNotes'
import { listName, listQuery, refKey, sameRef, screenOf, type Look } from '../core/looks'
import { MAIL_BACK_ID, DraftAnswers, mailRowId, type Leaving } from '../core/mail'
import { doneChanging } from '../core/reminders'
import type { AppId, KnowledgeRow, OpenDraft, OpenEmail, OpenItem, Ref, Row, Screen } from '../core/types'
import { appsQuery, awayQuery, itemQuery, itemsQuery, rowsOf, useLiveTurn, useServices, useShell, waitingQuery } from '../services'
import type { IslandPhase } from '../theme/island'
import { handFocusTo } from '../theme/panel'
import type { ListFeed } from './AppList'
import { AppGrid } from './AppsMenu'
import { useDrawer } from './useDrawer'
import { AppShell, type RowWait } from './AppShell'
import { MESSAGE_FIELD_ID } from './Composer'
import { useIslandDismiss } from './islandDismiss'
import { useHandChanges } from './useHandChanges'

/** The rows of a list not drawn: one array, so it compares as unchanged. */
const NO_ROWS: readonly Row[] = []

/** How long the row of a change just saved stays lit, in ms. */
const LIT_MS = 2400

/** The rows lit already (`Look.lit`): a look drawn again lights none twice. */
const litOnce = new WeakSet<Ref>()

/** Scrolls the list in `box` so that `row` is in sight, where it is not. Only the list moves, not the page. */
function bringIntoSight(row: HTMLElement, box: HTMLElement) {
  let top = 0
  for (let at: HTMLElement | null = row; at && at !== box; at = at.offsetParent as HTMLElement | null) top += at.offsetTop
  if (top < box.scrollTop || top + row.offsetHeight > box.scrollTop + box.clientHeight) {
    box.scrollTop = top - (box.clientHeight - row.offsetHeight) / 2
  }
}

/** The first letter of `words` made capital, for a label that begins a line. */
const capital = (words: string) => words.charAt(0).toUpperCase() + words.slice(1)

/**
 * The app in a place's island (`place`: a chat, or the new-chat screen), drawn from how
 * the island looks there (`look`) and the lists the page keeps. Everything the person does
 * in it changes the look on this page alone: opening an email or a Knowledge item (and,
 * in Knowledge, a link of one, which keeps the way back), going back, a tab, a search,
 * closing; nothing of it is sent. A change made by hand is sent (useHandChanges): a tick, a
 * reminder or an event edited or deleted, a memory corrected or erased, a draft edited,
 * deleted or sent (`POST .../act`), a file added to Knowledge (`POST
 * /v0/apps/knowledge/files`), each with the chat on the screen (`threadId`) for its quiet
 * line, which is drawn in that chat at once; a tick refused says why in the island's line,
 * and one that fails says the app could not be reached (a form's change says so under it).
 * A list, or an item, that can not be read says so in the same line, and the rows the page
 * kept stay.
 * As a file of Knowledge's list ends being read, that is said politely, once.
 *
 * The app closes from its close button, from Escape while the focus is inside the island,
 * and from a press anywhere outside the island (`island`), the message box, the chat's
 * turns and the drawer triggers while the island is open or the pill: on the page around them.
 * The button and Escape hand the focus to the message field, or back to the Open button
 * or the source the island was opened from (`opener`); a press outside leaves it where the
 * press put it.
 * A press on the message box is not outside: an app is open to be looked at while you type
 * about it. Nor is a press on a turn (`TRANSCRIPT`): a card answered, or a message
 * selected, beside the app it is about. The drawer can cover an app without losing
 * its edits. A switch uses the same unsaved-draft check from either entry point.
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
  const status = useQuery({ ...awayQuery(api), enabled: look.app === 'reminders' || look.app === 'clock' })
  const info = apps?.find((app) => app.app === look.app)
  const personal = !!useDesktopProfile() && look.app === 'knowledge'
  const about = personal && aboutMe(look)
  const ask = about ? null : listQuery(look, info)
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
  const before = !about && !aboutMe(drawnLook) && items.isPlaceholderData && drawnAsk !== null
  const onScreen = before ? drawnLook : look
  const drawnName = before ? listName({ ...drawnLook, list: drawnAsk }) : name
  const rows = useMemo(
    () => (about ? NO_ROWS : shownList ? shownList.rows : listIn || before ? rowsOf(items.data) : NO_ROWS),
    [about, shownList, listIn, before, items.data],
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
      if (aboutMe(opening) || aboutMe(now.look)) return null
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

  // The row of a change just saved, which the app opened for, is brought into sight and lit
  // once. The focus stays where it is.
  const { lit } = look
  const litPos = lit && phase === 'open' && listIn ? rows.find((row) => sameRef(row.ref, lit))?.pos : undefined
  useEffect(() => {
    const row = island.current?.querySelector<HTMLElement>(`[data-row="${litPos}"]`)
    if (!lit || !row || litOnce.has(lit)) return
    const box = row.closest<HTMLElement>('.island-scroll')
    if (box) bringIntoSight(row, box)
    row.dataset.lit = 'on'
    const timer = setTimeout(() => {
      litOnce.add(lit)
      row.dataset.lit = 'off'
    }, LIT_MS)
    return () => {
      clearTimeout(timer)
      row.dataset.lit = 'off'
    }
  }, [lit, litPos, island])

  // An app that opened by itself is the person's once they touch it.
  useEffect(() => {
    const box = island.current
    if (!box) return
    const touched = () => looks.keep(place)
    const events = ['pointerdown', 'wheel', 'keydown', 'focusin'] as const
    for (const event of events) box.addEventListener(event, touched, { passive: true })
    return () => {
      for (const event of events) box.removeEventListener(event, touched)
    }
  }, [island, looks, place])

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

  // The standalone drawer hands off to a newly mounted app halfway through
  // the fold. Later switches reuse this component and set the same flag.
  const refocus = useRef(phase === 'pill')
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

  /** Back from the email or draft open to the list: the focus on its row, else the close button. */
  function goBack() {
    const here = look.open
    if (here === null) return
    setArriving(null)
    show({ ...look, open: null }, here.pos !== null ? mailRowId(here.pos) : APP_CLOSE_ID)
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

  const tabs = personal ? [...(info?.tabs ?? []), { id: ABOUT_TAB, label: 'About me' }] : info?.tabs ?? []
  const { adding, tick, changeReminder, changeEvent, change, changeDraft, addFile, spaces } = useHandChanges({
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
  })
  const chosen = about ? ABOUT_TAB : ask !== null && 'tab' in ask ? ask.tab : null
  const back = capital(
    shownList?.what?.label ??
      items.data?.pages[0]?.what ??
      tabs.find((tab) => tab.id === chosen)?.label ??
      appName(look.app),
  )

  // Both the title menu and the launcher must ask before leaving a changed draft.
  function switchApp(app: AppId) {
    const go = () => {
      refocus.current = true
      openApp(app)
    }
    if (!leavingRef.current?.(go)) go()
  }

  const drawer = useDrawer()
  const choosing = drawer.open && phase === 'open'
  useIslandDismiss(island, phase, focus => {
    if (choosing) drawer.close(focus !== null)
    else show(null, focus)
  })

  return (
    // Gmail's own question about a draft's send is answered from the draft's foot (MailDrafts).
    <DraftAnswers.Provider value={(draft, answer) => changeDraft(draft, 'send_answer', undefined, answer)}>
      {choosing && <AppGrid current={look.app} phase={phase} onChoose={switchApp} />}
      {/* Retain edits, selection and scroll position when dismissing the drawer. */}
      <div className="contents" hidden={choosing}>
        <AppShell
          about={about && <AboutMe
            threadId={threadId}
            review={look.review}
            done={() => show(null, MESSAGE_FIELD_ID)}
            start={() => {
              show(null, null)
              navigate('/today', { state: { meeting: true } })
            }}
          />}
          look={look}
          name={drawnName}
          status={status.isError ? undefined : status.data}
          rows={rows}
          rowsIn={shownList !== null || listIn || before}
          tabs={tabs}
          chosen={chosen}
          more={ask !== null && items.hasNextPage}
          back={back}
          trail={trailBefore(look, tabs, shownList ? capital(shownList.what?.label ?? appName(look.app)) : null)}
          onJump={(stop) => {
            setArriving(null)
            show(stop.to, stop.focus)
          }}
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
          onReminder={changeReminder}
          onEvent={changeEvent}
          onChange={change}
          onDraft={changeDraft}
          leavingRef={leavingRef}
          adding={adding}
          onAddFile={(file) => void addFile(file)}
          spaces={spaces}
          heard={heard}
          onBack={goBack}
          // The focus stays on the tab, or in the search box. A search made on a tab that
          // keeps it chosen (Spaces) ends on that tab too.
          onTab={(tab) => {
            if (tab !== chosen || look.review || 'q' in look.list) show({ app: look.app, list: { tab }, open: null }, null)
          }}
          // A search keeps the tab it was made from, through each change of its words.
          onSearch={(q) => {
            const from = 'tab' in look.list ? look.list.tab : 'q' in look.list ? look.list.from : null
            show({ ...look, list: { q, from }, open: null }, null)
          }}
          onSwitch={switchApp}
          onClose={() => show(null, MESSAGE_FIELD_ID)}
        />
      </div>
    </DraftAnswers.Provider>
  )
}
