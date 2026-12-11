// `node mock/selfcheck.mjs`: starts the stand-in on a free port, calls each call of the
// page-backend contract (roadmap 09q, the shapes) and one scripted turn of each kind, and
// checks the answers' shapes: exact key sets, so a field too many fails as one too few.
// Exits 1 on the first mismatch.

import assert from 'node:assert/strict'
import { startMockServer } from './server.mjs'

const server = await startMockServer(0)
const base = `http://127.0.0.1:${server.address().port}`

async function call(method, path, body) {
  const response = await fetch(base + path, {
    method,
    headers: body === undefined ? {} : { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await response.text()
  return { status: response.status, body: text ? JSON.parse(text) : null }
}
const get = (path) => call('GET', path)
const post = (path, body) => call('POST', path, body)

/** A stream's events, read to its end. */
async function events(path, body) {
  const response = await fetch(base + path, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  })
  assert.equal(response.status, 200, `${path}: ${await response.clone().text()}`)
  return parse(await response.text())
}

function parse(text) {
  return text
    .split('\n\n')
    .filter((block) => block.includes('event: '))
    .map((block) => {
      const event = /^event: (.*)$/m.exec(block)[1]
      const data = JSON.parse(/^data: (.*)$/m.exec(block)[1])
      return { event, data }
    })
}

/** Checks `value` has exactly `keys`. */
function keys(value, expected, where) {
  assert.ok(value !== null && typeof value === 'object' && !Array.isArray(value), `${where}: not an object`)
  assert.deepEqual(Object.keys(value).sort(), [...expected].sort(), `${where}: keys`)
}

function ref(value, kind, where) {
  keys(value, ['kind', 'id'], `${where}.ref`)
  assert.equal(value.kind, kind, `${where}.ref.kind`)
  assert.equal(typeof value.id, 'string', `${where}.ref.id`)
}

const FIELDS = {
  mail: ['sender', 'subject', 'when', 'count', 'unread', 'starred'],
  reminders: ['text', 'when', 'done', 'overdue'],
  calendar: ['title', 'when', 'where'],
  clock: ['text', 'when'],
}
const KIND = { mail: 'mail', reminders: 'reminder', calendar: 'event', clock: 'reminder' }

function rows(list, app, where, from = 1) {
  assert.ok(Array.isArray(list), `${where}: rows`)
  list.forEach((row, index) => {
    keys(row, ['ref', 'pos', ...FIELDS[app]], `${where}[${index}]`)
    ref(row.ref, KIND[app], `${where}[${index}]`)
    assert.equal(row.pos, from + index, `${where}[${index}].pos`)
  })
}

function openItem(item, where) {
  keys(item, ['ref', 'subject', 'messages'], where)
  ref(item.ref, 'mail', where)
  for (const message of item.messages) keys(message, ['who', 'when', 'text', 'unread'], `${where}.messages`)
}

function show(data, app, where) {
  keys(data, ['id', 'app', 'what', 'rows', 'next', 'open'], where)
  assert.equal(data.app, app, `${where}.app`)
  assert.match(data.id, /^s_/, `${where}.id`)
  if (data.what !== null) keys(data.what, ['tab', 'q', 'label'], `${where}.what`)
  for (const [index, row] of data.rows.entries()) {
    keys(row, ['ref', 'pos', ...FIELDS[app]], `${where}.rows[${index}]`)
    ref(row.ref, KIND[app], `${where}.rows[${index}]`)
  }
}

const refused = async (promise, status, error, where) => {
  const { status: got, body } = await promise
  assert.equal(got, status, `${where}: status`)
  assert.deepEqual(body, { error }, `${where}: body`)
}

const DECISION = [
  'request_id', 'kind', 'title', 'action', 'rows', 'note', 'warning',
  'done', 'not_done', 'failed', 'replaces', 'refs',
]

let checks = 0
async function check(name, run) {
  await run()
  checks += 1
  console.log(`ok  ${name}`)
}

try {
  await check('GET /v0/apps is the shapes file\'s list', async () => {
    const { status, body } = await get('/v0/apps')
    assert.equal(status, 200)
    assert.deepEqual(body, {
      apps: [
        { app: 'mail', title: 'Mail', kind: 'mail', search: true, open: true, actions: [],
          tabs: [{ id: 'all', label: 'All' }, { id: 'unread', label: 'Unread' }, { id: 'starred', label: 'Starred' }] },
        { app: 'reminders', title: 'Reminders', kind: 'reminder', search: false, open: false,
          actions: ['done', 'undone'],
          tabs: [{ id: 'today', label: 'Today' }, { id: 'week', label: 'This week' },
            { id: 'later', label: 'Later' }, { id: 'done', label: 'Done' }] },
        { app: 'calendar', title: 'Calendar', kind: 'event', search: false, open: false, actions: [],
          tabs: [{ id: 'today', label: 'Today' }, { id: 'tomorrow', label: 'Tomorrow' }, { id: 'week', label: 'This week' }] },
        { app: 'clock', title: 'Clock', kind: 'reminder', search: false, open: false, actions: [], tabs: [] },
      ],
    })
  })

  await check('items of each app: rows, next, what', async () => {
    for (const [app, query, what] of [
      ['mail', '?tab=unread', 'unread emails'],
      ['mail', '', 'latest emails'],
      ['mail', '?q=hiking', 'emails matching "hiking"'],
      ['reminders', '?tab=today', 'today'],
      ['calendar', '?tab=tomorrow', 'tomorrow'],
      ['clock', '', 'still to come today'],
    ]) {
      const { status, body } = await get(`/v0/apps/${app}/items${query}`)
      assert.equal(status, 200, `${app}${query}`)
      keys(body, ['rows', 'next', 'what'], `${app}${query}`)
      assert.equal(body.what, what, `${app}${query}.what`)
      assert.ok(body.rows.length > 0, `${app}${query}: some rows`)
      rows(body.rows, app, `${app}${query}`)
    }
  })

  await check('a long list goes on by cursor to its end', async () => {
    let page = (await get('/v0/apps/mail/items?q=subscribed')).body
    assert.equal(page.rows.length, 25)
    assert.equal(typeof page.next, 'string')
    let seen = page.rows.length
    while (page.next) {
      const next = await get(`/v0/apps/mail/items?q=subscribed&cursor=${page.next}`)
      assert.equal(next.status, 200)
      rows(next.body.rows, 'mail', 'subscribed batch', seen + 1)
      seen += next.body.rows.length
      page = next.body
    }
    assert.equal(seen, 240)
    assert.equal(page.next, null)
  })

  await check('items refusals', async () => {
    await refused(get('/v0/apps/notes/items'), 404, 'not_found', 'no such app')
    await refused(get('/v0/apps/mail/items?tab=spam'), 422, 'tab', 'unknown tab')
    await refused(get('/v0/apps/clock/items?tab=today'), 422, 'tab', 'a tab for Clock')
    await refused(get('/v0/apps/reminders/items?q=bank'), 422, 'query', 'q with no search')
    await refused(get('/v0/apps/mail/items?q=%20%20'), 422, 'query', 'empty q')
    await refused(get('/v0/apps/mail/items?tab=all&q=x'), 422, 'query', 'tab and q')
    await refused(get('/v0/apps/mail/items?tab=unread&cursor=nonsense'), 422, 'cursor', 'made-up cursor')
    const { next } = (await get('/v0/apps/mail/items?q=subscribed')).body
    await refused(get(`/v0/apps/mail/items?tab=unread&cursor=${next}`), 422, 'cursor', 'cursor of another list')
    await refused(get('/v0/apps/mail/items?q=unreachable'), 502, 'unreachable', 'Gmail not reached')
  })

  await check('the open item; 404 where there is none', async () => {
    const [first] = (await get('/v0/apps/mail/items?tab=unread')).body.rows
    const { status, body } = await get(`/v0/apps/mail/items/${first.ref.id}`)
    assert.equal(status, 200)
    openItem(body, 'open email')
    assert.deepEqual(body.ref, first.ref)
    const [event] = (await get('/v0/apps/calendar/items?tab=today')).body.rows
    await refused(get(`/v0/apps/calendar/items/${event.ref.id}`), 404, 'not_found', 'an app with no open item')
    await refused(get('/v0/apps/mail/items/nope'), 404, 'not_found', 'no such email')
  })

  /** A new chat with one answered turn. */
  const chat = async (text = 'hello there') => {
    const { thread_id: id } = (await post('/v0/threads')).body
    if (text) await events(`/v0/threads/${id}/messages`, { text, client_id: `${id}-1` })
    return id
  }

  await check('the view is gone', async () => {
    const id = await chat()
    const { body } = await get(`/v0/threads/${id}`)
    assert.ok(!('view' in body), 'GET thread has no view')
    await refused(post(`/v0/threads/${id}/view`, { action: 'start' }), 404, 'not_found', 'POST …/view')
  })

  await check('a hand change: changed, the quiet line, the hand part', async () => {
    const id = await chat()
    const [row] = (await get('/v0/apps/reminders/items?tab=today')).body.rows
    const path = `/v0/apps/reminders/items/${row.ref.id}/act`
    const done = await post(path, { action: 'done', thread_id: id })
    assert.equal(done.status, 200)
    keys(done.body, ['changed', 'line'], 'act')
    assert.deepEqual(done.body, { changed: [row.ref], line: `You marked "${row.text}" done.` })
    const turn = (await get(`/v0/threads/${id}`)).body.turns.at(-1)
    assert.deepEqual(turn.parts.at(-1), { type: 'hand', line: done.body.line, refs: [row.ref] })
    const undone = await post(path, { action: 'undone' })
    assert.deepEqual(undone.body, { changed: [row.ref], line: null })
    const empty = (await post('/v0/threads')).body.thread_id
    assert.equal((await post(path, { action: 'undone', thread_id: empty })).body.line, null, 'a chat with no turn')
    const again = await post(path, { action: 'undone', thread_id: id })
    assert.equal(again.body.line, `You marked "${row.text}" not done.`, 'as it already is')
  })

  await check('act refusals', async () => {
    const [row] = (await get('/v0/apps/reminders/items?tab=today')).body.rows
    const path = `/v0/apps/reminders/items/${row.ref.id}/act`
    await refused(post('/v0/apps/reminders/items/9999/act', { action: 'done' }), 404, 'not_found', 'no such item')
    await refused(post('/v0/apps/notes/items/1/act', { action: 'done' }), 404, 'not_found', 'no such app')
    await refused(post(path, { action: 'archive' }), 422, 'action', 'unknown action')
    const [email] = (await get('/v0/apps/mail/items')).body.rows
    await refused(post(`/v0/apps/mail/items/${email.ref.id}/act`, { action: 'done' }), 422, 'action', 'Mail acts on nothing')
    await refused(post(path, { action: 'done', thread_id: 7 }), 422, 'thread_id', 'thread_id not a string')
    const { thread_id: id } = (await post('/v0/threads')).body
    const slow = await fetch(`${base}/v0/threads/${id}/messages`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ text: 'something slow', client_id: 'slow-1' }),
    })
    await refused(post(path, { action: 'done', thread_id: id }), 409, 'busy', 'a turn runs in that chat')
    await post(`/v0/threads/${id}/stop`)
    await slow.text()
  })

  await check('screen refusals start nothing', async () => {
    const { thread_id: id } = (await post('/v0/threads')).body
    const unread = (await get('/v0/apps/mail/items?tab=unread')).body.rows
    const mailRows = unread.slice(0, 2).map(({ ref: r, pos }) => ({ ref: r, pos }))
    const good = { app: 'mail', what: { tab: 'unread' }, rows: mailRows, open: null }
    const bad = [
      ['unknown app', { ...good, app: 'notes' }],
      ['21 rows', { ...good, rows: Array.from({ length: 21 }, (_, i) => ({ ref: mailRows[0].ref, pos: i + 1 })) }],
      ['a kind not on the allowlist', { ...good, rows: [{ ref: { kind: 'memory', id: '1' }, pos: 1 }] }],
      ['a kind of another app', { ...good, rows: [{ ref: { kind: 'reminder', id: '1' }, pos: 1 }] }],
      ['pos 0', { ...good, rows: [{ ref: mailRows[0].ref, pos: 0 }] }],
      ['pos twice', { ...good, rows: [mailRows[0], { ...mailRows[1], pos: 1 }] }],
      ['what with no key', { ...good, what: {} }],
      ['what with two keys', { ...good, what: { tab: 'unread', q: 'x' } }],
      ['an unknown tab', { ...good, what: { tab: 'spam' } }],
      ['tab null for an app with tabs', { ...good, what: { tab: null } }],
      ['q to an app with no search', { app: 'reminders', what: { q: 'bank' }, rows: [], open: null }],
      ['an unknown shown id', { ...good, what: { shown: 's_ffff' } }],
      ['open to an app with no open item', { app: 'reminders', what: { tab: 'today' }, rows: [], open: { kind: 'reminder', id: '1' } }],
      ['a field too many', { ...good, title: 'x' }],
    ]
    for (const [where, screen] of bad) {
      await refused(post(`/v0/threads/${id}/messages`, { text: 'hi', client_id: where, screen }), 422, 'screen', where)
    }
    assert.equal((await get(`/v0/threads/${id}`)).body.turns.length, 0, 'nothing started')
    const clock = { app: 'clock', what: { tab: null }, rows: [], open: null }
    const ok = await events(`/v0/threads/${id}/messages`, { text: 'hi', client_id: 'clock', screen: clock })
    assert.equal(ok.at(-1).event, 'done', 'Clock with tab null is taken')
  })

  await check('scripted lists: a show after the tool result, a shown part after', async () => {
    for (const [text, app, what] of [
      ['Show me my reminders', 'reminders', { tab: 'today', q: null, label: 'today' }],
      ['Show me my latest email', 'mail', { tab: 'all', q: null, label: 'latest emails' }],
      ["what's on this month", 'calendar', { tab: null, q: null, label: 'the next 30 days' }],
      ["what's on tomorrow", 'calendar', { tab: 'tomorrow', q: null, label: 'tomorrow' }],
      ['what time is it', 'clock', { tab: null, q: null, label: 'still to come today' }],
    ]) {
      const id = await chat(null)
      const sent = await events(`/v0/threads/${id}/messages`, { text, client_id: text })
      assert.ok(!sent.some((e) => e.event === 'view'), `${text}: no view event`)
      const at = sent.findIndex((e) => e.event === 'show')
      assert.ok(at >= 0, `${text}: a show`)
      if (app !== 'clock') assert.equal(sent[at - 1].event, 'tool_result', `${text}: after its tool result`)
      const { data } = sent[at]
      show(data, app, text)
      assert.deepEqual(data.what, what, `${text}: what`)
      assert.equal(data.open, null)
      assert.ok(data.rows.length > 0, `${text}: rows`)
      if (what.tab === null) assert.equal(data.next, null, `${text}: no cursor for a list that is no tab`)
      const parts = (await get(`/v0/threads/${id}`)).body.turns[0].parts
      const part = parts.find((p) => p.type === 'shown')
      keys(part, ['type', 'show', 'count'], `${text}: shown part`)
      assert.equal(part.count, data.rows.length)
      assert.deepEqual(part.show, data, `${text}: the part draws as the live show`)
    }
  })

  await check("a turn's steps: tool_call names the work, tool_result its line, the turn keeps them", async () => {
    const id = await chat(null)
    const sent = await events(`/v0/threads/${id}/messages`, { text: 'what are the tides today', client_id: 'tides' })
    for (const call of sent.filter((e) => e.event === 'tool_call')) keys(call.data, ['name', 'label'], 'tool_call')
    const ended = sent.filter((e) => e.event === 'tool_result').map((e) => e.data)
    for (const step of ended) keys(step, ['name', 'ok', 'line'], 'tool_result')
    assert.deepEqual(ended, [
      { name: 'web_search', ok: true, line: 'Searched the web: tide times' },
      { name: 'web_fetch', ok: false, line: 'tides.example.com: could not be read' },
    ])
    const [turn] = (await get(`/v0/threads/${id}`)).body.turns
    keys(turn, ['turn_id', 'user', 'user_attachments', 'parts', 'reply_attachments', 'jobs', 'steps', 'stopped', 'ending'], 'turn')
    assert.deepEqual(turn.steps, ended, 'read back as the stream gave them')
    const plain = await chat('hello there')
    assert.deepEqual((await get(`/v0/threads/${plain}`)).body.turns[0].steps, [], 'a turn with no step has none')
    // after a yes the change is its receipt's, never a step
    const asks = await chat(null)
    const asked = await events(`/v0/threads/${asks}/messages`, { text: 'pay the electricity bill?', client_id: 'e1' })
    const { request_id: requestId } = asked.find((e) => e.event === 'decision').data
    const yes = await events(`/v0/threads/${asks}/decisions/${requestId}`, { answer: 'yes' })
    assert.ok(yes.some((e) => e.event === 'tool_call') && !yes.some((e) => e.event === 'tool_result'), 'the change: a call, then its outcome')
    assert.deepEqual((await get(`/v0/threads/${asks}`)).body.turns[0].steps, [
      { name: 'find_emails', ok: true, line: 'Searched your email: electricity' },
    ])
  })

  await check('"open the second one": against the screen; with nothing open it asks', async () => {
    const id = await chat(null)
    const unread = (await get('/v0/apps/mail/items?tab=unread')).body.rows
    const screen = { app: 'mail', what: { tab: 'unread' }, rows: unread.slice(0, 3).map(({ ref: r, pos }) => ({ ref: r, pos })), open: null }
    const sent = await events(`/v0/threads/${id}/messages`, { text: 'open the second one', client_id: 'o1', screen })
    const { data } = sent.find((e) => e.event === 'show')
    show(data, 'mail', 'opened')
    assert.deepEqual(data.what, { tab: 'unread', q: null, label: 'unread emails' })
    openItem(data.open, 'opened.open')
    assert.deepEqual(data.open.ref, unread[1].ref, 'the email at position 2')
    const part = (await get(`/v0/threads/${id}`)).body.turns[0].parts.find((p) => p.type === 'shown')
    assert.deepEqual(part.show.open, unread[1].ref, 'a part holds the open ref only')

    // A screen naming that show by its id.
    const again = { app: 'mail', what: { shown: data.id }, rows: screen.rows, open: unread[1].ref }
    const third = await events(`/v0/threads/${id}/messages`, { text: 'open the third one', client_id: 'o2', screen: again })
    assert.deepEqual(third.find((e) => e.event === 'show').data.open.ref, unread[2].ref)

    const bare = await events(`/v0/threads/${id}/messages`, { text: 'open the second one', client_id: 'o3', screen: null })
    assert.ok(!bare.some((e) => e.event === 'show'), 'no show with nothing on screen')
    const said = bare.filter((e) => e.event === 'delta').map((e) => e.data.text).join('')
    assert.match(said, /^Which list do you mean: the unread emails from a moment ago/)
  })

  await check('no `screen` key: the chat\'s last list counts as the screen; with no list it asks', async () => {
    const id = await chat(null)
    const none = await events(`/v0/threads/${id}/messages`, { text: 'open the second one', client_id: 'k1' })
    assert.ok(!none.some((e) => e.event === 'show'), 'no list yet: no show')
    const asked = none.filter((e) => e.event === 'delta').map((e) => e.data.text).join('')
    assert.equal(asked, 'Which list do you mean? Open it and ask again.')
    const latest = await events(`/v0/threads/${id}/messages`, { text: 'Show me my latest email', client_id: 'k2' })
    const shown = latest.find((e) => e.event === 'show').data
    const opened = await events(`/v0/threads/${id}/messages`, { text: 'open the second one', client_id: 'k3' })
    const { data } = opened.find((e) => e.event === 'show')
    assert.deepEqual(data.open.ref, shown.rows[1].ref, 'position 2 of the list shown last')
    assert.deepEqual(data.what, shown.what)
  })

  await check('the `screen` tool: back, a tab named loosely, close; an app opened by its name', async () => {
    const id = await chat(null)
    const said = (sent) => sent.filter((e) => e.event === 'delta').map((e) => e.data.text).join('')
    const send = (text, screen, client) => events(`/v0/threads/${id}/messages`, { text, client_id: client, screen })
    const starred = (await get('/v0/apps/mail/items?tab=starred')).body.rows
    const open = { app: 'mail', what: { tab: 'starred' }, rows: [], open: starred[0].ref }

    const back = await send('go back', open, 'm1')
    const list = back.find((e) => e.event === 'show').data
    show(list, 'mail', 'back')
    assert.equal(list.open, null, 'back: nothing open')
    assert.deepEqual(list.what, { tab: 'starred', q: null, label: 'starred emails' })
    assert.equal(said(back), 'Back to the list.')

    const onList = { app: 'mail', what: { tab: 'starred' }, rows: [], open: null }
    const tab = await send('go to unread tabs', onList, 'm2')
    const unread = tab.find((e) => e.event === 'show').data
    show(unread, 'mail', 'tab')
    assert.equal(unread.what.tab, 'unread', '"unread tabs" names Unread')
    assert.equal(said(tab), 'Switched to Unread.')
    const spam = await send('go to spam', onList, 'm3')
    assert.ok(!spam.some((e) => e.event === 'show'), 'no such tab: no show')
    assert.equal(said(spam), 'Mail has no tab called "spam". Its tabs: All, Unread, Starred.')

    const close = await send('close it', onList, 'm4')
    assert.deepEqual(close.find((e) => e.event === 'show').data, { app: null, open: null })
    assert.equal(said(close), 'Closed Mail.')
    const parts = (await get(`/v0/threads/${id}`)).body.turns.at(-1).parts
    assert.ok(!parts.some((p) => p.type === 'shown'), 'a close is no part')

    for (const [text, app, tab] of [
      ['open the clock', 'clock', null],
      ['open mail', 'mail', 'all'],
      ['show me my reminders app', 'reminders', 'today'],
    ]) {
      const sent = await send(text, null, text)
      const at = sent.findIndex((e) => e.event === 'show')
      assert.equal(sent[at - 1].event, 'tool_result', `${text}: after its tool result`)
      show(sent[at].data, app, text)
      assert.equal(sent[at].data.what.tab, tab, `${text}: its first tab`)
      assert.equal(sent[at].data.open, null)
      assert.equal(said(sent), `Opened ${app.charAt(0).toUpperCase()}${app.slice(1)}.`)
    }
    const listed = await send('Show me my reminders', null, 'm5')
    assert.equal(listed.find((e) => e.event === 'tool_result').data.name, 'list_reminders', 'a list, not the app opened')
  })

  await check('a list that finds nothing is still shown, empty', async () => {
    const id = await chat(null)
    const text = 'open my calendar on the day after tomorrow'
    const sent = await events(`/v0/threads/${id}/messages`, { text, client_id: 'e1' })
    const { data } = sent.find((e) => e.event === 'show')
    show(data, 'calendar', 'empty day')
    assert.deepEqual(data.rows, [], 'empty day: no rows')
    assert.equal(data.what.tab, null, 'a day that is no tab')
    const part = (await get(`/v0/threads/${id}`)).body.turns[0].parts.find((p) => p.type === 'shown')
    assert.equal(part.count, 0, 'its part shows it empty')
  })

  await check('"Summarize the second one" stays a short answer', async () => {
    const id = await chat(null)
    const sent = await events(`/v0/threads/${id}/messages`, { text: 'Summarize the second one', client_id: 's1' })
    assert.ok(!sent.some((e) => e.event === 'show'), 'no show')
    const said = sent.filter((e) => e.event === 'delta').map((e) => e.data.text).join('')
    assert.match(said, /^Here is a short answer/)
  })

  await check('a ref no longer in the store is dropped, not refused', async () => {
    const id = await chat(null)
    const screen = { app: 'reminders', what: { tab: 'today' }, rows: [{ ref: { kind: 'reminder', id: 'gone' }, pos: 2 }], open: null }
    const sent = await events(`/v0/threads/${id}/messages`, { text: 'delete reminder 2', client_id: 'g1', screen })
    const said = sent.filter((e) => e.event === 'delta').map((e) => e.data.text).join('')
    assert.equal(said, 'There is no reminder 2 on the screen.')
  })

  await check('a question on a row: refs, waiting, 409 waiting, changed after a yes', async () => {
    const id = await chat('Show me my reminders')
    const today = (await get('/v0/apps/reminders/items?tab=today')).body.rows
    const screen = { app: 'reminders', what: { tab: 'today' }, rows: today.map(({ ref: r, pos }) => ({ ref: r, pos })), open: null }
    const asked = await events(`/v0/threads/${id}/messages`, { text: 'delete reminder 2', client_id: 'd1', screen })
    const { data: decision } = asked.find((e) => e.event === 'decision')
    keys(decision, DECISION, 'decision')
    assert.deepEqual(decision.refs, [today[1].ref])
    const { body: waiting } = await get('/v0/waiting')
    keys(waiting, ['waiting'], 'waiting')
    const mine = waiting.waiting.find((w) => w.thread_id === id)
    keys(mine, ['thread_id', 'request_id', 'title', 'thread_title', 'refs'], 'waiting row')
    assert.deepEqual(mine, {
      thread_id: id, request_id: decision.request_id, title: 'Delete this reminder?',
      thread_title: (await get(`/v0/threads/${id}`)).body.title, refs: [today[1].ref],
    })
    await refused(post(`/v0/apps/reminders/items/${today[1].ref.id}/act`, { action: 'done' }), 409, 'waiting', 'a question waits on it')
    const yes = await events(`/v0/threads/${id}/decisions/${decision.request_id}`, { answer: 'yes' })
    const order = yes.map((e) => e.event)
    assert.equal(order[order.indexOf('outcome') + 1], 'changed', 'changed right after the outcome')
    const changed = yes.find((e) => e.event === 'changed').data
    keys(changed, ['refs'], 'changed')
    assert.deepEqual(changed.refs, [today[1].ref])
    const after = (await get('/v0/apps/reminders/items?tab=today')).body.rows
    assert.ok(!after.some((r) => r.ref.id === today[1].ref.id), 'deleted')
    assert.ok(!(await get('/v0/waiting')).body.waiting.some((w) => w.thread_id === id), 'no longer waiting')
    const part = (await get(`/v0/threads/${id}`)).body.turns[0].parts.find((p) => p.type === 'shown')
    assert.equal(part.count, today.length, 'count keeps how many were shown')
    assert.equal(part.show.rows.length, today.length - 1, 'the deleted one is left out')

    const mark = async (n, row, answer) => {
      const marked = await events(`/v0/threads/${id}/messages`, {
        text: `mark reminder ${n} done`, client_id: `m${n}${answer}`,
        screen: { ...screen, rows: [{ ref: row.ref, pos: n }] },
      })
      const card = marked.find((e) => e.event === 'decision').data
      assert.deepEqual(card.refs, [row.ref])
      return events(`/v0/threads/${id}/decisions/${card.request_id}`, { answer })
    }
    const no = await mark(1, after[0], 'no')
    assert.ok(!no.some((e) => e.event === 'changed'), 'no change after a no')
    const marked = await mark(1, after[0], 'yes')
    assert.deepEqual(marked.find((e) => e.event === 'changed').data, { refs: [after[0].ref] }, 'changed after a yes')
    const done = (await get('/v0/apps/reminders/items?tab=done')).body.rows
    assert.ok(done.some((r) => r.ref.id === after[0].ref.id && r.done), 'marked done')

    const bare = await events(`/v0/threads/${id}/messages`, { text: 'delete reminder 2', client_id: 'd3', screen: null })
    assert.ok(!bare.some((e) => e.event === 'decision'), 'with nothing open it asks')

    const add = await events(`/v0/threads/${id}/messages`, { text: 'remind me', client_id: 'd4' })
    assert.deepEqual(add.find((e) => e.event === 'decision').data.refs, [], 'an add binds nothing')
  })

  await check('409 away while a video is made', async () => {
    const id = await chat(null)
    // Held at its second piece, so it stays away until cancelled.
    const asked = await events(`/v0/threads/${id}/messages`, { text: 'video of the sea 8 seconds hold', client_id: 'v1' })
    const { request_id: requestId, refs } = asked.find((e) => e.event === 'decision').data
    assert.deepEqual(refs, [])
    const yes = await events(`/v0/threads/${id}/decisions/${requestId}`, { answer: 'yes' })
    const job = yes.find((e) => e.event === 'job').data
    const deadline = Date.now() + 10_000
    while (!(await get('/v0/status')).body.away) {
      assert.ok(Date.now() < deadline, 'Splash went away')
      await new Promise((resolve) => setTimeout(resolve, 100))
    }
    const [row] = (await get('/v0/apps/reminders/items?tab=week')).body.rows
    await refused(post(`/v0/apps/reminders/items/${row.ref.id}/act`, { action: 'done' }), 409, 'away', 'Splash is away')
    await post(`/v0/jobs/${job.id}/cancel`)
  })

  await check('Mail with Gmail signed out: 409 not_connected', async () => {
    const [email] = (await get('/v0/apps/mail/items')).body.rows
    await post('/v0/connections/gmail/signout')
    await refused(get('/v0/apps/mail/items?tab=unread'), 409, 'not_connected', 'list')
    await refused(get(`/v0/apps/mail/items/${email.ref.id}`), 409, 'not_connected', 'open')
    assert.equal((await get('/v0/apps/reminders/items')).status, 200, 'other apps still read')
  })

  await check('POST /__reset: the stand-in as it starts', async () => {
    const id = await chat(null)
    const today = (await get('/v0/apps/reminders/items?tab=today')).body.rows
    await events(`/v0/threads/${id}/messages`, {
      text: 'delete reminder 1', client_id: 'r1',
      screen: { app: 'reminders', what: { tab: 'today' }, rows: [{ ref: today[0].ref, pos: 1 }], open: null },
    })
    assert.ok((await get('/v0/waiting')).body.waiting.some((w) => w.thread_id === id), 'a question waits')
    const reset = await fetch(`${base}/__reset`, { method: 'POST' })
    assert.equal(reset.status, 204)
    assert.deepEqual((await get('/v0/waiting')).body, { waiting: [] }, 'no question waits')
    assert.equal((await get(`/v0/threads/${id}`)).status, 404, 'the chats are the examples again')
    assert.equal((await get('/v0/apps/mail/items')).status, 200, 'Gmail is signed in again')
    const again = (await get('/v0/apps/reminders/items?tab=today')).body.rows
    assert.ok(again.some((r) => r.text === 'Call the dentist'), 'the reminders deleted before are back')
    assert.ok(!(await get('/v0/apps/reminders/items?tab=done')).body.rows.some((r) => r.text === 'Return the library book'))
  })

  console.log(`\nAll ${checks} checks passed.`)
  process.exit(0)
} catch (error) {
  console.error(`\nFAILED after ${checks} checks:`)
  console.error(error)
  process.exit(1)
}
