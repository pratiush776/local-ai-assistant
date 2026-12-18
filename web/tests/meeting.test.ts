import { describe, expect, it } from 'vitest'
import { asksForMeeting, aboutMe, ABOUT_TAB } from '../src/core/meeting'

describe('personal introduction commands', () => {
  it.each(['Get to know me', 'Could you get to know me?', 'Splash, get to know me please.', ' Start an introduction '])(
    'recognizes a direct request: %s', text => expect(asksForMeeting(text)).toBe(true),
  )
  it.each(['Do not get to know me.', 'Help with a “get to know me” post', 'Get to know me and book a meeting', 'Get to know me better by reading my email'])(
    'leaves ordinary conversation in place: %s', text => expect(asksForMeeting(text)).toBe(false),
  )
  it('treats only the local About me tab as owner review', () => {
    expect(aboutMe({ app: 'knowledge', list: { tab: ABOUT_TAB }, open: null })).toBe(true)
    expect(aboutMe({ app: 'knowledge', list: { q: ABOUT_TAB }, open: null })).toBe(false)
    expect(aboutMe({ app: 'mail', list: { tab: ABOUT_TAB }, open: null })).toBe(false)
    expect(aboutMe(null)).toBe(false)
  })
})
