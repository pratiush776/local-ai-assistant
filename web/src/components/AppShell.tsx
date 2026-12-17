import { useState, type RefObject } from 'react'
import { APP_CLOSE_ID, APP_SWITCHER_ID, appName } from '../core/apps'
import type { EventFields } from '../core/calendar'
import type { ChangeOutcome } from '../core/hand'
import { emptyLine, tabAfterSearch, type TrailStop } from '../core/knowledge'
import type { Look } from '../core/looks'
import { DRAFTS_TAB, NO_DRAFTS, type DraftAction, type DraftFields, type Leaving } from '../core/mail'
import { NEW_SPACE_ID, SPACES_HEADING, SPACES_TAB } from '../core/spaces'
import { handFocusTo } from '../theme/panel'
import type { ReminderFields } from '../core/reminders'
import type {
  AppId,
  AppTab,
  CalendarRow,
  DraftRow,
  KnowledgeRow,
  MailRow,
  OpenDraft,
  OpenEmail,
  OpenItem,
  ReminderRow,
  Ref,
  Row,
  Status,
} from '../core/types'
import { AppList, type ListFeed } from './AppList'
import { AppSwitcher } from './AppsMenu'
import { CalendarRows } from './CalendarApp'
import { ClockFace } from './ClockApp'
import { CollapseIcon } from './Icons'
import { KnowledgeLead, KnowledgeRows } from './KnowledgeApp'
import { KnowledgeOpen, NewSpaceFromTab } from './KnowledgePage'
import { MailOpen, MailRows, MailSearch } from './MailApp'
import { MailConnect } from './MailConnect'
import { DraftOpen, DraftRows } from './MailDrafts'
import { ReminderAlerts, ReminderRows } from './RemindersApp'
import type { SpaceChanges } from './SpacesApp'

/**
 * Whether a waiting question is about the item `ref`: `null` when none is; else the way to
 * the chat it waits in (`onGoTo`, `null` when that chat is the one on the screen).
 */
export type RowWait = (ref: Ref) => { onGoTo: (() => void) | null } | null

interface Props {
  look: Look
  status?: Status
  /** The list's name (`listName`). */
  name: string
  /** The list's rows, the same array until they change. */
  rows: readonly Row[]
  /**
   * A list is drawn: its rows are in, or the list before's stay while a new one comes.
   * While none is (read for the first time, or not read), no row and no "empty" line is
   * drawn: the list's waiting or failed line says why.
   */
  rowsIn: boolean
  /** The app's tabs, and the list's own. */
  tabs: AppTab[]
  chosen: string | null
  /** The list goes on past its rows. */
  more: boolean
  /** The words of the way back from an open email or draft: the list's. */
  back: string
  /**
   * The trail over a Knowledge item opened, the steps before it: Knowledge, the list it was
   * opened from, and each item come through; a step pressed goes back there (`onJump`).
   */
  trail?: TrailStop[]
  onJump?: (stop: TrailStop) => void
  /** The item open, once it is read: an email or a draft, or a Knowledge item. */
  open: OpenItem | undefined
  /**
   * The conversation the reply draft open answers, which it is drawn in: `undefined` while
   * it is read, `null` for a draft that answers none or whose conversation can not be read
   * (the draft is then drawn alone).
   */
  conversation: OpenEmail | null | undefined
  /**
   * The person has just opened the item open: a Knowledge item's heading takes the focus
   * once it is drawn, and so does a reply draft drawn in its conversation.
   */
  arriving: boolean
  /** The line that says the last thing tried failed, or `null`. */
  failure: string | null
  /** Mail's list was refused as Gmail isn't connected: the way to connect takes its place. */
  notConnected?: boolean
  /** What the list needs to load more of itself and to say which rows are in sight. */
  feed: ListFeed
  wait: RowWait
  /** The reminders the newest question marks done or not done, its yes given. */
  changing: Ref[]
  /** Opens the item of a row, at its position. */
  onOpen: (ref: Ref, pos: number) => void
  /** Opens the item a link of the Knowledge item open names; that one (`from`, its title) is on the way back. */
  onFollow: (ref: Ref, from: string) => void
  /** Goes to a chat (a memory's "Open chat"). */
  onOpenChat: (threadId: string) => void
  /** Ticks a Reminders row done or not done; true once the backend has made it. */
  onTick: (action: 'done' | 'undone', row: ReminderRow) => Promise<boolean>
  /** Edits or deletes a Reminders row's reminder by hand, answered with how it was taken. */
  onReminder: (action: 'edit' | 'delete', row: ReminderRow, fields?: ReminderFields) => Promise<ChangeOutcome>
  /** Edits or deletes a Calendar row's event by hand, answered with how it was taken. */
  onEvent: (action: 'edit' | 'delete', row: CalendarRow, fields?: EventFields) => Promise<ChangeOutcome>
  /** Corrects or erases the memory open by hand, answered with how it was taken. */
  onChange: (action: 'correct' | 'erase', text?: string) => Promise<ChangeOutcome>
  /** Edits, deletes or sends a draft by hand (the one open, or one in the conversation open), answered with how it was taken. */
  onDraft: (draft: OpenDraft, action: DraftAction, fields?: DraftFields) => Promise<ChangeOutcome>
  /** Set by the draft open while its form holds changes not saved: leaving asks first. */
  leavingRef: RefObject<Leaving | null>
  /** A file is being added to Knowledge (`onAddFile`): its control is busy. */
  adding: boolean
  /** Adds a file picked by the person to Knowledge. */
  onAddFile: (file: File) => void
  /** Knowledge's spaces made, changed and filed into by hand; none: they are not offered. */
  spaces?: SpaceChanges
  /** What is said politely of Knowledge's files whose reading has ended, or `''`. */
  heard: string
  onBack: () => void
  onTab: (tab: string) => void
  onSearch: (query: string) => void
  /** Another app chosen from the menu under the app's name. */
  onSwitch: (app: AppId) => void
  onClose: () => void
}

/**
 * The app open in the island, whichever it is, laid out as an app: the head (the app's
 * name in the centre, which switches to another app, close at the right), then its list
 * (AppList) or, in Mail and Knowledge, the item open on it. Each app supplies only its
 * rows, and Mail and Knowledge their search box (Knowledge's with "Add a file" beside it) and open item. An app the page does not
 * know shows its name and one line, and nothing else.
 */
export function AppShell({
  look,
  status,
  name,
  rows,
  rowsIn,
  tabs,
  chosen,
  more,
  back,
  trail = [],
  onJump,
  open,
  conversation,
  arriving,
  failure,
  notConnected = false,
  feed,
  wait,
  changing,
  onOpen,
  onFollow,
  onOpenChat,
  onTick,
  onReminder,
  onEvent,
  onChange,
  onDraft,
  leavingRef,
  adding,
  onAddFile,
  spaces,
  heard,
  onBack,
  onTab,
  onSearch,
  onSwitch,
  onClose,
}: Props) {
  const list = { app: look.app, name, rows, tabs, chosen, more, failure, feed, onTab }
  // The Spaces tab's New space screen is open on the look it was opened from; any other look closes it.
  const [making, setMaking] = useState<Look | null>(null)
  // The list is read and holds nothing: it says so in its own words (not while a list is
  // on its way, nor beside a line that says it could not be read).
  const none = rowsIn && rows.length === 0 && feed.asking === null && failure === null
  let body
  switch (look.app) {
    case 'mail': {
      // An email or a draft, by its ref's kind; a list's rows are all of one kind. A reply
      // draft is drawn in its conversation, when that is read and holds it, as in Gmail.
      const item = open?.app === 'mail' ? open.item : undefined
      const draft = item?.ref.kind === 'draft' ? (item as OpenDraft) : undefined
      const reading = draft?.reply != null && conversation === undefined
      const thread = draft && conversation?.drafts.some((each) => each.ref.id === draft.ref.id) ? conversation : null
      const pos = look.open?.pos ?? null
      body = look.open ? (
        look.open.ref.kind === 'draft' && !thread ? (
          // Another draft opened in its place starts afresh: its foot, its form.
          <DraftOpen
            key={look.open.ref.id}
            back={back}
            pos={pos}
            open={reading ? undefined : draft}
            failure={failure}
            waiting={wait(look.open.ref) !== null}
            onBack={onBack}
            onChange={onDraft}
            leavingRef={leavingRef}
          />
        ) : (
          <MailOpen
            back={back}
            pos={pos === null ? null : { noun: thread ? 'Draft' : 'Email', at: pos }}
            open={thread ?? (item?.ref.kind === 'mail' ? (item as OpenEmail) : undefined)}
            failure={failure}
            arriving={thread && draft && arriving ? draft.ref.id : null}
            wait={wait}
            onBack={onBack}
            onDraft={onDraft}
            leavingRef={leavingRef}
          />
        )
      ) : (
        <AppList
          {...list}
          lead={<MailSearch q={'q' in look.list ? look.list.q : null} onSearch={onSearch} />}
          empty={none ? (chosen === DRAFTS_TAB ? NO_DRAFTS : 'No emails here.') : null}
          notice={notConnected ? <MailConnect /> : undefined}
        >
          {rowsIn &&
            (rows[0]?.ref.kind === 'draft' ? (
              <DraftRows rows={rows as DraftRow[]} name={name} wait={wait} onOpen={(row) => onOpen(row.ref, row.pos)} />
            ) : (
              <MailRows rows={rows as MailRow[]} name={name} wait={wait} onOpen={(row) => onOpen(row.ref, row.pos)} />
            ))}
        </AppList>
      )
      break
    }
    case 'knowledge': {
      // The search box over the tabs (All, Spaces, Memories, People, Files); a search is of
      // every kind Splash keeps, with no tab chosen, but on Spaces of its spaces, and emptied
      // it goes back to the tab it was made from. A space opened has its own foot.
      const q = 'q' in look.list ? look.list.q : null
      const cleared = tabAfterSearch(look.list, tabs)
      const item = open?.app === 'knowledge' ? open.item : undefined
      const closeNewSpace = () => {
        setMaking(null)
        handFocusTo(NEW_SPACE_ID)
      }
      body = look.open ? (
        // Another item opened in its place starts afresh: its screens, its foot, its focus.
        <KnowledgeOpen
          key={`${look.open.ref.kind}:${look.open.ref.id}`}
          steps={trail.map((stop) => ({ label: stop.label, onGo: () => onJump?.(stop) }))}
          open={item}
          failure={failure}
          arriving={arriving}
          onFollow={onFollow}
          onOpenChat={onOpenChat}
          onChange={onChange}
          spaces={spaces}
        />
      ) : spaces && chosen === SPACES_TAB && making === look ? (
        // The Spaces tab's New space: a screen in the list's place, as a page's screens are.
        <NewSpaceFromTab
          list={q ?? tabs.find((tab) => tab.id === SPACES_TAB)?.label ?? SPACES_HEADING}
          spaces={spaces}
          onAll={() => {
            setMaking(null)
            onTab(tabs[0]?.id ?? SPACES_TAB)
            handFocusTo(APP_SWITCHER_ID)
          }}
          onClose={closeNewSpace}
          onMade={(space) => {
            setMaking(null)
            onOpen(space, 1)
          }}
        />
      ) : (
        <AppList
          {...list}
          lead={
            <KnowledgeLead
              q={q}
              adding={adding}
              onSearch={onSearch}
              onClear={() => {
                if (cleared !== null) onTab(cleared)
              }}
              onAdd={onAddFile}
              onNewSpace={spaces && chosen === SPACES_TAB ? () => setMaking(look) : undefined}
            />
          }
          empty={none ? emptyLine(q !== null, chosen) : null}
        >
          {rowsIn && (
            <KnowledgeRows
              rows={rows as KnowledgeRow[]}
              name={name}
              wait={wait}
              onOpen={(row) => onOpen(row.ref, row.pos)}
            />
          )}
        </AppList>
      )
      break
    }
    case 'reminders':
      body = (
        // The rows say themselves when there are none: a row ticked off stays a moment first.
        <AppList {...list} lead={<ReminderAlerts data={status} />} empty={null}>
          {rowsIn && (
            <ReminderRows
              rows={rows as ReminderRow[]}
              name={name}
              tab={chosen}
              wait={wait}
              changing={changing}
              onTick={onTick}
              onEdit={onReminder}
            />
          )}
        </AppList>
      )
      break
    case 'calendar':
      body = (
        <AppList
          {...list}
          lead={
            <p className="shrink-0 px-5 text-meta text-ink-muted @max-[32rem]:px-3.5">
              Saved in Splash. No external calendar sync.
            </p>
          }
          empty={none ? 'Nothing on.' : null}
        >
          {rowsIn && <CalendarRows rows={rows as CalendarRow[]} name={name} wait={wait} onEdit={onEvent} />}
        </AppList>
      )
      break
    case 'clock':
      // The time only: none of its list is drawn, so no row of it is in sight.
      body = <ClockFace demoAt={status?.demo_at} />
      break
    default:
      body = (
        <p className="mt-2 border-t border-rule px-5 py-4 text-message text-ink-muted @max-[32rem]:px-3.5">
          Nothing to show.
        </p>
      )
  }

  return (
    <>
      {/* The name sits in the middle column, between two of the close button's width. */}
      <div className="grid shrink-0 grid-cols-[var(--spacing-11)_minmax(0,1fr)_var(--spacing-11)] items-center px-2 pt-2.5 @max-[32rem]:px-0.5 @max-[32rem]:pt-2">
        <h2 className="col-start-2 flex justify-self-center">
          <AppSwitcher app={look.app} onOpenApp={onSwitch} />
        </h2>
        <button
          type="button"
          id={APP_CLOSE_ID}
          aria-label={`Close ${appName(look.app)}`}
          onClick={onClose}
          className="col-start-3 flex size-11 cursor-pointer items-center justify-center rounded-full text-ink-muted pointer-fine:hover:bg-tint pointer-fine:hover:text-ink"
        >
          <CollapseIcon />
        </button>
      </div>
      {body}
      {/* Said as a file's reading ends, wherever Knowledge is in the island. */}
      {look.app === 'knowledge' && (
        <div aria-live="polite" className="sr-only">
          {heard}
        </div>
      )}
    </>
  )
}
