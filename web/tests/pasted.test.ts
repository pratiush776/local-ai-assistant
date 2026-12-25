import { describe, expect, it, vi } from 'vitest'
import { createApi, type Api } from '../src/core/api'
import { LiveTurns, type OpenMessage } from '../src/core/live'
import { isPaste, pastedPieces, stretchesAfter, type Stretch } from '../src/core/pasted'
import { EMPTY_DRAFT, editDraft, mergeDraft, pastedInto } from '../src/core/spokenInput'
import { WaitingMessages, type WaitingMessage } from '../src/core/waiting'

/** A message field: each edit puts `words` in the place of `[from, to)`, as a person does. */
function field() {
  let text = ''
  let stretches: Stretch[] = []
  const edit = (words: string, from: number, to: number, pasted: boolean) => {
    const after = text.slice(0, from) + words + text.slice(to)
    stretches = stretchesAfter(text, stretches, after, pasted)
    text = after
  }
  const at = (words: string) => {
    const from = text.indexOf(words)
    if (from < 0) throw new Error(`no "${words}" in "${text}"`)
    return from
  }
  const page = {
    /** Typed letter by letter at `from`, the end unless given. */
    type(words: string, from = text.length) {
      for (const letter of words) {
        edit(letter, from, from, false)
        from += letter.length
      }
      return page
    },
    paste(words: string, from = text.length, to = from) {
      edit(words, from, to, true)
      return page
    },
    pasteOver(old: string, words: string) {
      return page.paste(words, at(old), at(old) + old.length)
    },
    remove(words: string) {
      edit('', at(words), at(words) + words.length, false)
      return page
    },
    at,
    text: () => text,
    stretches: () => stretches,
    pieces: () => pastedPieces(text, stretches),
  }
  return page
}

const AD = 'We hire a plumber in Leeds.'

describe('the pasted stretches of a text', () => {
  it('are none in a text only typed', () => {
    expect(field().type('I live in Leeds').stretches()).toEqual([])
  })

  it('are what a paste put in, and not what is typed before or behind it', () => {
    const page = field().type('Sum up: ').paste(AD).type(' Is it for me?')
    expect(page.stretches()).toEqual([{ from: 8, to: 8 + AD.length }])
    expect(page.pieces()).toEqual([AD])
  })

  it('stay with an edit behind them and move with one in front', () => {
    const page = field().paste(AD).type(' Well?')
    expect(page.stretches()).toEqual([{ from: 0, to: AD.length }])
    page.type('Look: ', 0)
    expect(page.stretches()).toEqual([{ from: 6, to: 6 + AD.length }])
    page.remove('Look')
    expect(page.stretches()).toEqual([{ from: 2, to: 2 + AD.length }])
  })

  it('are split by what is typed inside', () => {
    const page = field().paste(AD)
    page.type('(my job) ', page.at('plumber'))
    expect(page.text()).toBe('We hire a (my job) plumber in Leeds.')
    expect(page.pieces()).toEqual(['We hire a', 'plumber in Leeds.'])
  })

  it('stay one when a part is deleted, or what split them', () => {
    const page = field().paste(AD).remove(' in Leeds')
    expect(page.stretches()).toEqual([{ from: 0, to: 'We hire a plumber.'.length }])
    page.type('new ', page.at('plumber'))
    expect(page.stretches()).toHaveLength(2)
    page.remove('new ')
    expect(page.stretches()).toEqual([{ from: 0, to: 'We hire a plumber.'.length }])
  })

  it('are gone when deleted whole, also with text around them', () => {
    expect(field().type('Look: ').paste(AD).type(' Well?').remove(AD).stretches()).toEqual([])
    expect(field().type('Look: ').paste(AD).type(' Well?').remove(`: ${AD} W`).stretches()).toEqual([])
  })

  it('lose the part a deletion across their edge took', () => {
    expect(field().paste(AD).type(' Well?').remove('Leeds. We').pieces()).toEqual(['We hire a plumber in'])
  })

  it('are two for two pastes, and an edit between them moves the second alone', () => {
    const page = field().paste(AD).type(' and ').paste('A letter.')
    expect(page.pieces()).toEqual([AD, 'A letter.'])
    page.type(' then', page.at(' and') + 4)
    expect(page.text()).toBe(`${AD} and then A letter.`)
    expect(page.pieces()).toEqual([AD, 'A letter.'])
    expect(page.stretches()[0]).toEqual({ from: 0, to: AD.length })
  })

  it('become one where they touch', () => {
    const page = field().paste(AD).paste(' Call Sam.')
    expect(page.stretches()).toEqual([{ from: 0, to: page.text().length }])
    page.paste('Hello. ', 0)
    expect(page.stretches()).toEqual([{ from: 0, to: page.text().length }])
    page.pasteOver('plumber', 'baker')
    expect(page.stretches()).toEqual([{ from: 0, to: page.text().length }])
  })

  it('stay in the order of the text', () => {
    const page = field().type('one two').paste(AD).paste('A letter.', 3)
    expect(page.pieces()).toEqual(['A letter.', AD])
  })

  it('are the whole text after select all and paste', () => {
    const page = field().type('My own words').paste(AD).pasteOver(`My own words${AD}`, 'Quite another text')
    expect(page.stretches()).toEqual([{ from: 0, to: page.text().length }])
  })

  it('move by an emoji as the text counts it, and never hold half of one', () => {
    const page = field().paste(AD).type('👍 ', 0)
    expect(page.pieces()).toEqual([AD])
    // 😀 and 😁 begin with the same half; 😀 and 🨀 end with the same one.
    for (const [old, other] of [['😀', '😁'], ['😀', '🨀']]) {
      expect(field().type(`a${old}b`).pasteOver(old, other).pieces()).toEqual([other])
      const own = field().paste(`a${old}b`)
      const typed = `a${other}b`
      expect(pastedPieces(typed, stretchesAfter(own.text(), own.stretches(), typed, false))).toEqual(['a', 'b'])
    }
  })

  it('take no typed word in by more than a letter repeated at the seam', () => {
    // The last letter of the paste is the first one typed, and the other way round.
    const behind = field().paste('Call Sam').type('my friend')
    expect(behind.pieces()).toEqual(['Call Sam'])
    const before = field().paste('my letter').type('from him', 0)
    expect(before.text()).toBe('from himmy letter')
    expect(before.pieces().join(' ')).not.toContain('him')
    expect(before.pieces().join('').length).toBe('my letter'.length)
    const pasted = field().type('Sam').paste('my letter')
    expect(pasted.pieces()).toEqual(['my letter'])
  })
})

describe('the pasted pieces', () => {
  it('stand as they do in the text, without white space around them, none of them empty', () => {
    const page = field().paste('\n  Dear Sam,\n\nCome  over. \n').type('why?').paste('  \n')
    expect(page.pieces()).toEqual(['Dear Sam,\n\nCome  over.'])
    expect(page.text()).toContain(page.pieces()[0])
  })
})

describe('an input event', () => {
  it('pastes when it says so', () => {
    const says = (inputType?: string) => isPaste({ inputType } as unknown as Event)
    expect(['insertFromPaste', 'insertFromDrop', 'insertFromPasteAsQuotation'].map(says)).toEqual([true, true, true])
    expect(['insertText', 'insertReplacementText', 'deleteByCut', undefined].map(says)).toEqual([false, false, false, false])
  })
})

describe('the pasted texts of a message', () => {
  it('stay right as a refused message or a recording joins a draft', () => {
    const pastedDraft = (text: string, words: string) => ({
      ...EMPTY_DRAFT, text, pasted: [{ from: text.indexOf(words), to: text.indexOf(words) + words.length }],
    })
    const refused = pastedDraft(`Sum up: ${AD}`, AD)
    expect(mergeDraft(EMPTY_DRAFT, refused)).toEqual(refused)
    const both = mergeDraft(pastedDraft('See A letter.  \n', 'A letter.  \n'), refused)
    expect(both.text).toBe(`See A letter. Sum up: ${AD}`)
    expect(pastedPieces(both.text, both.pasted)).toEqual(['A letter.', AD])
    const said = mergeDraft(refused, { ...EMPTY_DRAFT, text: 'Is it for me?', voiceInput: true })
    expect(pastedPieces(said.text, said.pasted)).toEqual([AD])
  })

  it('count one that was taken out only once Undo has brought it back', () => {
    const cleared = editDraft(editDraft(EMPTY_DRAFT, AD, true), '', false)
    expect(pastedInto(cleared)).toEqual([])
    const back = editDraft(cleared, AD, false) // Undo does not say that it was pasted
    expect(back.pasted).toEqual([])
    expect(pastedInto(editDraft(back, `${AD} Is it for me?`, false))).toEqual([AD])
    expect(pastedInto(mergeDraft({ ...EMPTY_DRAFT, text: 'Look:' }, back))).toEqual([AD])
  })

  it('hold each once, as it stands after an edit', () => {
    const draft = editDraft(EMPTY_DRAFT, `${AD}\n`, true)
    expect(pastedInto(draft)).toEqual([AD])
    expect(pastedInto(editDraft(draft, 'We hire a plumber', false))).toEqual(['We hire a plumber'])
  })

  it('are in the body when there are any, and only then', async () => {
    const bodies: object[] = []
    vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
      bodies.push(JSON.parse(init.body as string) as object)
      return new Response(null, { status: 204 })
    })
    try {
      const api = createApi('')
      await api.send('t', AD, 'a', false, [], null, { pasted: [AD] })
      await api.send('t', 'Hi', 'b', false, [], null, { pasted: [] })
      await api.send('t', 'Hi', 'c')
    } finally {
      vi.unstubAllGlobals()
    }
    expect(bodies[0]).toMatchObject({ text: AD, pasted: [AD] })
    expect(bodies[1]).not.toHaveProperty('pasted')
    expect(bodies[2]).not.toHaveProperty('pasted')
  })

  it('go with a message sent again, and stay on its turn for Try again', async () => {
    const sent: unknown[] = []
    const api = {
      send: async (...args: Parameters<Api['send']>) => {
        sent.push(args[6]?.pasted)
        return new Response(new ReadableStream(), { headers: { 'content-type': 'text/event-stream' } })
      },
      takeBack: async () => ({ taken: true }),
    } as unknown as Api
    const live = new LiveTurns(api, { turnStarted() {}, turnEnded: async () => 0, unreachable() {}, shown() {}, changed() {}, undone() {} })
    let message: OpenMessage | undefined
    await live.send('t', AD, 0, { voiceInput: true, pasted: [AD], open: (open) => (message = open) })
    expect(live.get('t')?.turn.pasted).toEqual([AD])
    expect(await message?.takeBack()).toBe(true)
    message?.sendAgain()
    await vi.waitFor(() => expect(sent).toEqual([[AD], [AD]]))
    live.dispose()
  })

  it('wait in line with their message', async () => {
    const queue = new WaitingMessages()
    queue.add('t', AD, { pasted: [AD] })
    const posted: WaitingMessage[] = []
    await queue.flush(async (message) => {
      posted.push(message)
      return 'started'
    })
    expect(posted[0].pasted).toEqual([AD])
  })
})
