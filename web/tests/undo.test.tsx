import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Answer } from '../src/components/Answer'
import { ReceiptLine } from '../src/components/ReceiptLine'
import { ApiError, createApi, type Api } from '../src/core/api'
import { receiptOf } from '../src/core/decisions'
import type { LiveTurns } from '../src/core/live'
import { Looks } from '../src/core/looks'
import type { Part, Thread, Turn, Undo } from '../src/core/types'
import { answeredPress, changeOf, drawnUndo, failedPress, withUndo, type UndoPress } from '../src/core/undo'
import { changeUndone, ServicesContext, threadQuery, undoChange, type Services } from '../src/services'
import { asked, made, reminder, text } from './helpers'

const CHANGE = reminder('r1')
const LINE = 'Reminder added · Submit the receipt, Thursday, December 10 at 4:00 PM'

afterEach(() => vi.unstubAllGlobals())

describe('what a receipt offers', () => {
  it('is set on the change it names, asked about or made at once, and on no other', () => {
    const parts = [text('Sure.'), made(CHANGE), asked(reminder('r2'), 'done', 'open')]
    expect(withUndo(parts, 'r1', 'done')).toEqual([parts[0], made(CHANGE, 'done'), parts[2]])
    expect(withUndo(parts, 'r2', null)).toEqual([parts[0], parts[1], asked(reminder('r2'), 'done')])
    expect(withUndo(parts, 'r9', 'done')).toBe(parts)
    expect(withUndo(parts, 'r1', 'open')).toBe(parts)
    expect(changeOf(parts[0])).toBeNull()
  })

  it('stays undone after a press, whatever an older reading of the chat says', () => {
    const undone: UndoPress = { undo: 'done', line: null }
    expect(drawnUndo('open', undone)).toBe('done')
    expect(drawnUndo('open', undefined)).toBe('open')
    // One that could not be undone, and then was in words, says so.
    expect(drawnUndo('done', failedPress(new Error('gone')))).toBe('done')
  })

  it('follows the four answers to a press', () => {
    expect(answeredPress('done', 'Removed again: "Submit the receipt".')).toEqual({ undo: 'done', line: null })
    const since = '"Submit the receipt" was changed since, so I left it as it is.'
    expect(answeredPress(null, since)).toEqual({ undo: null, line: since })
    expect(failedPress(new ApiError(409, '', 'busy'))).toEqual({ undo: 'open', line: expect.stringMatching(/\w/) })
    expect(failedPress(new ApiError(409, '', 'away')).line).not.toBe(failedPress(new ApiError(409, '', 'busy')).line)
    for (const error of [new ApiError(500, ''), new ApiError(404, '', 'not_found'), new TypeError('fetch failed')]) {
      expect(failedPress(error)).toEqual({ undo: 'open', line: "Couldn't undo that just now." })
    }
  })
})

describe('the receipt line', () => {
  const draw = (undo: Undo, press?: UndoPress, motion: 'still' | 'arriving' = 'still') =>
    renderToStaticMarkup(
      <ReceiptLine receipt={receiptOf(CHANGE, 'done')!} undo={undo} press={press} onUndo={() => {}} motion={motion} holdsFocus={false} />,
    )

  it('says what was done, with Undo named by it at its end', () => {
    const html = draw('open')
    expect(html.replace(/<[^>]+>/g, '')).toBe(`${LINE}Undo`)
    expect(html).toContain(`aria-label="Undo: ${LINE}"`)
    expect(html).toContain('font-semibold">Reminder added')
    expect(html).toContain('line-clamp-2')
  })

  it('has no Undo when the change can not be taken back', () => {
    expect(draw(null)).not.toContain('<button')
  })

  it('undone, keeps its words, all quiet, and says Undone where Undo was', () => {
    for (const html of [draw('done'), draw('open', { undo: 'done', line: null })]) {
      expect(html.replace(/<[^>]+>/g, '')).toBe(`${LINE}Undone`)
      expect(html).not.toContain('<button')
      expect(html).not.toContain('font-semibold')
    }
    // As high in every state.
    const height = /min-h-\[[^\]]+\]/
    expect(draw('done').match(height)![0]).toBe(draw('open').match(height)![0])
  })

  it('says under it why it was not undone, and drops that once it was', () => {
    const line = 'It was changed since, so I left it as it is.'
    expect(draw(null, { undo: null, line })).toMatch(new RegExp(`role="status"[^>]*>${line}`))
    expect(draw(null, { undo: null, line })).not.toContain('<button')
    const failed = failedPress(new Error('gone'))
    expect(draw('open', failed)).toContain('<button')
    expect(draw('done', failed)).not.toContain('undo that just now')
  })

  it('moves only when it arrives live', () => {
    expect(draw('open')).not.toContain('starting:')
    expect(draw('open', undefined, 'arriving')).toMatch(/starting:opacity-0.*starting:\[clip-path/s)
  })
})

describe('a change among the parts of an answer', () => {
  const page = (node: ReactNode) =>
    renderToStaticMarkup(
      <QueryClientProvider client={new QueryClient()}>
        <ServicesContext value={{ api: createApi('') } as Services}>{node}</ServicesContext>
      </QueryClientProvider>,
    )
  const draw = (parts: Part[], arrivedFrom?: number) =>
    page(
      <Answer
        threadId="t" attachments={[]} parts={parts} jobs={[]} steps={[]} sources={[]} ending={null} finished
        arrivedFrom={arrivedFrom} undoing={{ pressOf: () => undefined, undo: () => {} }}
      />,
    )

  it('stands at its place, arriving only when it came live', () => {
    const parts = [text('First.'), made(CHANGE), text('Last.')]
    expect(draw(parts).replace(/<[^>]+>/g, '').replace(/\s+/g, ' ')).toMatch(/First\..*Reminder added.*Last\./)
    expect(draw(parts)).not.toContain('starting:')
    expect(draw(parts, 1)).toContain('starting:')
  })

  it('is drawn as its yes would leave it when it may not have happened, and not at all while it is made', () => {
    const uncertain = draw([made(CHANGE, null, 'uncertain')])
    expect(uncertain).toContain('This may not have happened')
    expect(uncertain).not.toContain('<button')
    expect(draw([made(CHANGE, null, 'doing')])).not.toContain('data-receipt')
  })

  it("is the line of a yes's receipt as well, with the same Undo", () => {
    expect(draw([asked(CHANGE, 'done', 'open')])).toContain(`aria-label="Undo: ${LINE}"`)
    expect(draw([asked(CHANGE, 'done')])).not.toContain('<button')
  })
})

describe('a change taken back', () => {
  const turn = (parts: Part[]) => ({ user: 'hi', parts }) as unknown as Turn
  const thread = () => ({ turns: [turn([made(CHANGE)]), turn([text('Hello.')])] }) as unknown as Thread

  function rig(answer: () => Promise<{ undo: 'done' | null; changed: never[]; line: string }>) {
    const queryClient = new QueryClient()
    const api = { base: '', undoChange: vi.fn(answer) } as unknown as Api
    const key = threadQuery(api, 't').queryKey
    queryClient.setQueryData(key, thread())
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries')
    const setUndo = vi.fn()
    const press = () => undoChange(queryClient, api, { setUndo } as unknown as LiveTurns, new Looks(), 't', 'r1')
    return { queryClient, api, key, invalidate, setUndo, press, read: () => queryClient.getQueryData<Thread>(key)! }
  }

  it('in words, changes the receipt of the earlier turn in the chat as read, and nothing it does not hold', () => {
    const { queryClient, api, read } = rig(async () => ({ undo: 'done', changed: [], line: '' }))
    const before = read()
    changeUndone(queryClient, api, 't', 'r9', 'done')
    changeUndone(queryClient, api, 'other', 'r1', 'done')
    expect(read()).toBe(before)
    changeUndone(queryClient, api, 't', 'r1', 'done')
    expect(read().turns[0].parts).toEqual([made(CHANGE, 'done')])
    expect(read().turns[1]).toBe(before.turns[1])
  })

  it('by a press, changes it in the read chat and the live turn, and reads the chat again', async () => {
    const { press, read, setUndo, invalidate, key } = rig(async () => ({ undo: 'done', changed: [], line: 'Removed again.' }))
    expect(await press()).toEqual({ undo: 'done', line: null })
    expect(read().turns[0].parts).toEqual([made(CHANGE, 'done')])
    expect(setUndo).toHaveBeenCalledWith('t', 'r1', 'done')
    expect(invalidate).toHaveBeenCalledWith({ queryKey: key })
  })

  it('refused, leaves the chat as it is and gives the line', async () => {
    const { press, read } = rig(async () => { throw new ApiError(409, '', 'busy') })
    const before = read()
    expect((await press()).undo).toBe('open')
    expect(read()).toBe(before)
  })

  it('asks the route of the change, and carries the word of a refusal', async () => {
    const fetch = vi.fn(async (_url: string, _init?: RequestInit) => Response.json({ error: 'away' }, { status: 409 }))
    vi.stubGlobal('fetch', fetch)
    await expect(createApi('http://splash').undoChange('t 1', 'r/1')).rejects.toMatchObject({ status: 409, error: 'away' })
    expect(fetch.mock.calls[0][0]).toBe('http://splash/v0/threads/t%201/changes/r%2F1/undo')
    expect(fetch.mock.calls[0][1]?.method).toBe('POST')
  })
})
