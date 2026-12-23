import { describe, expect, it } from 'vitest'
import { cardAnswer, saysWhat } from '../src/core/cardAnswer'

const add = { action: 'Add reminder', title: 'Add this reminder?' }
const forget = { action: 'Forget memory', title: 'Forget this memory?' }
const person = { action: 'Add to People', title: 'Add Tom Baker to People?' }
const saidTo = (card: typeof add, words: string, clear = true) => cardAnswer(card, words, clear)

describe('what words are to the card that waits', () => {
  it.each([
    'Yes.', 'yes', 'Yeah.', 'Yep!', 'Sure.', 'Okay.', 'OK', 'All right.', 'Yes, please.', 'Please do.', 'Go ahead.',
    'Do it.', 'Add it.', 'Save it.', 'Put it in.', 'Um, yes.', 'Oh yeah, sure.', 'Okay, do it.', 'Yes yes yes',
    'Sounds good.', 'Looks right.', "That's right.", 'thats fine', 'Perfect, thanks.', 'Of course!', 'Yes, Splash.',
    'Add reminder.', 'Add the reminder.', 'Yes, add this reminder please.', 'Okay then.',
  ])('takes %s as its yes', (words) => {
    expect(saidTo(add, words)).toBe('yes')
  })

  it.each([
    'No.', 'Nope', 'No, thanks.', 'No thank you.', 'No, no, no.', "Don't.", 'Don’t add it.', 'Please don’t.',
    'Do not do that.', 'Leave it.', 'Never mind.', 'nevermind', 'Cancel.', 'Forget it.', 'Not now.', 'Uh, no.',
  ])('takes %s as its no', (words) => {
    expect(saidTo(add, words)).toBe('no')
  })

  it.each(['Um…', 'Hmm.', 'Wait.', 'Hold on.', 'Wait, one second.', 'Let me think.', 'Stop.', 'Oh.', 'Well…', '…'])(
    'lets the person think at %s', (words) => {
      expect(saidTo(add, words)).toBe('wait')
    },
  )

  it.each(['Mm-hmm.', 'Uh-huh.', 'Right.', 'Yes. No, wait.', 'No, yes.', 'Yes, wait.', 'Okay, no.', 'Thanks.'])(
    'is not sure of %s', (words) => {
      expect(saidTo(add, words)).toBe('unsure')
    },
  )

  it.each([
    'Yes, but make it ten.', 'No, make it ten.', 'Make it ten.', 'Change it.', 'Yes and call Tom.', 'At five.',
    'Not Thursday, Friday.', 'What is on my list?', 'Yesterday.', 'Add milk to it.', 'Add the reminder for Friday.',
    'yeah '.repeat(13), 'wait a second '.repeat(200) + 'and',
  ])('takes %s as a message', (words) => {
    expect(saidTo(add, words)).toBe('message')
  })

  it("knows a card's own words: its button's, its question's, and its verb", () => {
    expect(saidTo(forget, 'Forget it.')).toBe('yes')
    expect(saidTo(forget, 'Leave it.')).toBe('no')
    expect(saidTo(person, 'Add to people.')).toBe('yes')
    expect(saidTo(person, 'Add Tom Baker to my people.')).toBe('yes')
    expect(saidTo(person, 'Add Tom Miller to people.')).toBe('message')
  })

  it('tells an answer that says what it answers from one that may be to something else', () => {
    const keep = { action: 'Keep these', no: 'Keep nothing', title: 'Should I keep these?' }
    for (const words of ['Yes, keep them.', 'Keep these.', 'Okay, keep it.', 'Keep nothing.', 'No, don’t keep them.']) {
      expect(saysWhat(keep, words), words).toBe(true)
    }
    for (const words of ['Okay.', 'Yes.', 'All right, sure.', 'No.', 'No, thanks.']) {
      expect(saysWhat(keep, words), words).toBe(false)
    }
  })

  it('takes a word that a noise is heard as for a yes only when it was clearly heard', () => {
    for (const words of ['Yeah.', 'Okay.', 'Perfect.', 'Oh yeah.', 'Right.']) {
      expect(saidTo(add, words, false), words).toBe('unsure')
    }
    for (const words of ['Yes.', 'Sure.', 'Do it.', 'Yeah, add it.', 'Add the reminder.']) {
      expect(saidTo(add, words, false), words).toBe('yes')
    }
    expect(saidTo(add, 'No.', false)).toBe('no')
    expect(saidTo(add, 'Ha ha ha.', false), 'nor is a laugh a message').toBe('unsure')
    expect(saidTo(add, 'Make it five instead.', false), 'said from afar').toBe('message')
  })
})
