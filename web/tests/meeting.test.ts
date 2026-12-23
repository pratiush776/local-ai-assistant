import { describe, expect, it } from 'vitest'
import { aboutMe, ABOUT_TAB } from '../src/core/meeting'

describe('About me', () => {
  it('treats only the local About me tab as owner review', () => {
    expect(aboutMe({ app: 'knowledge', list: { tab: ABOUT_TAB }, open: null })).toBe(true)
    expect(aboutMe({ app: 'knowledge', list: { q: ABOUT_TAB }, open: null })).toBe(false)
    expect(aboutMe({ app: 'mail', list: { tab: ABOUT_TAB }, open: null })).toBe(false)
    expect(aboutMe(null)).toBe(false)
  })
})
