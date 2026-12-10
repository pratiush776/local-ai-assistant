import { APP_CLOSE_ID, appName } from '../core/apps'
import type { Look } from '../core/looks'
import type {
  AppId,
  AppTab,
  CalendarRow,
  ClockRow,
  MailRow,
  OpenEmail,
  ReminderRow,
  Ref,
  Row,
} from '../core/types'
import { AppList, type ListFeed } from './AppList'
import { AppSwitcher } from './AppsMenu'
import { CalendarRows } from './CalendarApp'
import { ClockFace, ClockRows } from './ClockApp'
import { CollapseIcon } from './Icons'
import { MailOpen, MailRows, MailSearch } from './MailApp'
import { ReminderRows } from './RemindersApp'

/**
 * Whether a waiting question is about the item `ref`: `null` when none is; else the way to
 * the chat it waits in (`onGoTo`, `null` when that chat is the one on the screen).
 */
export type RowWait = (ref: Ref) => { onGoTo: (() => void) | null } | null

interface Props {
  look: Look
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
  /** The words of the way back from an open email: the list's. */
  back: string
  /** The email open, once it is read. */
  open: OpenEmail | undefined
  /** The line that says the last thing tried failed, or `null`. */
  failure: string | null
  /** What the list needs to load more of itself and to say which rows are in sight. */
  feed: ListFeed
  wait: RowWait
  /** The reminders the newest question marks done or not done, its yes given. */
  changing: Ref[]
  onOpen: (row: MailRow) => void
  /** Ticks a Reminders row done or not done; true once the backend has made it. */
  onTick: (action: 'done' | 'undone', row: ReminderRow) => Promise<boolean>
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
 * (AppList) or, in Mail, the email open on it. Each app supplies only its rows, and Mail
 * its search box and open email. An app the page does not know shows its name and one
 * line, and nothing else.
 */
export function AppShell({
  look,
  name,
  rows,
  rowsIn,
  tabs,
  chosen,
  more,
  back,
  open,
  failure,
  feed,
  wait,
  changing,
  onOpen,
  onTick,
  onBack,
  onTab,
  onSearch,
  onSwitch,
  onClose,
}: Props) {
  const list = { app: look.app, name, rows, tabs, chosen, more, failure, feed, onTab }
  // The list is read and holds nothing: it says so in its own words (not while a list is
  // on its way, nor beside a line that says it could not be read).
  const none = rowsIn && rows.length === 0 && feed.asking === null && failure === null
  let body
  switch (look.app) {
    case 'mail':
      body = look.open ? (
        <MailOpen back={back} pos={look.open.pos} open={open} failure={failure} onBack={onBack} />
      ) : (
        <AppList
          {...list}
          lead={<MailSearch q={'q' in look.list ? look.list.q : null} onSearch={onSearch} />}
          empty={none ? 'No emails here.' : null}
        >
          {rowsIn && <MailRows rows={rows as MailRow[]} name={name} wait={wait} onOpen={onOpen} />}
        </AppList>
      )
      break
    case 'reminders':
      body = (
        // The rows say themselves when there are none: a row ticked off stays a moment first.
        <AppList {...list} empty={null}>
          {rowsIn && (
            <ReminderRows
              rows={rows as ReminderRow[]}
              name={name}
              tab={chosen}
              wait={wait}
              changing={changing}
              onTick={onTick}
            />
          )}
        </AppList>
      )
      break
    case 'calendar':
      body = (
        <AppList {...list} empty={none ? 'Nothing on.' : null}>
          {rowsIn && <CalendarRows rows={rows as CalendarRow[]} name={name} wait={wait} />}
        </AppList>
      )
      break
    case 'clock':
      body = (
        <AppList
          {...list}
          lead={<ClockFace />}
          heading="Still to come today"
          empty={none ? 'Nothing else today.' : null}
        >
          {rowsIn && <ClockRows rows={rows as ClockRow[]} wait={wait} />}
        </AppList>
      )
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
      <div className="grid shrink-0 grid-cols-[2.75rem_minmax(0,1fr)_2.75rem] items-center px-2 pt-2.5 @max-[32rem]:px-0.5 @max-[32rem]:pt-2">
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
    </>
  )
}
