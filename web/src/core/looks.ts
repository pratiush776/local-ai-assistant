import type { ListQuery } from './api'
import type { AppId, AppInfo, Ref, Row, Screen, ShownList } from './types'

/**
 * Which list of an app the island shows: one of its tabs (`null` before the app's tabs
 * are known: the backend then lists its first), the person's search words, or a list the
 * assistant showed that is neither, which is kept here whole.
 */
export type ListName = { tab: string | null } | { q: string } | { shown: ShownList }

/**
 * How the island looks: the app open in it, its list, and the item open on that list
 * (with its position there; `null` for an item opened with no list).
 */
export interface Look {
  app: AppId
  list: ListName
  open: { ref: Ref; pos: number | null } | null
}

/** The place of the new-chat screen among the chats' places: it has an island of its own. */
export const NEW_CHAT = 'new'

/** The most rows a message says are on the screen. */
export const MOST_ROWS = 20

/** The look of `app` opened: its first tab (`info` is the app as `/v0/apps` lists it), nothing open. */
export function openLook(app: AppId, info: AppInfo | undefined): Look {
  return { app, list: { tab: info?.tabs[0]?.id ?? null }, open: null }
}

/** Whether two refs name the same item. */
export const sameRef = (a: Ref, b: Ref): boolean => a.kind === b.kind && a.id === b.id

/** A ref as one string, for a key or a set. */
export const refKey = (ref: Ref): string => `${ref.kind}:${ref.id}`

/**
 * The look of what the assistant showed (a `show`, or a `shown` part pressed): its tab or
 * search words when it is one, else the list itself; the item open on it by its ref.
 */
export function lookOfShow(show: ShownList): Look {
  const what = show.what
  const list: ListName =
    what && what.tab !== null ? { tab: what.tab } : what && what.q !== null ? { q: what.q } : { shown: show }
  const open = show.open && {
    ref: show.open,
    pos: show.rows.find((row) => sameRef(row.ref, show.open as Ref))?.pos ?? null,
  }
  return { app: show.app, list, open }
}

/**
 * The name of the list a look shows: its app, and its tab, search words or shown list. A
 * new list is another name; a batch loaded, a row changed or an email opened is the same.
 */
export function listName(look: Look): string {
  const { list } = look
  const which = 'shown' in list ? `shown:${list.shown.id}` : 'q' in list ? `q:${list.q}` : `tab:${list.tab}`
  return `${look.app}|${which}`
}

/**
 * The list a look asks the backend for: its tab, the app's first when it has none yet
 * (`info`), or its search words. `null` for a list the assistant showed: it has its rows.
 */
export function listQuery(look: Look, info: AppInfo | undefined): ListQuery | null {
  const { list } = look
  if ('shown' in list) return null
  if ('q' in list) return { q: list.q }
  return { tab: list.tab ?? info?.tabs[0]?.id ?? null }
}

/**
 * What is on the screen, for a message (web/API.md): the app, its list, the rows of the
 * list in sight (`seen`: their positions, as the list watches them), in order and at most
 * `MOST_ROWS`, each by its ref and position, and the item open.
 */
export function screenOf(look: Look, info: AppInfo | undefined, rows: readonly Row[], seen: readonly number[]): Screen {
  const ask = listQuery(look, info)
  const what: Screen['what'] =
    ask === null ? { shown: (look.list as { shown: ShownList }).shown.id } : 'q' in ask ? { q: ask.q } : { tab: ask.tab }
  const sight = new Set(seen)
  const inSight = rows
    .filter((row) => sight.has(row.pos))
    .sort((a, b) => a.pos - b.pos)
    .slice(0, MOST_ROWS)
    .map(({ ref, pos }) => ({ ref, pos }))
  return { app: look.app, what, rows: inSight, open: look.open?.ref ?? null }
}

/**
 * The island of each place (a chat, by its id, or the new-chat screen, `NEW_CHAT`) as it
 * last looked, and the chat in view. Kept by the page alone: a reload loses it. Each look
 * is the same object until it changes, so it can be compared as drawn.
 */
export class Looks {
  private readonly looks = new Map<string, Look>()
  private shownPlace: string | null = null
  private readonly listeners = new Set<() => void>()

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  /** The island of `place`; `null` when no app is open there. */
  get = (place: string): Look | null => this.looks.get(place) ?? null

  /** The place on the screen, `null` while none is. */
  inView = (): string | null => this.shownPlace

  /** Shows the island of `place` as `look` (`null`: closes it). */
  set(place: string, look: Look | null): void {
    if (look === null) {
      if (!this.looks.delete(place)) return
    } else {
      this.looks.set(place, look)
    }
    this.emit()
  }

  /** The island of `from` becomes the island of `to` (the first message from the new-chat screen). */
  move(from: string, to: string): void {
    const look = this.looks.get(from)
    this.looks.delete(from)
    if (look) this.looks.set(to, look)
    this.emit()
  }

  /** `place` is the one on the screen. */
  enter(place: string): void {
    this.shownPlace = place
  }

  /** `place` is no longer on the screen. */
  leave(place: string): void {
    if (this.shownPlace === place) this.shownPlace = null
  }

  /**
   * Mail's own words leave every island: a list of emails the assistant showed goes back to
   * Mail's first tab, and no email stays open (Gmail was signed out, or is not connected).
   */
  forgetMail(): void {
    let changed = false
    for (const [place, look] of this.looks) {
      if (look.app !== 'mail' || (look.open === null && !('shown' in look.list))) continue
      this.looks.set(place, { app: 'mail', list: 'shown' in look.list ? { tab: null } : look.list, open: null })
      changed = true
    }
    if (changed) this.emit()
  }

  private emit(): void {
    for (const listener of this.listeners) listener()
  }
}
