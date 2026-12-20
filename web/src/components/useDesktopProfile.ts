import type { DesktopProfile } from '../core/api'
import { createContext, useContext } from 'react'
import { useServices } from '../services'

export const Profile = createContext<DesktopProfile | null>(null)

/** Only the personal desktop window supplies a profile, even when the name is blank. */
export function useDesktopProfile() {
  const profile = useContext(Profile)
  const { privateSession } = useServices()
  return privateSession ? null : profile
}
