import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type RefObject } from 'react'
import { Menu } from '@base-ui/react/menu'
import { APP_CLOSE_ID, APP_SWITCHER_ID, APPS, appName } from '../core/apps'
import type { AppId } from '../core/types'
import { useShell } from '../services'
import type { IslandPhase } from '../theme/island'
import { POPUP_MOTION } from '../theme/motion'
import { ROW_HOVER } from '../theme/panel'
import { rem } from '../theme/rem'
import { MENU_ITEM } from './ChatMenu'
import { AppIcon, ChevronIcon, CollapseIcon, GridIcon, TickIcon } from './Icons'
import { IslandScroll } from './Island'
import { APPS_MENU, useIslandDismiss } from './islandDismiss'
import { useDrawer } from './useDrawer'

const marked = { [APPS_MENU]: '' }

export function AppsButton({ size, onChoose }: { size: string; onChoose?: () => void }) {
  const drawer = useDrawer()
  return (
    <button type="button" {...marked} aria-haspopup="menu" aria-expanded={drawer.open}
      className={`flex cursor-pointer items-center gap-2 rounded-row px-3 text-start font-medium hover:text-ink-muted ${ROW_HOVER} pointer-fine:active:bg-tint ${size}`}
      onClick={event => {
        drawer.toggle(event.currentTarget)
        onChoose?.()
      }}>
      <GridIcon />Apps
    </button>
  )
}

/** How long a press dips a menu's button at least, in ms: the press motion's own (`--motion-press`). */
const PRESS_MS = 100

/**
 * The press of a button that opens a menu, as every other button gives under a press: the
 * menu opens as the press starts, which takes the button's `:active` away at once, so the
 * press is drawn from the press itself (`data-dipped`, src/index.css). A pointer dips it
 * until it is lifted, and for `PRESS_MS` at least, so a quick click shows it too; Enter or
 * Space dips it once, for `PRESS_MS`.
 */
function useDip() {
  const [dipped, setDipped] = useState(false)
  // Ends the press drawn now.
  const lift = useRef<(() => void) | null>(null)
  useEffect(() => () => lift.current?.(), [])

  function dip(untilUp: boolean) {
    lift.current?.()
    let held = untilUp
    let shown = false
    const end = () => {
      clearTimeout(timer)
      window.removeEventListener('pointerup', up, true)
      window.removeEventListener('pointercancel', up, true)
      lift.current = null
      setDipped(false)
    }
    const up = () => {
      held = false
      if (shown) end()
    }
    const timer = window.setTimeout(() => {
      shown = true
      if (!held) end()
    }, PRESS_MS)
    if (untilUp) {
      window.addEventListener('pointerup', up, true)
      window.addEventListener('pointercancel', up, true)
    }
    lift.current = end
    setDipped(true)
  }

  return {
    'data-dipped': dipped ? '' : undefined,
    onPointerDown: (event: PointerEvent) => {
      if (event.button === 0) dip(true)
    },
    onKeyDown: (event: KeyboardEvent) => {
      if ((event.key === 'Enter' || event.key === ' ') && !event.repeat) dip(false)
    },
  }
}

type SwitcherProps = { app: AppId; onSwitch: (app: AppId) => void }
type HeaderProps = { onClose: () => void } & (SwitcherProps | { app?: never; onSwitch?: never })

/** The drawer uses the same title, close control and fold geometry as every app.
 * Only an open app has a switcher. */
export function AppHeader({ app, onSwitch, onClose }: HeaderProps) {
  const press = useDip()
  const title = (
    <span data-island-title="" className={`flex min-h-8 items-center gap-2 rounded-full bg-ink ps-3 text-chip font-semibold text-paper outline-offset-2 outline-ink group-focus-visible:outline-2 @max-[32rem]:min-h-7 @max-[32rem]:text-meta ${app ? 'pe-2.5' : 'pe-3'}`}>
      {app ? <><AppIcon app={app} />{appName(app)}<ChevronIcon /></> : <><GridIcon />Apps</>}
    </span>
  )
  return (
    <div className="grid shrink-0 grid-cols-[var(--spacing-11)_minmax(0,1fr)_var(--spacing-11)] items-center px-2 pt-2.5 @max-[32rem]:px-0.5 @max-[32rem]:pt-2">
      <h2 className="col-start-2 flex justify-self-center">
        {app ? (
          <Menu.Root>
            <Menu.Trigger {...press} id={APP_SWITCHER_ID} aria-label={`Switch app, current: ${appName(app)}`}
              className="group flex min-h-11 cursor-pointer items-center rounded-full outline-none">
              {title}
            </Menu.Trigger>
            {/* The menu and its dismissal layer belong to this Island. An outside
                press closes the menu first, keeping the current app in place. */}
            <Menu.Portal {...marked}>
              <AppChoices app={app} onSwitch={onSwitch} />
            </Menu.Portal>
          </Menu.Root>
        ) : title}
      </h2>
      <button type="button" id={app ? APP_CLOSE_ID : undefined}
        aria-label={app ? `Close ${appName(app)}` : 'Close apps'} onClick={onClose}
        className="col-start-3 flex size-11 cursor-pointer items-center justify-center rounded-full text-ink-muted pointer-fine:hover:bg-tint pointer-fine:hover:text-ink">
        <CollapseIcon />
      </button>
    </div>
  )
}

// Measure the page's current rem only while the popup is mounted.
function AppChoices({ app, onSwitch }: SwitcherProps) {
  return (
    <Menu.Positioner side="bottom" align="center" sideOffset={() => rem(0.25)} collisionPadding={rem(0.75)}>
      <Menu.Popup {...marked} className={`flex max-h-(--available-height) w-44 flex-col overflow-y-auto rounded-row border border-rule bg-paper py-1 text-ink ${POPUP_MOTION}`}>
        <Menu.RadioGroup value={app} onValueChange={(chosen: AppId) => {
          if (chosen !== app) onSwitch(chosen)
        }}>
          <Menu.GroupLabel className="px-4 pt-1.5 pb-1 text-label text-ink-muted">Apps</Menu.GroupLabel>
          {APPS.map(item => (
            <Menu.RadioItem key={item.id} value={item.id} closeOnClick className={MENU_ITEM}>
              <AppIcon app={item.id} />
              {item.name}
              <Menu.RadioItemIndicator className="ms-auto flex"><TickIcon /></Menu.RadioItemIndicator>
            </Menu.RadioItem>
          ))}
        </Menu.RadioGroup>
      </Menu.Popup>
    </Menu.Positioner>
  )
}

/** The launcher has no selected app. A single tab stop follows keyboard focus.
 * Use the actual tile positions so arrow navigation follows the responsive grid. */
export function AppGrid({ current, onChoose, phase }: {
  current?: AppId
  onChoose: (app: AppId) => void
  phase: IslandPhase
}) {
  const drawer = useDrawer()
  const menu = useRef<HTMLDivElement>(null)
  const [focused, setFocused] = useState(0)
  useLayoutEffect(() => {
    if (phase === 'open') menu.current?.querySelector<HTMLElement>('[tabindex="0"]')?.focus({ preventScroll: true })
  }, [phase])

  function navigate(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const items = Array.from(menu.current?.querySelectorAll('button') ?? [])
    const count = items.length
    if (!count) return
    const secondRow = items.findIndex(item => item.offsetTop !== items[0].offsetTop)
    const previous = (index + count - 1) % count
    const next = (index + 1) % count
    // In two rows either vertical direction crosses to the other row.
    const across = index < secondRow ? Math.min(index + secondRow, count - 1) : index - secondRow
    const target = {
      Home: 0, End: count - 1,
      ArrowLeft: previous, ArrowRight: next,
      ArrowUp: secondRow === -1 ? previous : across,
      ArrowDown: secondRow === -1 ? next : across,
    }[event.key]
    if (target === undefined) return
    event.preventDefault()
    items[target].focus()
  }
  return (
    <>
      <AppHeader onClose={() => drawer.close(true)} />
      <IslandScroll className="overscroll-contain">
        <div ref={menu} role="menu" aria-label="Apps" className="grid grid-cols-6 gap-y-1 px-2 pt-1 pb-1 @min-[30rem]:grid-cols-5 @min-[30rem]:px-3">
          {APPS.map(({ id, name }, index) => (
            <button key={id} type="button" role="menuitem"
              tabIndex={focused === index ? 0 : -1} onFocus={() => setFocused(index)}
              onKeyDown={event => navigate(event, index)}
              onClick={() => {
                drawer.close(current === id)
                if (current !== id) onChoose(id)
              }}
              className="group col-span-2 flex min-w-0 cursor-pointer flex-col items-center justify-center gap-1.5 rounded-row py-2 text-meta font-medium transition-colors hover:bg-tint focus-visible:-outline-offset-2 @max-[30rem]:nth-4:col-start-2 @min-[30rem]:col-span-1">
              <span className="grid size-9 place-items-center rounded-row bg-ink/10 text-ink motion-safe:transition-colors group-hover:bg-ink group-hover:text-paper [&>svg]:size-4.5">
                <AppIcon app={id} />
              </span>
              {name}
            </button>
          ))}
        </div>
      </IslandScroll>
    </>
  )
}

/** A standalone drawer grows out of Splash. With an app already open,
 * ChatApp shows the same grid above the preserved app instead. */
export function DrawerIsland({ island, phase }: { island: RefObject<HTMLElement | null>; phase: IslandPhase }) {
  const { openApp } = useShell()
  const drawer = useDrawer()
  useIslandDismiss(island, phase, focus => drawer.close(focus !== null))
  return <AppGrid phase={phase} onChoose={openApp} />
}
