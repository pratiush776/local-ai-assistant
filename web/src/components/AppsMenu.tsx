import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react'
import { Menu } from '@base-ui/react/menu'
import { APP_SWITCHER_ID, APPS, appName } from '../core/apps'
import type { AppId } from '../core/types'
import { POPUP_MOTION } from '../theme/motion'
import { ROW_HOVER } from '../theme/panel'
import { rem } from '../theme/rem'
import { MENU_ITEM } from './ChatMenu'
import { AppIcon, ChevronIcon, GridIcon, TickIcon } from './Icons'

/**
 * The attribute on the Apps button and its menu, and on the layer of the island's own
 * apps menu: a press on any of them is not a press outside the island (ChatApp), so
 * choosing another app switches the island to it without closing it first, and a press
 * anywhere while the island's menu is open closes that menu alone.
 */
export const APPS_MENU = 'data-apps-menu'

const marked = { [APPS_MENU]: '' }

const POPUP = `flex w-44 flex-col overflow-hidden rounded-row border border-rule bg-paper py-1 text-ink ${POPUP_MOTION}`
const LABEL = 'px-4 pt-1.5 pb-1 text-label text-ink-muted'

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

interface Props {
  /** The row's height and type, shared with the new-chat row. */
  size: string
  /** The menu is in the chats sheet, where there is no room beside the panel. */
  sheet: boolean
  /**
   * Opens the app in the open chat's island, or, on the new-chat screen, over it, in its
   * draft chat.
   */
  onOpenApp: (app: AppId) => void
}

/**
 * The Apps button of the chats panel, drawn as the new-chat row is, and its menu: the apps
 * that open in the chat's island (Mail, Reminders, Calendar, Clock). The menu opens beside
 * the panel; in the sheet, under the button.
 */
export function AppsMenu({ size, sheet, onOpenApp }: Props) {
  const press = useDip()
  return (
    <Menu.Root>
      <Menu.Trigger
        {...marked}
        {...press}
        className={`flex cursor-pointer items-center gap-2 rounded-row ps-3 pe-3 text-start font-medium hover:text-ink-muted ${ROW_HOVER} pointer-fine:data-popup-open:bg-tint ${size}`}
      >
        <GridIcon />
        Apps
      </Menu.Trigger>
      <Menu.Portal>
        <AppsPopup side={sheet ? 'bottom' : 'right'} align="start">
          <Menu.Group>
            <Menu.GroupLabel className={LABEL}>Apps</Menu.GroupLabel>
            {APPS.map((app) => (
              <Menu.Item key={app.id} onClick={() => onOpenApp(app.id)} className={MENU_ITEM}>
                <AppIcon app={app.id} />
                {app.name}
              </Menu.Item>
            ))}
          </Menu.Group>
        </AppsPopup>
      </Menu.Portal>
    </Menu.Root>
  )
}

interface SwitcherProps {
  /** The app open in the island (an app the page does not know included). */
  app: string
  /** The rows and the tabs wait (a question is about a row, or a turn runs): so does this. */
  locked: boolean
  /** Opens another app in the island, as the Apps menu of the chats panel does. */
  onOpenApp: (app: AppId) => void
}

/**
 * The open app's name at the head of the island, as a button with a small chevron: it
 * opens the menu of the apps under it, the open one ticked. Another app chosen takes this
 * one's place in the island; the open one only closes the menu. While the rows wait it is
 * off, as the tabs are: it keeps its place and its focus, and its menu does not open (an
 * open one closes). Its target is 2.75rem high; the pill it shows is smaller.
 */
export function AppSwitcher({ app, locked, onOpenApp }: SwitcherProps) {
  const [open, setOpen] = useState(false)
  if (open && locked) setOpen(false)
  const name = appName(app)
  const press = useDip()
  return (
    <Menu.Root open={open} onOpenChange={(next) => setOpen(next && !locked)}>
      <Menu.Trigger
        {...press}
        id={APP_SWITCHER_ID}
        aria-label={`Switch app, current: ${name}`}
        aria-disabled={locked || undefined}
        className={`group flex min-h-11 items-center rounded-full outline-none ${
          locked ? 'cursor-default' : 'cursor-pointer'
        }`}
      >
        {/* The focus ring is drawn round the pill, as on any other button. Switching app,
            the island folds into this pill (ISLAND_TITLE). */}
        <span
          data-island-title=""
          className="flex min-h-8 items-center gap-2 rounded-full bg-ink ps-3 pe-2.5 text-[0.875rem] font-semibold text-paper outline-offset-2 outline-ink group-focus-visible:outline-2 @max-[32rem]:min-h-7 @max-[32rem]:text-meta"
        >
          <AppIcon app={app} />
          {name}
          <ChevronIcon />
        </span>
      </Menu.Trigger>
      {/* Marked as a whole, so the layer that keeps the rest of the page from presses
          while the menu is open is not outside the island either. */}
      <Menu.Portal {...marked}>
        <AppsPopup side="bottom" align="center">
          <Menu.RadioGroup
            value={app}
            onValueChange={(chosen: AppId) => {
              if (chosen !== app) onOpenApp(chosen)
            }}
          >
            <Menu.GroupLabel className={LABEL}>Apps</Menu.GroupLabel>
            {APPS.map((item) => (
              <Menu.RadioItem key={item.id} value={item.id} closeOnClick className={MENU_ITEM}>
                <AppIcon app={item.id} />
                {item.name}
                <Menu.RadioItemIndicator className="ms-auto flex">
                  <TickIcon />
                </Menu.RadioItemIndicator>
              </Menu.RadioItem>
            ))}
          </Menu.RadioGroup>
        </AppsPopup>
      </Menu.Portal>
    </Menu.Root>
  )
}

/**
 * The menu of the apps, opened from its button on its `side`: a small paper panel with a
 * hairline edge, which grows from the button as it fades in. Drawn only while the menu is
 * open.
 */
function AppsPopup({
  side,
  align,
  children,
}: {
  side: 'right' | 'bottom'
  align: 'start' | 'center'
  children: ReactNode
}) {
  return (
    <Menu.Positioner
      side={side}
      align={align}
      sideOffset={() => rem(0.25)}
      collisionPadding={rem(0.75)}
    >
      <Menu.Popup {...marked} className={POPUP}>
        {children}
      </Menu.Popup>
    </Menu.Positioner>
  )
}
