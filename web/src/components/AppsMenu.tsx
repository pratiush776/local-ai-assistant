import { Menu } from '@base-ui/react/menu'
import { APPS } from '../core/apps'
import type { AppId } from '../core/types'
import { POPUP_MOTION } from '../theme/motion'
import { rem } from '../theme/rem'
import { MENU_ITEM } from './ChatMenu'
import { AppIcon, GridIcon } from './Icons'

/**
 * The attribute on the Apps button and its menu: a press on either is not a press outside
 * the island (ChatApp), so choosing another app swaps it in place.
 */
export const APPS_MENU = 'data-apps-menu'

interface Props {
  /** The row's height and type, shared with the new-chat row. */
  size: string
  /** The menu is in the chats sheet, where there is no room beside the panel. */
  sheet: boolean
  /** Opens the app in the open chat's island, or, on the new-chat screen, in a new chat. */
  onOpenApp: (app: AppId) => void
}

/**
 * The Apps button of the chats panel, drawn as the new-chat row is, and its menu: the apps
 * that open in the chat's island (Mail, Reminders, Calendar, Clock). The menu opens beside
 * the panel; in the sheet, under the button.
 */
export function AppsMenu({ size, sheet, onOpenApp }: Props) {
  const marked = { [APPS_MENU]: '' }
  return (
    <Menu.Root>
      <Menu.Trigger
        {...marked}
        className={`flex cursor-pointer items-center gap-2 rounded-row ps-3 pe-3 text-start font-medium hover:text-ink-muted ${size}`}
      >
        <GridIcon />
        Apps
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner
          side={sheet ? 'bottom' : 'right'}
          align="start"
          sideOffset={() => rem(0.25)}
          collisionPadding={rem(0.75)}
        >
          <Menu.Popup
            {...marked}
            className={`flex w-44 flex-col overflow-hidden rounded-row border border-rule bg-paper py-1 text-ink ${POPUP_MOTION}`}
          >
            <Menu.Group>
              <Menu.GroupLabel className="px-4 pt-1.5 pb-1 text-label text-ink-muted">
                Apps
              </Menu.GroupLabel>
              {APPS.map((app) => (
                <Menu.Item key={app.id} onClick={() => onOpenApp(app.id)} className={MENU_ITEM}>
                  <AppIcon app={app.id} />
                  {app.name}
                </Menu.Item>
              ))}
            </Menu.Group>
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  )
}
