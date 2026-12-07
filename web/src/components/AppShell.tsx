import { APP_CLOSE_ID, appName, type RowAction } from '../core/apps'
import type { AppId, ReminderRow, View } from '../core/types'
import { AppList, type ListFeed } from './AppList'
import { AppSwitcher } from './AppsMenu'
import { CalendarRows } from './CalendarApp'
import { ClockFace, ClockRows } from './ClockApp'
import { CollapseIcon } from './Icons'
import { MailOpen, MailRows, MailSearch } from './MailApp'
import { ReminderRows } from './RemindersApp'

interface Props {
  view: View
  /**
   * The rows, the tabs and the app switcher wait: a question is about one of the rows, or
   * a turn runs.
   */
  locked: boolean
  /** The line that says the last click failed, or `null`. */
  failure: string | null
  /** What the list needs to load more of itself and to say which rows are on the screen. */
  feed: ListFeed
  onRow: (action: RowAction, n: number) => void
  /** Ticks a Reminders row done or not done; true once the backend has made it. */
  onTick: (action: 'done' | 'undone', row: ReminderRow) => Promise<boolean>
  /** The newest question changes whether a reminder is done, and the yes was given. */
  changing: boolean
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
  view,
  locked,
  failure,
  feed,
  onRow,
  onTick,
  changing,
  onBack,
  onTab,
  onSearch,
  onSwitch,
  onClose,
}: Props) {
  const name = appName(view.app)
  const list = { view, locked, failure, feed, onTab }
  let body
  switch (view.app) {
    case 'mail':
      body = view.open ? (
        <MailOpen view={view} open={view.open} failure={failure} onBack={onBack} />
      ) : (
        <AppList
          {...list}
          lead={<MailSearch view={view} onSearch={onSearch} />}
          empty={view.rows.length === 0 ? 'No emails here.' : null}
        >
          <MailRows view={view} locked={locked} onOpen={(n) => onRow('open', n)} />
        </AppList>
      )
      break
    case 'reminders':
      body = (
        // The rows say themselves when there are none: a row ticked off stays a moment first.
        <AppList {...list} empty={null}>
          <ReminderRows view={view} locked={locked} changing={changing} onTick={onTick} />
        </AppList>
      )
      break
    case 'calendar':
      body = (
        <AppList {...list} empty={view.rows.length === 0 ? 'Nothing on.' : null}>
          <CalendarRows view={view} />
        </AppList>
      )
      break
    case 'clock':
      body = (
        <AppList
          {...list}
          lead={<ClockFace />}
          heading="Still to come today"
          empty={view.rows.length === 0 ? 'Nothing else today.' : null}
        >
          <ClockRows view={view} />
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
          <AppSwitcher app={view.app} locked={locked} onOpenApp={onSwitch} />
        </h2>
        <button
          type="button"
          id={APP_CLOSE_ID}
          aria-label={`Close ${name}`}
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
