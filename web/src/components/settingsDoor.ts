import { Dialog } from '@base-ui/react/dialog'
import type { SectionId } from './Settings'

/** Settings opened from elsewhere on the page: the handle of `SettingsDoor`'s dialog. */
export const SETTINGS_DOOR = Dialog.createHandle<SectionId>()

/**
 * Opens Settings on `section`, from anywhere on the page: a refused send's "Allow sending
 * in Settings", Mail's "Connect Gmail". The dialog is `SettingsDoor`'s, which the shell
 * always holds (the chats panel, and its Settings button, may not be on the page).
 */
export function openSettings(section: SectionId) {
  SETTINGS_DOOR.openWithPayload(section)
}
