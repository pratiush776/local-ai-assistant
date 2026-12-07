import type { RowWindow, View } from './types'

/** The most rows an app's list ever holds: past them, a search finds the rest. */
export const LIST_CEILING = 200

/**
 * Which list a view shows (its app, title, tab and search words): another app, tab or
 * search is another list; a batch loaded, a row changed or an email opened is the same.
 * The view of an app the page does not know may have no `filter`: its app and title name it.
 */
export function listKey(view: View): string {
  const filter = 'filter' in view ? view.filter : undefined
  return `${view.app}|${view.title}|${filter?.tab}|${filter?.search}`
}

/**
 * A new list asked for and not in yet: a tab pressed (`tab`) or a search made (`tab` is
 * `null`). `run` names the wait, which goes on while presses follow each other.
 */
export interface ListAsk {
  run: number
  tab: string | null
}

/** How long a new list may take before the list says it is on its way, in ms. */
export const ASKING_SHOWN_MS = 150

/** The quiet row under the tabs while a new list is on its way. */
export function askingLine(ask: ListAsk): string {
  return ask.tab === null ? 'Searching…' : 'Loading…'
}

/** What the polite live region says while a new list is on its way (`label`: the tab's). */
export function askingSaid(ask: ListAsk, label: string | undefined): string {
  return ask.tab === null ? 'Searching…' : `Loading ${label ?? ''}`.trim()
}

/** The rows on the screen, from the numbers of the rows that are (`null`: none is). */
export function rowWindow(numbers: Iterable<number>): RowWindow | null {
  let first = Infinity
  let last = -Infinity
  for (const n of numbers) {
    first = Math.min(first, n)
    last = Math.max(last, n)
  }
  return first <= last ? { first, last } : null
}

/** What a list of each app holds, one and several. */
const NOUNS: Record<string, [string, string]> = {
  mail: ['email', 'emails'],
  reminders: ['reminder', 'reminders'],
  calendar: ['event', 'events'],
}

/** What a polite live region says once a batch of `count` rows of `app` has loaded. */
export function loadedLine(app: string, count: number): string {
  const [one, several] = NOUNS[app] ?? ['row', 'rows']
  return `${count} more ${count === 1 ? one : several} loaded`
}

/** The quiet line that closes a list stopped at the ceiling; Mail's says how to find the rest. */
export function ceilingLine(app: string): string {
  const line = `That's the first ${LIST_CEILING}.`
  return app === 'mail' ? `${line} Search to find older ones.` : line
}

/** A list stopped at the ceiling: it holds `LIST_CEILING` rows and loads no more. */
export function atCeiling(rows: number, more: boolean): boolean {
  return !more && rows >= LIST_CEILING
}

/** How long a list stays still before the rows on the screen are reported, in ms. */
export const WINDOW_PAUSE_MS = 300

interface WindowReport {
  version: number
  rows: RowWindow
}

const same = (a: WindowReport | null, b: WindowReport | null) =>
  a !== null &&
  b !== null &&
  a.version === b.version &&
  a.rows.first === b.rows.first &&
  a.rows.last === b.rows.last

export interface WindowReportsOptions {
  /** Sends the rows on the screen of the list at `version`; true once the backend has them. */
  send: (version: number, rows: RowWindow) => Promise<boolean>
  /** Whether the list on the screen may be reported now (open, drawn, the newest). */
  ready: () => boolean
  /** Resolves once what moves the list now (the island's motion, a batch on its way) is over. */
  settled: () => Promise<void>
  /** How long the list stays still before it is reported, in ms. */
  pause: number
}

/**
 * Tells the backend which rows of the list are on the screen, so the assistant sees what
 * the person sees. A report goes out once the list has stayed still for `pause` and has
 * settled (`settled`), and only while it may (`ready`); a change in the pause starts it
 * again, and a report held back because the list may not be reported goes out once `poke`
 * says it may. Nothing is sent for what was last sent of the same version. A report that
 * fails is dropped: the next change tries again. `flush` sends the waiting report at once
 * (before a message). A report never touches the list on the screen.
 */
export class WindowReports {
  private readonly options: WindowReportsOptions
  /** The rows on the screen as last seen; `null` while there is no list to report. */
  private current: WindowReport | null = null
  /** The last report the backend took, or the one on its way. */
  private sent: WindowReport | null = null
  private timer: ReturnType<typeof setTimeout> | undefined = undefined

  constructor(options: WindowReportsOptions) {
    this.options = options
  }

  /**
   * The rows on the screen of the list at `version` now (`null`: the list is gone, and
   * what waited is dropped). While a report is due, the pause starts again.
   */
  seen(version: number, rows: RowWindow | null): void {
    this.current = rows === null ? null : { version, rows }
    this.wait()
  }

  /** What `ready` or `settled` read has changed: a report held back waits its pause again. */
  poke(): void {
    if (this.timer === undefined) this.wait()
  }

  /** Sends the report that waits, at once, if the list may be reported. Never rejects. */
  async flush(): Promise<void> {
    this.clear()
    if (this.due() && this.options.ready()) await this.deliver()
  }

  /** Drops the report that waits. */
  stop(): void {
    this.clear()
    this.current = null
  }

  private due(): boolean {
    return this.current !== null && !same(this.current, this.sent)
  }

  private wait(): void {
    this.clear()
    if (this.due()) this.timer = setTimeout(() => void this.go(), this.options.pause)
  }

  private clear(): void {
    clearTimeout(this.timer)
    this.timer = undefined
  }

  private async go(): Promise<void> {
    this.timer = undefined
    if (!this.options.ready()) return
    await this.options.settled()
    // A change while it settled waits its own pause.
    if (this.timer !== undefined || !this.options.ready()) return
    await this.deliver()
  }

  private async deliver(): Promise<void> {
    const report = this.current
    if (report === null || same(report, this.sent)) return
    const before = this.sent
    this.sent = report
    let taken = false
    try {
      taken = await this.options.send(report.version, report.rows)
    } catch {
      taken = false
    }
    if (!taken && this.sent === report) this.sent = before
  }
}
