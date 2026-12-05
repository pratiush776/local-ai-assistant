import { Menu } from '@base-ui/react/menu'
import { POPUP_MOTION } from '../theme/motion'
import { rem } from '../theme/rem'
import { MENU_ITEM } from './ChatMenu'
import { GridIcon, MailIcon } from './Icons'

const NO_CHAT = 'Open a chat first'

interface Props {
  /** The row's height and type, shared with the new-chat row. */
  size: string
  /** The menu is in the chats sheet, where there is no room beside the panel. */
  sheet: boolean
  /** Opens Mail in the open chat; not set on the new-chat screen, where Mail is off. */
  onOpenMail?: () => void
}

/**
 * The Apps button of the chats panel, drawn as the new-chat row is, and its menu: the apps
 * that open in the chat's island (Mail). The menu opens beside the panel; in the sheet,
 * under the button.
 */
export function AppsMenu({ size, sheet, onOpenMail }: Props) {
  return (
    <Menu.Root>
      <Menu.Trigger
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
            className={`flex w-44 flex-col overflow-hidden rounded-row border border-rule bg-paper py-1 text-ink ${POPUP_MOTION}`}
          >
            <Menu.Group>
              <Menu.GroupLabel className="px-4 pt-1.5 pb-1 text-label text-ink-muted">
                Apps
              </Menu.GroupLabel>
              <Menu.Item
                disabled={!onOpenMail}
                title={onOpenMail ? undefined : NO_CHAT}
                onClick={onOpenMail}
                className={`${MENU_ITEM} data-disabled:text-ink-muted`}
              >
                <MailIcon />
                Mail
              </Menu.Item>
            </Menu.Group>
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  )
}
