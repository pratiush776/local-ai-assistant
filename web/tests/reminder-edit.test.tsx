import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { RowWait } from '../src/components/AppShell'
import { ReminderEdit } from '../src/components/ReminderEdit'
import { ReminderRows } from '../src/components/RemindersApp'
import { RowConfirm } from '../src/components/RowControls'
import { APP_CLOSE_ID, REFUSED_LINE } from '../src/core/apps'
import {
  DELETE_REMINDER_QUESTION,
  focusAfterEdit,
  reminderDeleteId,
  reminderEditId,
  reminderFields,
  reminderTickId,
  refusedReminder,
} from '../src/core/reminders'
import type { ReminderRow } from '../src/core/types'

const noop = () => {}
const free: RowWait = () => null

const row = (id: string, pos: number, text: string, time: string | null = null, note: string | null = null): ReminderRow => ({
  ref: { kind: 'reminder', id },
  pos,
  text,
  when: time ? `Sunday, December 6 at ${time}` : 'Sunday, December 6',
  date: '2026-12-06',
  time,
  done: false,
  overdue: false,
  note,
})

const NOTE = 'Ask about moving the cleaning to the morning & bring the card'
const ROWS = [row('11', 1, 'Call the dentist', null, NOTE), row('12', 2, 'Submit the receipt', '17:00')]

const rows = (wait: RowWait = free) =>
  renderToStaticMarkup(
    <ReminderRows
      rows={ROWS}
      name="reminders today"
      tab="today"
      wait={wait}
      changing={[]}
      onTick={async () => true}
      onEdit={async () => ({ done: true })}
    />,
  )

const form = (of: ReminderRow) =>
  renderToStaticMarkup(<ReminderEdit row={of} onChange={async () => ({ done: true })} onCancel={noop} />)

describe('a reminder row edited by hand', () => {
  it('has a quiet Edit at its right, named for the reminder, after its tick', () => {
    const html = rows()
    for (const each of ROWS) {
      const edit = new RegExp(`<button type="button" id="${reminderEditId(each.pos)}" aria-label="Edit &quot;${each.text}&quot;"`)
      expect(html).toMatch(edit)
      expect(html.indexOf(`id="${reminderTickId(each.pos)}"`)).toBeLessThan(html.indexOf(`id="${reminderEditId(each.pos)}"`))
    }
  })

  it('shows its Edit under a fine pointer only on hover or focus where it has room; elsewhere always', () => {
    const [button] = /<button[^>]*id="reminder-edit-1"[^>]*>/.exec(rows()) ?? ['']
    expect(button).toContain('pointer-fine:@min-[32rem]:opacity-0')
    expect(button).toContain('pointer-fine:@min-[32rem]:group-hover/row:opacity-100')
    expect(button).toContain('pointer-fine:@min-[32rem]:group-focus-within/row:opacity-100')
    // never hidden from the keyboard
    expect(button).not.toMatch(/tabindex="-1"|hidden|inert/)
  })

  it('has no Edit on a row a waiting question is about; the others keep theirs', () => {
    const html = rows((ref) => (ref.id === '12' ? { onGoTo: noop } : null))
    expect(html).toContain(`id="${reminderEditId(1)}"`)
    expect(html).not.toContain(`id="${reminderEditId(2)}"`)
  })

  it('has a quiet Delete beside its Edit, named for the reminder, shown as its Edit is', () => {
    const html = rows()
    for (const each of ROWS) {
      expect(html).toMatch(new RegExp(`<button type="button" id="${reminderDeleteId(each.pos)}" aria-label="Delete &quot;${each.text}&quot;"`))
      expect(html.indexOf(`id="${reminderEditId(each.pos)}"`)).toBeLessThan(html.indexOf(`id="${reminderDeleteId(each.pos)}"`))
    }
    const [button] = /<button[^>]*id="reminder-delete-1"[^>]*>/.exec(html) ?? ['']
    expect(button).toContain('pointer-fine:@min-[32rem]:opacity-0')
    expect(button).toContain('pointer-fine:@min-[32rem]:group-hover/row:opacity-100')
    expect(button).toContain('pointer-fine:@min-[32rem]:group-focus-within/row:opacity-100')
    expect(button).not.toMatch(/tabindex="-1"|hidden|inert/)
  })

  it('has no Delete on a row a waiting question is about; the others keep theirs', () => {
    const html = rows((ref) => (ref.id === '12' ? { onGoTo: noop } : null))
    expect(html).toContain(`id="${reminderDeleteId(1)}"`)
    expect(html).not.toContain(`id="${reminderDeleteId(2)}"`)
  })

  it('asks quietly before a delete: "Delete?" (named by the whole question), then Delete and Keep it, and nothing else', () => {
    const html = renderToStaticMarkup(
      <RowConfirm question={DELETE_REMINDER_QUESTION} id="q" onDelete={async () => ({ done: true })} onKeep={noop} />,
    )
    expect(html).toMatch(
      /<div role="group" aria-labelledby="q"[^>]*>.*<p id="q"[^>]*><span aria-hidden="true">Delete\?<\/span><span class="sr-only">Delete this reminder\?<\/span><\/p>/,
    )
    const buttons = [...html.matchAll(/<button([^>]*)>([\s\S]*?)<\/button>/g)]
    expect(buttons.map((m) => m[2])).toEqual(['Delete', 'Keep it'])
    // small text buttons, not pills, each with a 2.75rem target
    for (const [, attrs] of buttons) {
      expect(attrs).toContain('min-h-11')
      expect(attrs).toContain('min-w-11')
      expect(attrs).not.toMatch(/rounded-full|bg-ink|bg-tint/)
    }
    expect(html).toContain('role="status"')
  })

  it('opens a form of its text, a native date and a native time, labelled, from the reminder as stored', () => {
    const html = form(ROWS[1])
    expect(html).toMatch(/<form aria-label="Edit &quot;Submit the receipt&quot;" noValidate=""/)
    expect(html).toMatch(/<label for="reminder-text"[^>]*>Reminder<\/label><input[^>]*id="reminder-text" type="text"[^>]*value="Submit the receipt"/)
    expect(html).toMatch(/<label for="reminder-date"[^>]*>Date<\/label><input[^>]*id="reminder-date" type="date"[^>]*value="2026-12-06"/)
    expect(html).toMatch(/<label for="reminder-time"[^>]*>Time<\/label><input[^>]*id="reminder-time" type="time"[^>]*value="17:00"/)
    expect(form(ROWS[0])).toMatch(/id="reminder-time" type="time"[^>]*value=""/)
  })

  it('shows a note quietly under the text, wrapping, cut at two lines; a row with none shows none', () => {
    const html = rows()
    const [note] = /<span class="[^"]*">Ask about moving[^<]*<\/span>/.exec(html) ?? ['']
    expect(note).toContain('Ask about moving the cleaning to the morning &amp; bring the card')
    for (const look of ['text-meta', 'text-ink-muted', 'line-clamp-2', 'basis-full', 'break-words']) {
      expect(note).toContain(look)
    }
    expect(html.indexOf('Call the dentist')).toBeLessThan(html.indexOf('Ask about moving'))
    expect(html.match(/line-clamp-2/g)).toHaveLength(1)
  })

  it('has a Notes box between the text and the date, from the note as stored', () => {
    const html = form(ROWS[0])
    expect(html).toMatch(/<label for="reminder-note"[^>]*>Notes<\/label><textarea[^>]*id="reminder-note"/)
    expect(html).toContain(`${NOTE.replace('&', '&amp;')}</textarea>`)
    const at = (id: string) => html.indexOf(`id="${id}"`)
    expect(at('reminder-text')).toBeLessThan(at('reminder-note'))
    expect(at('reminder-note')).toBeLessThan(at('reminder-date'))
    expect(form(ROWS[1])).toMatch(/<textarea[^>]*id="reminder-note"[^>]*><\/textarea>/)
  })

  it('has Save, Cancel and Delete, and nothing else to press', () => {
    const buttons = [...form(ROWS[0]).matchAll(/<button[^>]*>([\s\S]*?)<\/button>/g)].map((m) => m[1].replace(/<[^>]+>/g, ''))
    expect(buttons).toEqual(['Save', 'Cancel', 'Delete'])
    expect(form(ROWS[0])).toMatch(/<button type="submit"[^>]*>Save<\/button>/)
  })

  it('holds the stored fields, a time of none as an empty one', () => {
    expect(reminderFields(ROWS[0])).toEqual({ text: 'Call the dentist', note: NOTE, date: '2026-12-06', time: '' })
    expect(reminderFields(ROWS[1])).toEqual({ text: 'Submit the receipt', note: '', date: '2026-12-06', time: '17:00' })
  })

  it('asks before a delete in its own words', () => {
    expect(DELETE_REMINDER_QUESTION).toBe('Delete this reminder?')
  })
})

describe('a refused change of a reminder', () => {
  it('says why under the form, with the field it is about', () => {
    expect(refusedReminder('edit', 'text')).toEqual({ done: false, line: 'A reminder needs some text.', close: false, field: 'text' })
    expect(refusedReminder('edit', 'date')).toEqual({ done: false, line: "That isn't a date.", close: false, field: 'date' })
    expect(refusedReminder('edit', 'time')).toEqual({ done: false, line: "That isn't a time.", close: false, field: 'time' })
  })

  it('closes the form saying nothing when nothing changed; changed meanwhile or gone, it closes saying so', () => {
    expect(refusedReminder('edit', 'unchanged')).toEqual({ done: false, line: null, close: true })
    expect(refusedReminder('edit', 'changed')).toEqual({
      done: false,
      line: 'This reminder just changed. Look at it again.',
      close: true,
    })
    expect(refusedReminder('delete', 'not_found')).toEqual({ done: false, line: 'This reminder is no longer there.', close: true })
  })

  it('says the three refusals of any hand change as the island does, and anything else plainly', () => {
    for (const word of ['waiting', 'busy', 'away'] as const) {
      expect(refusedReminder('edit', word)).toEqual({ done: false, line: REFUSED_LINE[word], close: false, field: undefined })
    }
    expect(refusedReminder('edit', null)).toMatchObject({ line: "Couldn't save that just now.", close: false })
    expect(refusedReminder('delete', 'fields')).toMatchObject({ line: "Couldn't delete that just now.", close: false })
  })
})

describe('the focus after a change of a reminder', () => {
  const after = (texts: string[]) => texts.map((text, index) => row(text, index + 1, text))
  const changed = row('b', 2, 'b')

  it('follows the row to its new place', () => {
    expect(focusAfterEdit(after(['a', 'c', 'b']), changed)).toBe(reminderEditId(3))
  })

  it('goes to the row that took its place when it left the tab, else the last row, else the close button', () => {
    expect(focusAfterEdit(after(['a', 'c']), changed)).toBe(reminderTickId(2))
    expect(focusAfterEdit(after(['a']), changed)).toBe(reminderTickId(1))
    expect(focusAfterEdit([], changed)).toBe(APP_CLOSE_ID)
  })
})
