import type { ListQuery } from './api'
import type { AppId, AppInfo, Ref, Row, Screen, Show, ShownList, What } from './types'

/**
 * Which list of an app the island shows: one of its tabs (`null` before the app's tabs
 * are known: the backend then lists its first), the person's search words (with the tab
 * they searched from, `from`, which clearing the search goes back to in Knowledge), or a
 * list the assistant showed that is neither, which is kept here whole.
 */
export type ListName = { tab: string | null } | { q: string; from?: string | null } | { shown: ShownList }

/** An item opened before the one open now, which a link in it opened: back goes to it, named after it (`title`). */
export interface Crumb {
  ref: Ref
  pos: number | null
  title: string
}

/**
 * How the island looks: the app open in it, its list, and the item open on that list
 * (with its position there; `null` for an item opened with no list, or by a link). In
 * Knowledge, `trail` holds the items opened before it by links, oldest first: back goes
 * to the last of them, and from an item opened from the list (no trail) to the list.
 */
export interface Look {
  /** Local-only focus within Knowledge → About me, never included in a chat's screen. */
  review?: { turnId: string; tomorrow: boolean }
  app: AppId
  list: ListName
  open: { ref: Ref; pos: number | null; trail?: Crumb[] } | null
  /** The row of a change just saved, which the app opened by itself for: lit once (ChatApp). */
  lit?: Ref
}

/** Today and the conversation summaries share one island until a message starts a thread. */
export const NEW_CHAT = '/today'

/** The most rows a message says are on the screen. */
export const MOST_ROWS = 20

/** The look of `app` opened: its first tab (`info` is the app as `/v0/apps` lists it), nothing open. */
export function openLook(app: AppId, info: AppInfo | undefined): Look {
  return { app, list: { tab: info?.tabs[0]?.id ?? null }, open: null }
}

/** The tabs, by app, whose search reads the tab's own items alone (web/API.md, as the backend's `apps.SEARCHED_TABS`). */
export const SEARCHED_TABS: Partial<Record<AppId, readonly string[]>> = { knowledge: ['spaces'] }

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
 * Whether `what` (of a `show`) names the list `look` shows: the same tab, the same search
 * words, or, for a list the assistant showed, one with the same words (each show of it has
 * an id of its own).
 */
function sameList(look: Look, what: What | null): boolean {
  const { list } = look
  if (what === null) return 'shown' in list && list.shown.what === null
  if (what.tab !== null) return 'tab' in list && list.tab === what.tab
  if (what.q !== null) return 'q' in list && list.q === what.q
  return 'shown' in list && list.shown.what?.label === what.label
}

/**
 * The look after the assistant went back (`show`, with nothing open) from the item open on
 * `look` to the list it is on: `look` with nothing open, its list as it was. `null` when
 * the show is not that: another app or list, or nothing open on `look`.
 */
export function backFrom(look: Look | null, show: Show): Look | null {
  if (look === null || look.open === null || show.open !== null || look.app !== show.app) return null
  return sameList(look, show.what) ? { ...look, open: null } : null
}

/** Whether every row of `rows` is in `held` at the same position. */
export function allHeld(rows: readonly Row[], held: readonly Row[]): boolean {
  return rows.every((row) => held.some((each) => each.pos === row.pos && sameRef(each.ref, row.ref)))
}

/**
 * The name of the list a look shows: its app, and its tab, search words or shown list. A
 * new list is another name; a batch loaded, a row changed or an email opened is the same.
 */
export function listName(look: Look): string {
  const { list } = look
  const tab = 'tab' in list ? `tab:${list.tab}` : null
  const which = 'shown' in list ? `shown:${list.shown.id}` : 'q' in list ? [tab, `q:${list.q}`].filter(Boolean).join('|') : tab
  return `${look.app}|${which}`
}

/**
 * The list a look asks the backend for: its tab, the app's first when it has none yet
 * (`info`), or its search words, with the tab they were searched from when that tab's
 * search reads its own items alone (`SEARCHED_TABS`: Knowledge's Spaces). `null` for a list
 * the assistant showed: it has its rows.
 */
export function listQuery(look: Look, info: AppInfo | undefined): ListQuery | null {
  const { list } = look
  if ('shown' in list) return null
  if ('q' in list) {
    const from = list.from ?? null
    return from !== null && SEARCHED_TABS[look.app]?.includes(from) ? { tab: from, q: list.q } : { q: list.q }
  }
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
 * The island of each place (a chat, by its id, or the shared home, `NEW_CHAT`) as it
 * last looked, and the chat in view. Kept by the page alone: a reload loses it. Each look
 * is the same object until it changes, so it can be compared as drawn.
 */
export class Looks {
  private readonly looks = new Map<string, Look>()
  private shownPlace: string | null = null
  private readonly listeners = new Set<() => void>()
  /** The look each island opened with by itself, until it is touched: another look there is not it. */
  private readonly own = new Map<string, Look>()
  private choosing = false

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

  /** The person is choosing an app (the drawer is open), or no longer is. */
  choose(open: boolean): void {
    this.choosing = open
  }

  /**
   * Whether `app` may open by itself at `place`: over no other app, unless that one opened
   * by itself too and is untouched, and not while one is being chosen.
   */
  mayOpen(place: string, app: AppId): boolean {
    const look = this.get(place)
    return !this.choosing && (look === null || look.app === app || this.own.get(place) === look)
  }

  /**
   * The island of `place` opens by itself as `look`. Over an app the person or the
   * assistant opened, it stays theirs: only what was closed closes by itself again
   * (`closeOwn`).
   */
  openBySelf(place: string, look: Look): void {
    const before = this.get(place)
    if (before === null || this.own.get(place) === before) this.own.set(place, look)
    this.set(place, look)
  }

  /** The person touched the island of `place`: it no longer closes by itself. */
  keep(place: string): void {
    this.own.delete(place)
  }

  /** Every island that opened by itself and is as it opened, untouched, closes. */
  closeOwn(): void {
    this.closeWhere((look, place) => this.own.get(place) === look)
    this.own.clear()
  }

  /** The island of `from` becomes the island of `to` (the first message from Today or a recap). */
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
   * Every island showing an email closes: one open, or a list of emails the assistant
   * showed, kept here whole (Gmail was signed out, or is not connected). An island on a
   * tab or a search of Mail stays: its rows are the page's store's, emptied with it, and
   * its refused read says why.
   */
  forgetMail(): void {
    this.closeWhere((look) => look.app === 'mail' && (look.open !== null || 'shown' in look.list))
  }

  /** Every island showing `app` closes. */
  closeApp(app: AppId): void {
    this.closeWhere((look) => look.app === app)
  }

  private closeWhere(closes: (look: Look, place: string) => boolean): void {
    let changed = false
    for (const [place, look] of this.looks) {
      if (!closes(look, place)) continue
      this.looks.delete(place)
      changed = true
    }
    if (changed) this.emit()
  }

  /**
   * The assistant changed `refs`: a list it showed (kept here whole, never read again)
   * holds none of them any more. The other rows keep their positions, the ones the
   * assistant numbered.
   */
  dropRows(refs: readonly Ref[]): void {
    const changed = new Set(refs.map(refKey))
    let dropped = false
    for (const [place, look] of this.looks) {
      if (!('shown' in look.list)) continue
      const { shown } = look.list
      const rows = shown.rows.filter((row) => !changed.has(refKey(row.ref)))
      if (rows.length === shown.rows.length) continue
      this.looks.set(place, { ...look, list: { shown: { ...shown, rows } } })
      dropped = true
    }
    if (dropped) this.emit()
  }

  private emit(): void {
    for (const listener of this.listeners) listener()
  }
}
