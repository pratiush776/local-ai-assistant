import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Api } from '../src/core/api'
import { VoiceLane } from '../src/core/beat'
import type { ListenResult, VoiceFinal } from '../src/core/capture'
import { copyText } from '../src/core/decisions'
import { HandsFreeSession } from '../src/core/handsfree'
import { LiveTurns, type SendOptions } from '../src/core/live'
import type { Voice } from '../src/core/voice'
import { made, reminder, sse } from './helpers'

// A hands-free message, from its first pause to its whole: the session that hears, the live
// turns that send, take back and draw, and a backend the test answers for. The page around
// them only passes on what it is given, as the message box does.

const FIRST = "I've been thinking about my job, and"
const REST = "I'm not sure it's right for me."
const said = (text: string, more: Partial<VoiceFinal> = {}): VoiceFinal => ({ text, ms: 20, error: null, ...more })
const nothing = said('', { error: 'silence' })
const soon = () => new Promise((resolve) => setTimeout(resolve, 0))

/** One message as the backend has it: its stream, written by the test. */
function backendTurn(text: string, clientId: string, open: boolean) {
  const encoder = new TextEncoder()
  let id = 0
  let controller!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({ start: (c) => void (controller = c) })
  const push = (event: string, data: unknown) => controller.enqueue(encoder.encode(sse((id += 1), event, data)))
  push('turn', { thread_id: 't', client_id: clientId })
  return { text, clientId, open, body, push, lane: new VoiceLane() }
}

function rig({ spoken = true } = {}) {
  const sent: ReturnType<typeof backendTurn>[] = []
  const lanes: VoiceLane[] = []
  /** What the backend answers to a take-back; `later` holds the answer until the test gives it. */
  const answers = { taken: true, later: null as null | Promise<void> }
  const takenBack: string[] = []
  const api = {
    send: async (_id: string, text: string, clientId: string, _speak: unknown, _ids: unknown, _screen: unknown,
      options: { open?: boolean }) => {
      const turn = backendTurn(text, clientId, options.open === true)
      sent.push(turn)
      return new Response(turn.body, { headers: { 'content-type': 'text/event-stream' } })
    },
    takeBack: async (_id: string, clientId: string) => {
      const { taken } = answers
      await answers.later
      takenBack.push(clientId)
      if (taken) sent.find((turn) => turn.clientId === clientId)!.push('done', { stopped: 'taken_back' })
      return { taken }
    },
  } as unknown as Api
  const read = vi.fn(async () => 0)
  const live = new LiveTurns(api, {
    turnStarted() {}, turnEnded: read, unreachable() {}, shown() {}, changed() {}, undone() {},
  })

  let next: ListenResult
  const packets: { patience?: string; reopen?: boolean }[] = []
  const device = {
    start: async () => 'on', usable: true, settings: { echoCancellation: true }, rate: 16000, close() {},
    receive: undefined as ((samples: Float32Array) => void) | undefined,
  }
  const playback = {
    playing: false, speaking: false,
    paused: false,
    echo: () => false,
    words: '',
    spokenWords: () => playback.words,
    duck() {},
    pauseOutput: (paused: boolean) => { playback.paused = paused },
    current: () => ({ speaking: playback.speaking }),
    stopSpeaking: vi.fn(() => { playback.speaking = playback.playing = playback.paused = false }),
  }
  const voice = Object.assign(playback, {
    takeTap: () => ({ device, blocks: [] }),
    transport: {
      listen: async (_id: string, _seq: number, _mode: string, _pcm: ArrayBuffer, _finish: boolean, _signal: unknown,
        turn: { patience?: string; reopen?: boolean }) => {
        packets.push(turn)
        return next
      },
      closeListen: async () => {},
    },
  }) as unknown as Voice

  const session = new HandsFreeSession()
  const given: string[] = []
  const options = (): SendOptions => {
    const lane = spoken ? new VoiceLane() : undefined
    if (lane) lanes.push(lane)
    return { voiceInput: true, speak: spoken || undefined, lane, open: session.sent }
  }
  session.attach((final) => {
    given.push(final.text)
    void live.send('t', final.text, 3, options())
  })
  /** One packet of sound, and what the listener makes of it. */
  const hear = async (result: Partial<ListenResult> = {}) => {
    next = { hearing: false, candidate: false, pending: false, partial: '', certain: '', reopened: false, final: null, ...result }
    device.receive?.(new Float32Array(1024).fill(0.2))
    await soon()
  }
  return {
    live, session, sent, lanes, answers, takenBack, packets, playback, given, read, hear,
    /** The message as it is drawn: its words, and the answer under them. */
    drawn: () => {
      const entry = live.get('t')
      return entry && { place: entry.place, text: entry.goesOn ?? entry.turn.user,
        answer: entry.goesOn === null ? copyText(entry.turn.parts) : null }
    },
    /** On, with the first half said and sent. */
    async start(text = FIRST) {
      await session.start(voice, true)
      await hear({ hearing: true, partial: text })
      await hear({ final: said(text) })
      expect(sent.map((turn) => [turn.text, turn.open])).toEqual([[text, true]])
    },
    /** The answer sounds, less than a second of it so far. */
    speak(words = 'That sounds hard.') {
      playback.playing = playback.speaking = true
      playback.words = words
    },
  }
}

describe('a hands-free message the person goes on with', () => {
  afterEach(() => vi.useRealTimers())

  it('is one message, recognised as one, whose text grows where it stands', async () => {
    const page = rig()
    await page.start()
    const { place } = page.drawn()!
    await page.hear({ hearing: true })
    expect(page.takenBack, 'a sound is no word yet').toEqual([])
    await page.hear({ hearing: true, partial: "I'm not" })
    expect(page.takenBack).toEqual([page.sent[0].clientId])
    expect(page.drawn()).toEqual({ place, text: `${FIRST} I'm not`, answer: null })
    await page.hear({ hearing: true, partial: `${FIRST} I'm not sure`, reopened: true })
    expect(page.packets.map((packet) => packet.reopen)).toEqual([false, false, false, false, true])
    expect(page.drawn()).toEqual({ place, text: `${FIRST} I'm not sure`, answer: null })
    expect(page.sent).toHaveLength(1)
    await page.hear({ final: said(`${FIRST} ${REST}`, { reopened: true }) })
    expect(page.sent.map((turn) => turn.text)).toEqual([FIRST, `${FIRST} ${REST}`])
    expect(page.drawn()).toEqual({ place, text: `${FIRST} ${REST}`, answer: '' })
    expect(page.live.get('t')!.base).toBe(3)
    expect(page.session.details().goesOn).toBeNull()
    expect(page.read, 'the chat was never read with the half in it').not.toHaveBeenCalled()
  })

  it('goes on a second time: all three parts are one message', async () => {
    const page = rig()
    await page.start('One')
    await page.hear({ hearing: true, partial: 'two' })
    await page.hear({ final: said('two') }) // ended before the listener could put them together
    expect(page.given).toEqual(['One', 'One two'])
    await page.hear({ hearing: true, partial: 'three' })
    await page.hear({ hearing: true, partial: 'two three', reopened: true })
    expect(page.drawn()!.text).toBe('One two three')
    await page.hear({ final: said('Two, three.', { reopened: true }) })
    expect(page.given.at(-1)).toBe('One Two, three.')
  })

  it('answers what was sent when nothing but a cough follows, and holds the sound back for that long', async () => {
    const page = rig()
    await page.start()
    await page.hear({ hearing: true })
    page.speak() // the answer is ready while the sound goes on
    await page.hear({ hearing: true })
    expect(page.playback.paused).toBe(true)
    await page.hear({ hearing: true, partial: 'Um' })
    await page.hear({ final: said('Um') })
    expect(page.playback.paused).toBe(false)
    expect(page.playback.playing).toBe(true)
    await page.hear({ hearing: true })
    await page.hear({ final: nothing })
    expect(page.takenBack).toEqual([])
    expect(page.given).toEqual([FIRST])
    // What the listener keeps is the cough: the words that follow are joined as text.
    await page.hear({ hearing: true, partial: "I'm" })
    await page.hear({ final: said(REST) })
    expect(page.packets.some((packet) => packet.reopen)).toBe(false)
    expect(page.given.at(-1)).toBe(`${FIRST} ${REST}`)
  })

  it('takes a noise before the answer sounds for nothing said', async () => {
    const page = rig()
    await page.start()
    await page.hear({ hearing: true })
    await page.hear({ final: nothing })
    expect(page.given).toEqual([FIRST])
  })

  it('stops an answer that has sounded for less than a second, and not one heard for longer', async () => {
    for (const heard of [false, true]) {
      const page = rig()
      await page.start()
      page.speak()
      if (heard) page.lanes[0].heard(true)
      await page.hear({ hearing: true, partial: "I'm" })
      expect(page.takenBack).toHaveLength(heard ? 0 : 1)
      expect(page.playback.playing).toBe(heard)
      await page.hear({ final: said(REST) })
      expect(page.playback.playing).toBe(false)
      expect(page.given.at(-1)).toBe(heard ? REST : `${FIRST} ${REST}`)
    }
  })

  it("is not taken back for Splash's own sentence coming back through the speaker", async () => {
    const page = rig()
    await page.start()
    page.speak('Let me check your calendar.')
    await page.hear({ hearing: true, partial: 'check your calendar' })
    await page.hear({ final: said('Check your calendar.') })
    expect(page.takenBack).toEqual([])
    expect(page.given).toEqual([FIRST])
  })

  it.each([
    ['a question card', 'decision', reminder('q')],
    ['a list', 'show', { id: 's', app: 'mail', tab: null, title: 'Mail', rows: [], open: null }],
  ])('stands once %s of its answer is drawn', async (_name, event, data) => {
    const page = rig()
    await page.start()
    page.sent[0].push(event, data)
    await soon()
    await page.hear({ hearing: true, partial: "I'm" })
    expect(page.takenBack).toEqual([])
  })

  it('stands from its first words drawn when the answer is not spoken', async () => {
    for (const spoken of [true, false]) {
      const page = rig({ spoken })
      await page.start()
      page.sent[0].push('delta', { text: 'That sounds hard.' })
      page.lanes[0]?.sound(2, 0) // its sound is on its way: the words are drawn with it
      await vi.waitFor(() => expect(page.drawn()!.answer).toBe('That sounds hard.'))
      await page.hear({ hearing: true, partial: "I'm" })
      expect(page.takenBack).toHaveLength(spoken ? 1 : 0)
    }
  })

  it('stands once a change was made for it', async () => {
    const page = rig()
    await page.start()
    page.sent[0].push('change', { change: reminder('r1'), outcome: 'done', undo: 'open' })
    await vi.waitFor(() => expect(page.live.get('t')!.turn.parts).toEqual([made(reminder('r1'))]))
    await page.hear({ hearing: true, partial: "I'm" })
    expect(page.takenBack).toHaveLength(0)
  })

  it('leaves the message and its answer when the backend does not take it back: the rest is a second one', async () => {
    const page = rig()
    page.answers.taken = false
    await page.start()
    await page.hear({ hearing: true, partial: "I'm" })
    await page.hear({ hearing: true, partial: "I'm not sure" })
    expect(page.drawn()).toMatchObject({ text: FIRST, answer: '' })
    expect(page.session.details()).toMatchObject({ partial: "I'm not sure", goesOn: null })
    page.sent[0].push('delta', { text: 'That sounds hard.' })
    page.lanes[0].silent()
    await vi.waitFor(() => expect(page.drawn()!.answer).toBe('That sounds hard.'))
    await page.hear({ final: said(REST) })
    expect(page.given).toEqual([FIRST, REST])
    expect(page.packets.some((packet) => packet.reopen)).toBe(false)
  })

  it('reads the chat again before the second message when the first had its answer', async () => {
    const page = rig()
    page.answers.taken = false
    await page.start()
    page.sent[0].push('done', { stopped: null })
    await soon()
    expect(page.read, 'a message that can be taken back is not read back yet').not.toHaveBeenCalled()
    await page.hear({ hearing: true, partial: "I'm" })
    expect(page.read).toHaveBeenCalledOnce()
    expect(page.drawn()).toBeUndefined()
  })

  it('waits with what was said for the answer of the backend', async () => {
    for (const taken of [true, false]) {
      const page = rig()
      let answer = () => {}
      page.answers.later = new Promise((resolve) => (answer = resolve))
      page.answers.taken = taken
      await page.start()
      await page.hear({ hearing: true, partial: "I'm" })
      await page.hear({ final: said(REST) })
      expect(page.given).toEqual([FIRST])
      answer()
      await soon()
      expect(page.given.at(-1)).toBe(taken ? `${FIRST} ${REST}` : REST)
      await page.hear()
      expect(page.packets.some((packet) => packet.reopen), 'nothing is heard any more').toBe(false)
    }
  })

  it('takes a last word that came with no partial before it as its rest', async () => {
    const page = rig()
    await page.start()
    await page.hear({ final: said('Today.') })
    expect(page.takenBack).toHaveLength(1)
    expect(page.given.at(-1)).toBe(`${FIRST} Today.`)
  })

  it('is sent again as it was when the word was none after all', async () => {
    const page = rig()
    await page.start()
    await page.hear({ hearing: true, partial: 'I' })
    await page.hear({ final: said('Ahem.') })
    expect(page.sent.map((turn) => turn.text)).toEqual([FIRST, FIRST])
    expect(page.drawn()).toMatchObject({ text: FIRST, answer: '' })
  })

  it('is sent again as it was, silently, when the chat is left while it is gone on with', async () => {
    const page = rig()
    let answer = () => {}
    page.answers.later = new Promise((resolve) => (answer = resolve))
    await page.start()
    await page.hear({ hearing: true, partial: "I'm" })
    page.session.stop()
    answer()
    await soon()
    expect(page.sent.map((turn) => [turn.text, turn.open])).toEqual([[FIRST, true], [FIRST, false]])
    expect(page.given, 'nothing half said is given to the next chat').toEqual([FIRST])
    expect(page.drawn()).toMatchObject({ text: FIRST, answer: '' })
    page.sent[1].push('done', { stopped: null })
    await vi.waitFor(() => expect(page.drawn()).toBeUndefined())
  })

  it('goes with its rest when the person cancels it', async () => {
    const page = rig()
    await page.start()
    await page.hear({ hearing: true, partial: "I'm" })
    page.session.cancel()
    await soon()
    expect(page.sent).toHaveLength(1)
    expect(page.drawn()).toBeUndefined()
    expect(page.session.details().goesOn).toBeNull()
  })

  it('is read back with the chat once a second of its answer has sounded', async () => {
    const page = rig()
    await page.start()
    page.sent[0].push('delta', { text: 'Yes.' })
    page.sent[0].push('done', { stopped: null })
    await soon()
    expect(page.drawn()).toMatchObject({ text: FIRST, answer: 'Yes.' })
    page.lanes[0].heard(true)
    await soon()
    expect(page.read).toHaveBeenCalledOnce()
    expect(page.drawn()).toBeUndefined()
  })
})
