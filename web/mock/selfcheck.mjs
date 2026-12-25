// `node mock/selfcheck.mjs`: starts the stand-in on a free port, calls each call of the
// page-backend contract (roadmap 09q, the shapes; web/API.md for Knowledge) and one scripted turn of each kind, and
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

/** A file added to Knowledge: `name` holding `bytes`, with the chat `threadId` when given. */
async function addFile(name, bytes, threadId) {
  const form = new FormData()
  form.append('file', new Blob([bytes]), name)
  if (threadId !== undefined) form.append('thread_id', threadId)
  const response = await fetch(`${base}/v0/apps/knowledge/files`, { method: 'POST', body: form })
  const text = await response.text()
  return { status: response.status, body: text ? JSON.parse(text) : null }
}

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
  mail: ['sender', 'subject', 'when', 'count', 'unread', 'starred', 'draft'],
  reminders: ['text', 'when', 'date', 'time', 'done', 'overdue', 'note'],
  calendar: ['title', 'when', 'date', 'start', 'end', 'where', 'invited_by'],
  clock: ['text', 'when'],
  knowledge: ['kind', 'title', 'line', 'date', 'progress'],
}
const KIND = { mail: 'mail', reminders: 'reminder', calendar: 'event', clock: 'reminder' }
/** The app whose rows `row` of `app` is shaped as: Calendar's reminders have the fields they have on Reminders. */
const shapeOf = (app, row) => (app === 'calendar' && row.ref.kind === 'reminder' ? 'reminders' : app)
const KNOWLEDGE_KINDS = ['memory', 'person', 'file', 'space']

function rows(list, app, where, from = 1) {
  assert.ok(Array.isArray(list), `${where}: rows`)
  list.forEach((row, index) => {
    // A space's row says whether it is archived too.
    const more = app === 'knowledge' && row.kind === 'space' ? ['archived'] : []
    keys(row, ['ref', 'pos', ...FIELDS[shapeOf(app, row)], ...more], `${where}[${index}]`)
    if (more.length > 0) assert.equal(typeof row.archived, 'boolean', `${where}[${index}].archived`)
    if (app === 'knowledge') {
      // One shape whatever the kind: the row's kind is its ref's.
      assert.ok(KNOWLEDGE_KINDS.includes(row.kind), `${where}[${index}].kind`)
      ref(row.ref, row.kind, `${where}[${index}]`)
      assert.ok(row.date === null || !Number.isNaN(Date.parse(row.date)), `${where}[${index}].date`)
      if (row.progress !== null) keys(row.progress, ['done', 'of'], `${where}[${index}].progress`)
    } else {
      ref(row.ref, KIND[shapeOf(app, row)], `${where}[${index}]`)
    }
    assert.equal(row.pos, from + index, `${where}[${index}].pos`)
  })
}

/** The rows of Mail's Drafts tab (web/API.md): whom each is to, its subject, its first words, when it was changed. */
function draftRows(list, where) {
  list.forEach((row, index) => {
    keys(row, ['ref', 'pos', 'to', 'subject', 'preview', 'when'], `${where}[${index}]`)
    ref(row.ref, 'draft', `${where}[${index}]`)
    assert.equal(row.pos, index + 1, `${where}[${index}].pos`)
  })
}

/** The keys of each block of a Knowledge item opened (web/API.md). */
const BLOCK_KEYS = {
  text: ['type', 'text'],
  lines: ['type', 'rows'],
  links: ['type', 'items'],
  chat: ['type', 'thread_id', 'title', 'date', 'exists'],
}

/** A Knowledge item opened: one shape whatever its kind; its blocks of the four types. */
function knowledgeItem(item, kind, where) {
  keys(item, ['ref', 'kind', 'title', 'subtitle', 'sections', 'actions'], where)
  ref(item.ref, kind, where)
  assert.equal(item.kind, kind, `${where}.kind`)
  for (const [index, section] of item.sections.entries()) {
    keys(section, ['heading', 'count', 'blocks'], `${where}.sections[${index}]`)
    const always = ['Spaces', 'In this space'].includes(section.heading)
    assert.ok(always || section.blocks.length > 0, `${where}.sections[${index}]: a section with nothing in it is left out`)
    if (section.count !== null) {
      const shown = section.blocks.reduce(
        (n, block) => n + (block.type === 'links' ? block.items.length : block.type === 'lines' ? block.rows.length : 1),
        0,
      )
      assert.equal(section.count, shown, `${where}.${section.heading}.count: the rows it shows`)
    }
    for (const block of section.blocks) {
      keys(block, BLOCK_KEYS[block.type], `${where}.${section.heading}.${block.type}`)
      if (block.type === 'lines') {
        for (const row of block.rows) keys(row, ['label', 'value', 'state'], `${where}.lines`)
      }
      if (block.type === 'links') {
        for (const link of block.items) {
          keys(link, ['ref', 'title', 'line'], `${where}.links`)
          assert.ok(KNOWLEDGE_KINDS.includes(link.ref.kind), `${where}.links.ref.kind`)
        }
      }
    }
  }
}

/** The section of `item` headed `heading`. */
const sectionOf = (item, heading) => item.sections.find((section) => section.heading === heading)

function openItem(item, where) {
  keys(item, ['ref', 'subject', 'messages', 'drafts'], where)
  ref(item.ref, 'mail', where)
  for (const message of item.messages) keys(message, ['who', 'when', 'text', 'unread'], `${where}.messages`)
  for (const draft of item.drafts) openDraft(draft, `${where}.drafts`)
}

/** A draft opened (web/API.md), alone or in the conversation it answers. */
function openDraft(draft, where) {
  keys(draft, ['ref', 'to', 'subject', 'body', 'when', 'confirms', 'reply'], where)
  assert.equal(typeof draft.confirms, 'boolean', `${where}.confirms`)
  ref(draft.ref, 'draft', where)
  if (draft.reply !== null) {
    keys(draft.reply, ['ref', 'subject'], `${where}.reply`)
    ref(draft.reply.ref, 'mail', `${where}.reply`)
  }
}

function show(data, app, where) {
  keys(data, ['id', 'app', 'what', 'rows', 'next', 'open'], where)
  assert.equal(data.app, app, `${where}.app`)
  assert.match(data.id, /^s_/, `${where}.id`)
  if (data.what !== null) keys(data.what, ['tab', 'q', 'label'], `${where}.what`)
  for (const [index, row] of data.rows.entries()) {
    keys(row, ['ref', 'pos', ...FIELDS[shapeOf(app, row)]], `${where}.rows[${index}]`)
    ref(row.ref, KIND[shapeOf(app, row)], `${where}.rows[${index}]`)
  }
}

const refused = async (promise, status, error, where) => {
  const { status: got, body } = await promise
  assert.equal(got, status, `${where}: status`)
  assert.deepEqual(body, { error }, `${where}: body`)
}

const DECISION = [
  'request_id', 'kind', 'title', 'action', 'rows', 'note', 'warning', 'needs_press',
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
        { app: 'mail', title: 'Mail', kind: 'mail', kinds: ['mail', 'draft'], search: true, open: true,
          actions: ['edit', 'delete', 'send', 'send_answer'],
          tabs: [{ id: 'all', label: 'All' }, { id: 'unread', label: 'Unread' }, { id: 'starred', label: 'Starred' },
            { id: 'drafts', label: 'Drafts' }] },
        { app: 'reminders', title: 'Reminders', kind: 'reminder', kinds: ['reminder'], search: false, open: false,
          actions: ['done', 'undone', 'edit', 'delete'],
          tabs: [{ id: 'today', label: 'Today' }, { id: 'week', label: 'This week' },
            { id: 'later', label: 'Later' }, { id: 'done', label: 'Done' }] },
        { app: 'calendar', title: 'Calendar', kind: 'event', kinds: ['event', 'reminder'], search: false, open: false,
          actions: ['done', 'undone', 'edit', 'delete'],
          tabs: [{ id: 'today', label: 'Today' }, { id: 'tomorrow', label: 'Tomorrow' }, { id: 'week', label: 'This week' },
            { id: 'later', label: 'Later' }] },
        { app: 'clock', title: 'Clock', kind: 'reminder', kinds: ['reminder'], search: false, open: false, actions: [],
          tabs: [] },
        { app: 'knowledge', title: 'Knowledge', kind: 'memory', kinds: ['memory', 'person', 'file', 'space'], search: true,
          open: true, actions: ['correct', 'erase', 'edit', 'archive', 'restore', 'delete', 'file', 'unfile', 'add', 'spaces'],
          tabs: [{ id: 'all', label: 'All' }, { id: 'spaces', label: 'Spaces' }, { id: 'memories', label: 'Memories' },
            { id: 'people', label: 'People' }, { id: 'files', label: 'Files' }] },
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
      ['knowledge', '', 'all'],
      ['knowledge', '?tab=all', 'all'],
      ['knowledge', '?tab=memories', 'memories'],
      ['knowledge', '?tab=people', 'people'],
      ['knowledge', '?tab=files', 'files'],
      ['knowledge', '?tab=spaces', 'spaces'],
      ['knowledge', '?tab=spaces&q=knee', 'spaces matching "knee"'],
      ['knowledge', '?q=Mark', 'items matching "Mark"'],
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
    await refused(post('/v0/apps/reminders/items/reminder-9999/act', { action: 'done' }), 404, 'not_found', 'no such item')
    await refused(post('/v0/apps/notes/items/1/act', { action: 'done' }), 404, 'not_found', 'no such app')
    await refused(post(path, { action: 'archive' }), 422, 'action', 'unknown action')
    const [email] = (await get('/v0/apps/mail/items')).body.rows
    await refused(post(`/v0/apps/mail/items/${email.ref.id}/act`, { action: 'done' }), 422, 'action', "an action not Mail's")
    await refused(post(`/v0/apps/mail/items/${email.ref.id}/act`, { action: 'delete' }), 422, 'action', 'an email takes none')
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
      ['a kind not on the allowlist', { ...good, rows: [{ ref: { kind: 'note', id: '1' }, pos: 1 }] }],
      ['a kind of another app', { ...good, rows: [{ ref: { kind: 'reminder', id: 'reminder-1' }, pos: 1 }] }],
      ['pos 0', { ...good, rows: [{ ref: mailRows[0].ref, pos: 0 }] }],
      ['pos twice', { ...good, rows: [mailRows[0], { ...mailRows[1], pos: 1 }] }],
      ['what with no key', { ...good, what: {} }],
      ['what with two keys', { ...good, what: { tab: 'unread', q: 'x' } }],
      ['an unknown tab', { ...good, what: { tab: 'spam' } }],
      ['tab null for an app with tabs', { ...good, what: { tab: null } }],
      ['q to an app with no search', { app: 'reminders', what: { q: 'bank' }, rows: [], open: null }],
      ['an unknown shown id', { ...good, what: { shown: 's_ffff' } }],
      ['open to an app with no open item', { app: 'reminders', what: { tab: 'today' }, rows: [], open: { kind: 'reminder', id: 'reminder-1' } }],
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
    keys(turn, ['turn_id', 'user', 'voice_input', 'user_attachments', 'parts', 'reply_attachments', 'jobs', 'steps', 'sources', 'noted', 'stopped', 'ending'], 'turn')
    assert.deepEqual(turn.steps, ended, 'read back as the stream gave them')
    assert.deepEqual(turn.sources, [], 'a turn whose stream sent no sources has none')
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
    assert.equal((await post(`/v0/threads/${asks}/changes/${requestId}/undo`)).body.undo, 'done', 'taken back')
  })

  await check("an answer's sources: one `sources` event before `done` with all it read, the cited first, kept on the turn, each ref an item that opens", async () => {
    const id = await chat(null)
    const sent = await events(`/v0/threads/${id}/messages`, { text: "what's the plan for the hike and the garden", client_id: 'hike' })
    const kinds = sent.map((e) => e.event)
    assert.equal(kinds.filter((kind) => kind === 'sources').length, 1, 'one sources event')
    assert.equal(kinds.at(-2), 'sources', 'right before done')
    const { sources } = sent.find((e) => e.event === 'sources').data
    keys(sent.find((e) => e.event === 'sources').data, ['sources'], 'sources')
    for (const source of sources) keys(source, ['n', 'kind', 'name', 'detail', 'text', 'ref', 'url', 'cited'], 'source')
    assert.deepEqual(
      sources.map((s) => [s.n, s.kind, s.cited]),
      [
        [7, 'mail', true],
        [12, 'file', true],
        [13, 'web', false],
      ],
    )
    const said = sent.filter((e) => e.event === 'delta').map((e) => e.data.text).join('')
    assert.ok(said.includes('[S7]') && said.includes('[S12]'), 'the text marks both')
    const [turn] = (await get(`/v0/threads/${id}`)).body.turns
    assert.deepEqual(turn.sources, sources, 'read back as the stream gave them')
    const [mail, file] = sources
    assert.equal((await get(`/v0/apps/mail/items/${mail.ref.id}`)).status, 200, "the email's ref opens")
    assert.equal((await get(`/v0/apps/knowledge/items/${file.ref.id}`)).status, 200, "the file's ref opens")

    // an answer that cites none of what it read still sends all of it, none cited
    const ferry = await chat(null)
    const read = await events(`/v0/threads/${ferry}/messages`, { text: 'when is the first ferry to the island?', client_id: 'ferry' })
    assert.equal(read.map((e) => e.event).at(-2), 'sources', 'right before done')
    const uncited = read.find((e) => e.event === 'sources').data.sources
    assert.deepEqual(
      uncited.map((s) => [s.n, s.kind, s.cited]),
      [
        [1, 'web', false],
        [2, 'web', false],
      ],
    )
    assert.ok(!read.some((e) => e.event === 'delta' && e.data.text.includes('[S')), 'the text marks none')
    assert.deepEqual((await get(`/v0/threads/${ferry}`)).body.turns[0].sources, uncited, 'read back as the stream gave them')
  })

  await check('a step named while its request is written, then its call; a show, then the words after it', async () => {
    const said = (sent) => sent.filter((e) => e.event === 'delta').map((e) => e.data.text).join('')
    const kinds = (sent) => sent.map((e) => e.event)
    const send = async (text) => events(`/v0/threads/${await chat(null)}/messages`, { text, client_id: 'named' })

    const tides = await send('When are the tides?')
    assert.deepEqual(kinds(tides).slice(1, 7), ['naming', 'tool_call', 'tool_result', 'naming', 'tool_call', 'tool_result'])
    for (const { data } of tides.filter((e) => e.event === 'naming')) keys(data, ['label'], 'naming')

    const shown = await send('Show me my latest email')
    assert.deepEqual(kinds(shown).slice(-4), ['tool_result', 'show', 'delta', 'done'])
    const chain = await send('my inbox, then the clock')
    assert.equal(kinds(chain).filter((kind) => kind === 'show').length, 2)
    assert.equal(said(chain), 'Opened Clock.')
  })

  await check("a spoken answer: a piece per message's words, the first marked with its id", async () => {
    const id = await chat(null)
    const sent = await events(`/v0/threads/${id}/messages`, { text: 'Show me my latest email', client_id: 's1', speak: true })
    const response = await fetch(`${base}/v0/threads/${id}/speech?client_id=s1`)
    assert.equal(response.status, 200)
    const spoken = parse(await response.text())
    assert.deepEqual(spoken.map((e) => e.event), ['audio', 'end'])
    const [audio] = spoken
    keys(audio.data, ['seq', 'sample_rate', 'pcm', 'text', 'audio_ms', 'synth_ms', 'since_start_ms', 'event_id'], 'audio')
    // ids count from 1 in the stream: the words' is their place plus one
    assert.equal(audio.data.event_id, sent.findIndex((e) => e.event === 'delta') + 1)
    assert.equal((await fetch(`${base}/v0/threads/${id}/speech?client_id=s1`)).status, 409, 'one reader')
    assert.equal((await fetch(`${base}/v0/threads/${id}/speech/played?client_id=s1`, { method: 'POST' })).status, 204)
    const typed = await chat('hello there')
    assert.equal((await fetch(`${base}/v0/threads/${typed}/speech?client_id=c1`)).status, 404, 'a typed message is not spoken')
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

  /** The Reminders tab on the screen, as a message carries it. */
  const onScreen = async (tab = 'today') => {
    const { rows } = (await get(`/v0/apps/reminders/items?tab=${tab}`)).body
    return { rows, screen: { app: 'reminders', what: { tab }, rows: rows.map(({ ref: r, pos }) => ({ ref: r, pos })), open: null } }
  }
  const kinds = (sent) => sent.map((e) => e.event).filter((event) => event !== 'delta')
  const dataOf = (sent, event) => sent.find((e) => e.event === event)?.data
  const lastPart = async (id, turn = -1) =>
    (await get(`/v0/threads/${id}`)).body.turns.at(turn).parts.find((p) => p.type === 'change' || p.type === 'decision')

  await check('with an email in view, a question on a row: refs, waiting, 409 waiting, changed after a yes', async () => {
    const id = await chat('show me my latest email')
    const { rows: today, screen } = await onScreen()
    const asked = await events(`/v0/threads/${id}/messages`, { text: 'delete reminder 2', client_id: 'd1', screen })
    const decision = dataOf(asked, 'decision')
    keys(decision, DECISION, 'decision')
    assert.deepEqual(decision.refs, [today[1].ref])
    assert.equal(decision.note, null, 'a delete can be taken back')
    assert.ok(decision.warning && decision.needs_press, 'warned: only a press says yes')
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
    assert.deepEqual(kinds(yes), ['tool_call', 'outcome', 'changed', 'done'], 'changed right after the outcome')
    assert.deepEqual(dataOf(yes, 'outcome'), { request_id: decision.request_id, outcome: 'done', undo: 'open' })
    assert.deepEqual(dataOf(yes, 'changed'), { refs: [today[1].ref] })
    assert.ok(!(await onScreen()).rows.some((r) => r.ref.id === today[1].ref.id), 'deleted')
    assert.ok(!(await get('/v0/waiting')).body.waiting.some((w) => w.thread_id === id), 'no longer waiting')
    assert.equal((await lastPart(id)).undo, 'open', 'its receipt offers Undo')

    const add = await events(`/v0/threads/${id}/messages`, { text: 'remind me', client_id: 'd4' })
    assert.deepEqual(dataOf(add, 'decision').refs, [], 'an add binds nothing')
    const no = await events(`/v0/threads/${id}/decisions/${dataOf(add, 'decision').request_id}`, { answer: 'no' })
    assert.ok(!kinds(no).includes('changed'), 'no change after a no')
    assert.equal((await lastPart(id)).undo, null)
  })

  await check('a reminder changed at once, and put back by the button and in words', async () => {
    const id = await chat(null)
    const say = (text, client_id, screen = null) => events(`/v0/threads/${id}/messages`, { text, client_id, screen })
    const undo = (requestId) => post(`/v0/threads/${id}/changes/${requestId}/undo`)
    const add = await say('remind me', 'u1')
    assert.deepEqual(kinds(add), ['turn', 'tool_call', 'change', 'changed', 'done'])
    const { change, outcome, undo: offered } = dataOf(add, 'change')
    keys(change, DECISION, 'change')
    assert.deepEqual([outcome, offered], ['done', 'open'])
    const { refs } = dataOf(add, 'changed')
    const listed = async (tab = 'week') => (await onScreen(tab)).rows.some((r) => r.ref.id === refs[0].id)
    assert.ok(await listed(), 'added')
    assert.deepEqual(await lastPart(id), { type: 'change', change, outcome: 'done', undo: 'open' })
    const undone = { undo: 'done', changed: refs, line: 'Removed again: Submit the receipt, Thursday, December 10 at 4:00 PM.' }
    assert.deepEqual((await undo(change.request_id)).body, undone)
    assert.deepEqual((await undo(change.request_id)).body, undone, 'a second press answers as the first')
    assert.ok(!(await listed()), 'removed again')
    assert.equal((await lastPart(id)).undo, 'done')
    await refused(undo('call_0'), 404, 'not_found', 'no such change')

    const { rows: before, screen } = await onScreen()
    const marked = await say('mark reminder 2 done', 'u2', screen)
    const mark = dataOf(marked, 'change').change
    assert.deepEqual([mark.action, mark.done], ['Mark done', 'Marked done'])
    const instead = await say('No, I meant reminder 1.', 'u3', (await onScreen()).screen)
    assert.deepEqual(kinds(instead), ['turn', 'tool_call', 'undone', 'changed', 'change', 'changed', 'done'])
    assert.deepEqual(dataOf(instead, 'undone'), { request_id: mark.request_id, undo: 'done' })
    assert.deepEqual((await onScreen()).rows.map((r) => r.text), before.slice(1).map((r) => r.text))
    const words = await say('Undo that', 'u4')
    assert.deepEqual(kinds(words), ['turn', 'undone', 'changed', 'done'])
    assert.match(dataOf(words, 'delta').text, /^Back as it was: /)
    assert.deepEqual((await onScreen()).rows, before)

    const gone = dataOf(await say('delete reminder 1', 'u5', screen), 'change').change
    assert.deepEqual((await onScreen()).rows.length, before.length - 1)
    await undo(gone.request_id)
    assert.deepEqual((await onScreen()).rows, before, 'back in its place')

    const ticked = dataOf(await say('mark reminder 1 done', 'u6', screen), 'change').change
    await post(`/v0/apps/reminders/items/${before[0].ref.id}/act`, { action: 'undone' })
    assert.equal((await lastPart(id)).undo, null, 'changed by hand since')
    const { body: since } = await undo(ticked.request_id)
    assert.equal(since.undo, null)
    assert.match(since.line, /was changed since, so I left it as it is\.$/)

    const bare = await say('delete reminder 2', 'u7')
    assert.ok(!kinds(bare).includes('change'), 'with nothing open it asks which list')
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
    await refused(post('/v0/apps/knowledge/items/memory-2/act', { action: 'erase' }), 409, 'away', 'a memory, away')
    await refused(addFile('notes.md', 'words'), 409, 'away', 'a file, away')
    await refused(post('/v0/apps/knowledge/spaces', { name: 'Away' }), 409, 'away', 'a space made, away')
    await refused(post('/v0/apps/knowledge/items/space-1/act', { action: 'archive' }), 409, 'away', 'a space, away')
    await post(`/v0/jobs/${job.id}/cancel`)
  })

  await check('asked with no words of the model, Splash says it wrote a prompt before the card', async () => {
    const cases = [
      ['paint a fox', 'I wrote a prompt for your picture. Have a look before I draw it.'],
      ['video of the sea', 'I wrote a prompt for your video. Have a look before I make it.'],
    ]
    for (const [text, sentence] of cases) {
      const id = await chat(null)
      const asked = await events(`/v0/threads/${id}/messages`, { text, client_id: 'w1' })
      const said = asked.filter((e) => e.event === 'delta').map((e) => e.data.text).join('')
      assert.equal(said, sentence, text)
      const names = asked.map((e) => e.event).filter((name) => name !== 'turn' && name !== 'delta')
      assert.deepEqual(names, ['decision', 'done'], `${text}: the card after the sentence`)
      // read back: once, before the card
      const [turn] = (await get(`/v0/threads/${id}`)).body.turns
      assert.deepEqual(turn.parts.map((part) => part.type), ['text', 'decision'], `${text}: read back`)
      assert.equal(turn.parts[0].text, sentence, `${text}: read back`)
      const { request_id: requestId } = asked.find((e) => e.event === 'decision').data
      await events(`/v0/threads/${id}/decisions/${requestId}`, { answer: 'no' })
    }
  })

  await check('a picture job: its keys, and what Splash says once it failed', async () => {
    const id = await chat(null)
    const asked = await events(`/v0/threads/${id}/messages`, { text: 'draw a fox fail', client_id: 'p1' })
    const { request_id: requestId } = asked.find((e) => e.event === 'decision').data
    const yes = await events(`/v0/threads/${id}/decisions/${requestId}`, { answer: 'yes' })
    // The model's words come before the card; after the yes, the job and no words.
    assert.deepEqual(
      asked.map((e) => e.event).filter((name) => name !== 'turn' && name !== 'delta'),
      ['decision', 'done'],
    )
    assert.ok(asked.some((e) => e.event === 'delta'), 'words before the card')
    assert.deepEqual(yes.map((e) => e.event), ['tool_call', 'outcome', 'job', 'done'], 'a yes says nothing')
    const job = yes.find((e) => e.event === 'job').data
    const KEYS = ['id', 'kind', 'state', 'step', 'steps', 'elapsed_s', 'ahead', 'size', 'description', 'attachment', 'error', 'held', 'said']
    keys(job, KEYS, 'job')
    assert.equal(job.said, null, 'nothing said while it waits')
    const deadline = Date.now() + 15_000
    let read = (await get(`/v0/jobs/${job.id}`)).body
    while (read.state !== 'failed') {
      assert.ok(Date.now() < deadline, 'the picture failed')
      await new Promise((resolve) => setTimeout(resolve, 200))
      read = (await get(`/v0/jobs/${job.id}`)).body
    }
    keys(read, KEYS, 'job, failed')
    assert.equal(read.held, null)
    assert.ok(read.said.startsWith("I couldn't draw that picture: "), read.said)
    // The stand-in has no speech-out engine: what Splash says is not read aloud, and no
    // run of the chat was spoken.
    assert.equal((await post(`/v0/jobs/${job.id}/speech`)).status, 404)
    assert.equal((await post(`/v0/threads/${id}/speech/played?client_id=p1`)).status, 404)
  })

  await check('Mail: the Drafts tab, a draft opened, edited, sent and deleted by hand; every refusal of a change', async () => {
    const id = await chat()
    const listed = await get('/v0/apps/mail/items?tab=drafts')
    assert.equal(listed.status, 200)
    keys(listed.body, ['rows', 'next', 'what'], 'drafts')
    assert.equal(listed.body.what, 'drafts')
    draftRows(listed.body.rows, 'drafts')
    assert.deepEqual(listed.body.rows.map((row) => row.ref.id), ['draft-3', 'draft-2', 'draft-1'], 'most recently changed first')
    const [reply, plain, unknown] = await Promise.all(['draft-3', 'draft-2', 'draft-1'].map((d) => get(`/v0/apps/mail/items/${d}`)))
    openDraft(reply.body, 'open draft')
    const thread = reply.body.reply.ref
    assert.deepEqual(reply.body.reply, { ref: thread, subject: 'Re: Hiking trip Saturday' }, 'a reply names the email it answers')
    assert.equal(plain.body.reply, null, 'not a reply')
    assert.equal(unknown.body.reply.subject, null, 'a reply to an email the copy does not hold')

    // A reply lives in its conversation, as in Gmail: shown at its end, its row marked.
    const conversation = (await get(`/v0/apps/mail/items/${thread.id}`)).body
    openItem(conversation, 'the conversation a reply answers')
    assert.deepEqual(conversation.drafts, [reply.body], 'the reply, as opened alone')
    const marked = (await get('/v0/apps/mail/items?tab=all')).body.rows.filter((row) => row.draft)
    assert.deepEqual(marked.map((row) => row.ref), [thread], 'its row, and only its, says a draft answers it')
    await refused(get(`/v0/apps/mail/items/${unknown.body.reply.ref.id}`), 404, 'not_found', 'no conversation to open it in')
    // New recipients keep the conversation; a new subject starts a new email.
    const mine = { to: reply.body.to, subject: reply.body.subject, body: reply.body.body }
    const others = { ...mine, to: 'Mark <mark.davies@example.com>', subject: 'RE:  hiking trip SATURDAY' }
    await post('/v0/apps/mail/items/draft-3/act', { action: 'edit', fields: others })
    assert.deepEqual((await get('/v0/apps/mail/items/draft-3')).body.reply?.ref, thread, 'still a reply')
    await post('/v0/apps/mail/items/draft-3/act', { action: 'edit', fields: { ...mine, subject: 'Sunday instead?' } })
    assert.equal((await get('/v0/apps/mail/items/draft-3')).body.reply, null, 'a new email')
    assert.deepEqual((await get(`/v0/apps/mail/items/${thread.id}`)).body.drafts, [], 'gone from the conversation')
    const searched = (await get('/v0/apps/mail/items?q=Garden%20plan')).body.rows
    assert.ok(searched.every((row) => row.ref.kind === 'mail'), 'a search is of emails only')

    const act = (item, body) => post(`/v0/apps/mail/items/${item}/act`, body)
    const fields = { to: 'priya.shah@example.com', subject: 'Garden plan, at last', body: 'Hi Priya,\n\nThe plan is in.' }
    const edited = await act('draft-2', { action: 'edit', fields, thread_id: id })
    assert.deepEqual(edited.body, {
      changed: [{ kind: 'draft', id: 'draft-2' }],
      line: 'You edited the draft to priya.shah@example.com.',
    })
    const turn = (await get(`/v0/threads/${id}`)).body.turns.at(-1)
    assert.deepEqual(turn.parts.at(-1), { type: 'hand', line: edited.body.line, refs: [{ kind: 'draft', id: 'draft-2' }] })
    const [top] = (await get('/v0/apps/mail/items?tab=drafts')).body.rows
    assert.deepEqual([top.ref.id, top.subject, top.preview], ['draft-2', 'Garden plan, at last', 'Hi Priya, The plan is in.'], 'at the top')
    assert.equal((await get('/v0/apps/mail/items/draft-2')).body.body, fields.body, 'its text as written')

    await refused(act('draft-2', { action: 'edit', fields }), 422, 'unchanged', 'as it reads already')
    await refused(act('draft-2', { action: 'edit', fields: { ...fields, to: 'Priya' } }), 422, 'to', 'not an address')
    await refused(act('draft-2', { action: 'edit', fields: { ...fields, subject: '  ' } }), 422, 'subject', 'no subject')
    await refused(act('draft-2', { action: 'edit', fields: { ...fields, body: '\n' } }), 422, 'body', 'no text')
    await refused(act('draft-2', { action: 'edit' }), 422, 'fields', 'no fields')
    await refused(act('draft-2', { action: 'edit', fields: { to: fields.to } }), 422, 'fields', 'not all three')
    await refused(act('draft-2', { action: 'edit', fields: { ...fields, cc: 'x' } }), 422, 'fields', 'a field it has not')
    await refused(act('draft-2', { action: 'edit', fields: { ...fields, body: 7 } }), 422, 'fields', 'a field not a string')
    await refused(act('draft-2', { action: 'edit', fields: 'words' }), 422, 'fields', 'fields not an object')
    await refused(act('draft-2', { action: 'edit', fields: { ...fields, subject: 'Changed meanwhile' } }), 409, 'changed', 'Splash rewrote it meanwhile')
    assert.match((await get('/v0/apps/mail/items/draft-2')).body.body, /Splash wrote this again\.$/)
    await refused(act('draft-2', { action: 'done' }), 422, 'action', "an action not Mail's")
    await refused(act('draft-2', { action: 'edit', fields, thread_id: 7 }), 422, 'thread_id', 'thread_id not a string')
    await refused(act('draft-99', { action: 'delete' }), 404, 'not_found', 'no such draft')

    const { thread_id: busy } = (await post('/v0/threads')).body
    const slow = await fetch(`${base}/v0/threads/${busy}/messages`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ text: 'something slow', client_id: 'slow-d' }),
    })
    await refused(act('draft-2', { action: 'delete', thread_id: busy }), 409, 'busy', 'a turn runs in that chat')
    await post(`/v0/threads/${busy}/stop`)
    await slow.text()

    const shown = async (item) => {
      const { to, subject, body } = (await get(`/v0/apps/mail/items/${item}`)).body
      return { to, subject, body }
    }
    const sendable = await shown('draft-3')
    await refused(act('draft-3', { action: 'send' }), 422, 'fields', 'a send carries the fields')
    await refused(act('draft-3', { action: 'send', fields: { ...sendable, body: 'Other' } }), 409, 'changed', 'not as shown')
    const sent = await act('draft-3', { action: 'send', fields: sendable, thread_id: id })
    assert.deepEqual(sent.body, { changed: [{ kind: 'draft', id: 'draft-3' }], line: 'You sent the email to mark.davies@example.com.' })
    const sentTurn = (await get(`/v0/threads/${id}`)).body.turns.at(-1)
    assert.deepEqual(sentTurn.parts.at(-1), { type: 'hand', line: sent.body.line, refs: [{ kind: 'draft', id: 'draft-3' }] })
    await refused(get('/v0/apps/mail/items/draft-3'), 404, 'not_found', 'sent: gone from the drafts')

    await act('draft-2', { action: 'edit', fields: { ...fields, subject: 'Refused, at last' } })
    const before = JSON.stringify((await get(`/v0/threads/${id}`)).body)
    const notSent = await act('draft-2', { action: 'send', fields: await shown('draft-2'), thread_id: id })
    assert.equal(notSent.status, 409, 'Gmail refused it: status')
    assert.equal(notSent.body.error, 'not_sent', 'Gmail refused it: word')
    assert.ok(typeof notSent.body.detail === 'string' && notSent.body.detail.length <= 300, 'what Gmail said, one line')
    assert.ok([...notSent.body.detail].every((c) => c.charCodeAt(0) >= 32), 'what Gmail said: no control characters')
    assert.equal(JSON.stringify((await get(`/v0/threads/${id}`)).body), before, 'what Gmail said is not written into the chat')
    assert.equal((await get('/v0/apps/mail/items/draft-2')).status, 200, 'refused: the draft kept')

    const quiet = await act('draft-2', { action: 'edit', fields: { ...fields, subject: 'Garden plan, at last again' } })
    assert.equal(quiet.body.line, null, 'no chat named: no line')

    // Gmail's own confirmation, put to the person: the send waits on their answer.
    assert.equal((await get('/v0/apps/mail/items/draft-2')).body.confirms, false, 'not asked by Gmail')
    await act('draft-2', { action: 'edit', fields: { ...fields, subject: 'Gmail asks, at last' } })
    assert.equal((await get('/v0/apps/mail/items/draft-2')).body.confirms, true, 'Gmail asks its own')
    const asking = await act('draft-2', { action: 'send', fields: await shown('draft-2'), thread_id: id })
    keys(asking.body, ['asks'], 'a send waiting on the answer')
    keys(asking.body.asks, ['id', 'text'], 'asks')
    assert.equal(asking.body.asks.text, 'Send this email to priya.shah@example.com?')
    const question = asking.body.asks.id
    const waitingLine = JSON.stringify((await get(`/v0/threads/${id}`)).body)
    await refused(act('draft-2', { action: 'send', fields: await shown('draft-2') }), 409, 'sending', 'one question at a time')
    await refused(act('draft-2', { action: 'edit', fields }), 409, 'sending', 'held while asked')
    await refused(act('draft-2', { action: 'delete' }), 409, 'sending', 'held while asked')
    await refused(act('draft-2', { action: 'send_answer', text: question, fields: { answer: 'maybe' } }), 422, 'answer', 'send or cancel')
    await refused(act('draft-2', { action: 'send_answer', text: 'ask-0', fields: { answer: 'send' } }), 409, 'unanswered', 'another question')
    assert.equal(JSON.stringify((await get(`/v0/threads/${id}`)).body), waitingLine, 'nothing written while asked')
    await refused(act('draft-2', { action: 'send_answer', text: question, fields: { answer: 'cancel' } }), 409, 'declined', 'Cancel')
    await refused(act('draft-2', { action: 'send_answer', text: question, fields: { answer: 'send' } }), 409, 'unanswered', 'answered once')
    // Answered Send, the send goes on to Gmail, whose own refusal is said as before (a send
    // answered and made is the browser tests'; a later check needs a draft left here).
    await act('draft-2', { action: 'edit', fields: { ...fields, subject: 'Gmail asks, refused' } })
    const again = (await act('draft-2', { action: 'send', fields: await shown('draft-2'), thread_id: id })).body.asks
    const answered = await act('draft-2', { action: 'send_answer', text: again.id, fields: { answer: 'send' }, thread_id: id })
    assert.deepEqual([answered.status, answered.body.error], [409, 'not_sent'], 'answered, then refused by Gmail')
    assert.equal((await get('/v0/apps/mail/items/draft-2')).status, 200, 'refused: the draft kept')
    assert.ok(!JSON.stringify((await get(`/v0/threads/${id}`)).body).includes(again.text), "Gmail's words are not in the chat")

    const deleted = await act('draft-1', { action: 'delete', thread_id: id })
    assert.deepEqual(deleted.body, { changed: [{ kind: 'draft', id: 'draft-1' }], line: 'You deleted the draft to landlord@example.com.' })
    await refused(get('/v0/apps/mail/items/draft-1'), 404, 'not_found', 'deleted')
    assert.ok(!(await get('/v0/apps/mail/items?tab=drafts')).body.rows.some((row) => row.ref.id === 'draft-1'), 'off the tab')
  })

  await check('Reminders: a reminder edited and deleted by hand in its row; every refusal of a change', async () => {
    const id = await chat()
    const week = (await get('/v0/apps/reminders/items?tab=week')).body.rows
    const train = week.find((row) => row.text === 'Book the train to Lisbon')
    assert.match(train.date, /^\d{4}-\d{2}-\d{2}$/, 'its day as stored')
    assert.equal(train.time, null, 'no time')
    const bill = week.find((row) => row.text === 'Pay the electricity bill')
    assert.equal(bill.time, '09:00', 'its time as stored, on a 24-hour clock')

    const act = (row, body) => post(`/v0/apps/reminders/items/${row.ref.id}/act`, body)
    const fields = { text: 'Book the train to Porto', date: train.date, time: '18:30' }
    const edited = await act(train, { action: 'edit', fields, thread_id: id })
    assert.deepEqual(edited.body, { changed: [train.ref], line: 'You changed the reminder "Book the train to Porto".' })
    const turn = (await get(`/v0/threads/${id}`)).body.turns.at(-1)
    assert.deepEqual(turn.parts.at(-1), { type: 'hand', line: edited.body.line, refs: [train.ref] })
    const moved = (await get('/v0/apps/reminders/items?tab=week')).body.rows.find((row) => row.ref.id === train.ref.id)
    assert.deepEqual([moved.text, moved.date, moved.time], ['Book the train to Porto', train.date, '18:30'])
    assert.match(moved.when, / at 6:30 PM$/, 'when, as the person reads it')

    const insurance = (await get('/v0/apps/reminders/items?tab=later')).body.rows.find((row) => row.text === 'Renew the car insurance')
    const later = await act(train, { action: 'edit', fields: { ...fields, date: insurance.date, time: '' } })
    assert.equal(later.body.line, null, 'no chat named: no line')
    assert.ok(!(await get('/v0/apps/reminders/items?tab=week')).body.rows.some((row) => row.ref.id === train.ref.id), 'off This week')
    const there = (await get('/v0/apps/reminders/items?tab=later')).body.rows.find((row) => row.ref.id === train.ref.id)
    assert.deepEqual([there.date, there.time], [insurance.date, null], 'on Later, its time gone')

    const now = { ...fields, date: insurance.date, time: '' }
    await refused(act(train, { action: 'edit', fields: now }), 422, 'unchanged', 'as it is already')
    await refused(act(train, { action: 'edit', fields: { ...now, text: '  ' } }), 422, 'text', 'no text')
    await refused(act(train, { action: 'edit', fields: { ...now, date: 'tomorrow' } }), 422, 'date', 'not a day')
    await refused(act(train, { action: 'edit', fields: { ...now, date: '2099-02-30' } }), 422, 'date', 'no such day')
    await refused(act(train, { action: 'edit', fields: { ...now, time: '25:00' } }), 422, 'time', 'not a time')
    await refused(act(train, { action: 'edit' }), 422, 'fields', 'no fields')
    await refused(act(train, { action: 'edit', fields: { text: 'x' } }), 422, 'fields', 'not all three')
    await refused(act(train, { action: 'edit', fields: { ...now, done: 'yes' } }), 422, 'fields', 'a field it has not')
    await refused(act(train, { action: 'edit', fields: { ...now, time: null } }), 422, 'fields', 'a field not a string')
    await refused(act(train, { action: 'edit', fields: { ...now, text: 'Changed meanwhile' } }), 409, 'changed', 'Splash changed it meanwhile')
    await refused(act(train, { action: 'edit', fields: now, thread_id: 7 }), 422, 'thread_id', 'thread_id not a string')
    await refused(post('/v0/apps/reminders/items/reminder-9999/act', { action: 'delete' }), 404, 'not_found', 'no such reminder')

    const deleted = await act(insurance, { action: 'delete', thread_id: id })
    assert.deepEqual(deleted.body, { changed: [insurance.ref], line: 'You deleted the reminder "Renew the car insurance".' })
    await refused(act(insurance, { action: 'delete' }), 404, 'not_found', 'deleted')
    const left = (await get('/v0/apps/reminders/items?tab=later')).body.rows
    assert.ok(!left.some((row) => row.ref.id === insurance.ref.id), 'off the tab')
  })

  await check('Calendar: an event edited and deleted by hand in its row; an invitation never named; every refusal', async () => {
    const id = await chat()
    const week = (await get('/v0/apps/calendar/items?tab=week')).body.rows
    const games = week.find((row) => row.title === 'Board game night')
    assert.match(games.date, /^\d{4}-\d{2}-\d{2}$/, 'its day as stored')
    assert.deepEqual([games.start, games.end], ['19:00', '22:30'], 'its times as stored, on a 24-hour clock')

    const act = (row, body) => post(`/v0/apps/calendar/items/${row.ref.id}/act`, body)
    const fields = { title: 'Board games at home', date: games.date, start: '18:00', end: '21:00' }
    const edited = await act(games, { action: 'edit', fields, thread_id: id })
    assert.deepEqual(edited.body, { changed: [games.ref], line: 'You changed the event "Board games at home".' })
    const turn = (await get(`/v0/threads/${id}`)).body.turns.at(-1)
    assert.deepEqual(turn.parts.at(-1), { type: 'hand', line: edited.body.line, refs: [games.ref] })
    const moved = (await get('/v0/apps/calendar/items?tab=week')).body.rows.find((row) => row.ref.id === games.ref.id)
    assert.deepEqual([moved.title, moved.date, moved.start, moved.end], ['Board games at home', games.date, '18:00', '21:00'])
    assert.match(moved.when, /, 6:00–9:00 PM$/, 'when, as the person reads it')

    await refused(act(games, { action: 'edit', fields }), 422, 'unchanged', 'as it is already')
    await refused(act(games, { action: 'edit', fields: { ...fields, title: '  ' } }), 422, 'title', 'no title')
    await refused(act(games, { action: 'edit', fields: { ...fields, date: 'tomorrow' } }), 422, 'date', 'not a day')
    await refused(act(games, { action: 'edit', fields: { ...fields, start: '25:00' } }), 422, 'start', 'not a time')
    await refused(act(games, { action: 'edit', fields: { ...fields, end: '' } }), 422, 'end', 'no end')
    await refused(act(games, { action: 'edit', fields: { ...fields, end: '17:00' } }), 422, 'end', 'an end before the start')
    await refused(act(games, { action: 'edit' }), 422, 'fields', 'no fields')
    await refused(act(games, { action: 'edit', fields: { title: 'x' } }), 422, 'fields', 'not all four')
    await refused(act(games, { action: 'edit', fields: { ...fields, where: 'Home' } }), 422, 'fields', 'a field it has not')
    await refused(act(games, { action: 'edit', fields: { ...fields, end: null } }), 422, 'fields', 'a field not a string')
    await refused(act(games, { action: 'edit', fields: { ...fields, title: 'Changed meanwhile' } }), 409, 'changed', 'Splash changed it meanwhile')
    await refused(act(games, { action: 'done' }), 422, 'action', 'no tick')
    await refused(post('/v0/apps/calendar/items/event-9999/act', { action: 'delete' }), 404, 'not_found', 'no such event')

    const pottery = week.find((row) => row.ref.kind === 'event' && row.invited_by !== null)
    const invited = await act(pottery, {
      action: 'edit',
      fields: { title: 'Pottery', date: pottery.date, start: pottery.start, end: pottery.end },
      thread_id: id,
    })
    assert.deepEqual(invited.body, { changed: [pottery.ref], line: 'You changed an invitation.' })
    const kept = (await get('/v0/apps/calendar/items?tab=week')).body.rows.find((row) => row.ref.id === pottery.ref.id)
    assert.equal(kept.invited_by, pottery.invited_by, 'who invited stays')
    const declined = await act(pottery, { action: 'delete', thread_id: id })
    assert.deepEqual(declined.body, { changed: [pottery.ref], line: 'You deleted an invitation.' })

    const deleted = await act(games, { action: 'delete', thread_id: id })
    assert.deepEqual(deleted.body, { changed: [games.ref], line: 'You deleted the event "Board games at home".' })
    await refused(act(games, { action: 'delete' }), 404, 'not_found', 'deleted')
    const left = (await get('/v0/apps/calendar/items?tab=week')).body.rows
    assert.ok(!left.some((row) => [games.ref.id, pottery.ref.id].includes(row.ref.id)), 'off the tab')
  })

  await check('Calendar: the reminders beside the events; one ticked, edited and deleted there as on Reminders', async () => {
    const read = async (app, tab) => (await get(`/v0/apps/${app}/items?tab=${tab}`)).body.rows
    const act = (row, body) => post(`/v0/apps/calendar/items/${row.ref.id}/act`, body)
    const train = (await read('calendar', 'week')).find((row) => row.ref.kind === 'reminder')
    const due = (date, time) => ({ text: train.text, date, time })
    const today = (await read('calendar', 'today')).find((row) => row.ref.kind === 'event').date

    // one order: overdue first, then no time, an event before a reminder at its time
    assert.equal((await act(train, { action: 'edit', fields: due(today, '15:30') })).status, 200)
    const rows = await read('calendar', 'today')
    assert.ok(rows.every((row) => row.done !== true), 'none that is done')
    const late = rows.map((row) => row.overdue === true)
    assert.deepEqual(late, late.toSorted((a, b) => Number(b) - Number(a)), 'the overdue first')
    const at = rows.findIndex((row) => row.ref.id === train.ref.id)
    assert.deepEqual([rows[at - 1].title, rows[at].when], ['Dentist', '3:30 PM'])
    assert.equal((await act(train, { action: 'edit', fields: due(today, '') })).status, 200)
    const untimed = (await read('calendar', 'today')).find((row) => row.ref.id === train.ref.id)
    assert.equal(untimed.when, 'Any time')

    // an id says its kind
    const event = (await read('calendar', 'today')).find((row) => row.ref.kind === 'event')
    await refused(act({ ref: { id: event.ref.id.replace('event-', '') } }, { action: 'delete' }), 404, 'not_found', 'an id with no kind')

    assert.deepEqual((await act(train, { action: 'done' })).body.changed, [train.ref])
    assert.ok(!(await read('calendar', 'today')).some((row) => row.ref.id === train.ref.id), 'ticked, it leaves')
    assert.ok((await read('reminders', 'done')).some((row) => row.ref.id === train.ref.id), 'done on Reminders')
    assert.deepEqual((await act(train, { action: 'delete' })).body.changed, [train.ref])
    assert.ok(!(await read('reminders', 'done')).some((row) => row.ref.id === train.ref.id), 'gone')
  })

  await check('Mail with Gmail signed out: 409 not_connected', async () => {
    const [email] = (await get('/v0/apps/mail/items')).body.rows
    await post('/v0/connections/gmail/signout')
    await refused(get('/v0/apps/mail/items?tab=unread'), 409, 'not_connected', 'list')
    await refused(get(`/v0/apps/mail/items/${email.ref.id}`), 409, 'not_connected', 'open')
    assert.equal((await get('/v0/apps/reminders/items')).status, 200, 'other apps still read')
    const drafts = await get('/v0/apps/mail/items?tab=drafts')
    assert.equal(drafts.status, 200, 'the drafts are the app’s own: still read')
    assert.equal((await get(`/v0/apps/mail/items/${drafts.body.rows[0].ref.id}`)).status, 200, 'a draft still opens')
  })

  await check('Connections: a narrower sign-in widens; a sign-in opens again and cancels', async () => {
    const listed = async (name) =>
      (await get('/v0/connections')).body.connections.find((connection) => connection.name === name)
    assert.deepEqual(await listed('contacts'), {
      name: 'contacts',
      service: 'Google Contacts',
      state: 'connected',
      lacks: 'change contacts',
      allow: 'changing contacts',
    })
    await refused(post('/v0/connections/calendar/signin/again'), 409, 'not_signing_in', 'nothing under way')
    await refused(post('/v0/connections/calendar/signin/cancel'), 409, 'not_signing_in', 'nothing to cancel')
    await refused(post('/v0/connections/nobody/signin/cancel'), 404, 'not_found', 'no such connection')

    const widening = await post('/v0/connections/contacts/signin')
    assert.equal(widening.status, 202)
    assert.deepEqual(widening.body, {
      name: 'contacts',
      service: 'Google Contacts',
      state: 'signing_in',
      wait_seconds: 300,
    })
    assert.equal((await post('/v0/connections/contacts/signin/again')).status, 200, 'opened again')
    const cancelled = await post('/v0/connections/contacts/signin/cancel')
    assert.equal(cancelled.status, 200)
    assert.equal(cancelled.body.state, 'connected', 'back to the state before')
    assert.equal(cancelled.body.allow, 'changing contacts', 'with what it lacked')
    assert.deepEqual(await listed('contacts'), cancelled.body)
  })

  await check('Connections: a first sign-in takes a client, kept when it is cancelled', async () => {
    const client = { client_id: 'id-1.apps.googleusercontent.com', client_secret: 'secret-1' }
    await refused(post('/v0/connections/drive/signin'), 400, 'client', 'no client given')
    await refused(post('/v0/connections/drive/signin', { client_id: client.client_id }), 400, 'client', 'one value')
    await refused(post('/v0/connections/drive/signin', { ...client, client_secret: '  ' }), 400, 'client', 'blank')
    await refused(post('/v0/connections/contacts/signin', client), 409, 'signed_in', 'a sign-in is kept')

    const started = await post('/v0/connections/drive/signin', client)
    assert.equal(started.status, 202)
    assert.deepEqual(started.body, {
      name: 'drive',
      service: 'Google Drive',
      state: 'signing_in',
      wait_seconds: 300,
    })
    const cancelled = await post('/v0/connections/drive/signin/cancel')
    assert.equal(cancelled.status, 200)
    assert.deepEqual(cancelled.body, { name: 'drive', service: 'Google Drive', state: 'signed_out' }, 'its client kept')
    assert.equal((await post('/v0/connections/drive/signin')).status, 202, 'signs in with the kept client')
    await post('/v0/connections/drive/signin/cancel')
  })

  await check('Knowledge: newest first, files being read with their progress, by cursor to its end', async () => {
    const first = (await get('/v0/apps/knowledge/items')).body
    assert.equal(first.rows.length, 25)
    assert.equal(typeof first.next, 'string')
    const dates = first.rows.map((row) => row.date)
    assert.deepEqual(dates, [...dates].sort().reverse(), 'newest first')
    assert.deepEqual(
      first.rows.filter((row) => row.progress !== null).map((row) => [row.title, row.line, row.progress]),
      [
        ['Bayline Movers quote.pdf', 'Waiting to be read, stage 1 of 4', { done: 0, of: 0 }],
        ['Tenancy deposit guide.pdf', 'Indexing it, stage 3 of 4', { done: 6, of: 12 }],
      ],
    )
    const lines = Object.fromEntries(first.rows.map((row) => [row.title, row.line]))
    assert.equal(lines['Mark Ostrow'], 'My landlord, a change waits for your yes')
    assert.equal(lines['Your dentist is Dr. Okoye at Harbor Dental.'], 'From the chat Dentist appointment')
    assert.match(lines["You'd like to be moved out before the end of February."], /^Saved /)
    let page = first
    let seen = page.rows.length
    while (page.next) {
      const next = await get(`/v0/apps/knowledge/items?cursor=${page.next}`)
      assert.equal(next.status, 200)
      rows(next.body.rows, 'knowledge', 'knowledge batch', seen + 1)
      seen += next.body.rows.length
      page = next.body
    }
    assert.equal(seen, 50, '40 memories, 5 people, 5 files; no space')
    const deposit = (await get('/v0/apps/knowledge/items?q=deposit%20within')).body.rows
    assert.deepEqual(deposit.map((row) => row.line), ['From a chat that was deleted'])
    const address = (await get('/v0/apps/knowledge/items?q=HARBOURLIGHT')).body.rows
    assert.deepEqual(address.map((row) => row.title), ['Theo Vandenberghe'], 'an address, in any case')
    const note = (await get('/v0/apps/knowledge/items?q=pier%20road')).body.rows
    assert.deepEqual(note.map((row) => row.title), ['Dr. Amara Okoye'], "a person's note")
    assert.deepEqual((await get('/v0/apps/knowledge/items?q=zzzz')).body, {
      rows: [], next: null, what: 'items matching "zzzz"',
    })
    await refused(get('/v0/apps/knowledge/items?tab=recent'), 422, 'tab', 'a tab Knowledge has not')
  })

  await check('Knowledge: each tab of one kind holds that kind alone, in the same order, by cursor', async () => {
    const whole = []
    for (let page = (await get('/v0/apps/knowledge/items?tab=all')).body; ; ) {
      whole.push(...page.rows)
      if (!page.next) break
      page = (await get(`/v0/apps/knowledge/items?tab=all&cursor=${page.next}`)).body
    }
    for (const [tab, kind, count] of [['memories', 'memory', 40], ['people', 'person', 5], ['files', 'file', 5]]) {
      const held = []
      for (let page = (await get(`/v0/apps/knowledge/items?tab=${tab}`)).body; ; ) {
        rows(page.rows, 'knowledge', `knowledge ${tab}`, held.length + 1)
        held.push(...page.rows)
        if (!page.next) break
        page = (await get(`/v0/apps/knowledge/items?tab=${tab}&cursor=${page.next}`)).body
      }
      assert.equal(held.length, count, tab)
      assert.deepEqual(
        held.map((row) => row.ref.id),
        whole.filter((row) => row.kind === kind).map((row) => row.ref.id),
        `${tab}: the same order`,
      )
    }
  })

  await check('Knowledge: an item opened, one shape for each kind, Gmail signed out', async () => {
    const open = async (id, kind) => {
      const { status, body } = await get(`/v0/apps/knowledge/items/${id}`)
      assert.equal(status, 200, id)
      knowledgeItem(body, kind, id)
      return body
    }
    const dentist = await open('memory-1', 'memory')
    assert.equal(dentist.title, 'Your dentist is Dr. Okoye at Harbor Dental.')
    assert.equal(dentist.subtitle, null, 'the chat it came from has a day of its own')
    assert.deepEqual(dentist.actions, ['correct', 'erase', 'file', 'unfile', 'spaces'])
    assert.equal(sectionOf(dentist, 'Came from').count, null)
    const [chatBlock] = sectionOf(dentist, 'Came from').blocks
    const { threads } = (await get('/v0/threads')).body
    const thread = threads.find((each) => each.title === 'Dentist appointment')
    assert.deepEqual(chatBlock, {
      type: 'chat', thread_id: thread.thread_id, title: 'Dentist appointment', date: chatBlock.date, exists: true,
    })
    assert.ok(!Number.isNaN(Date.parse(chatBlock.date)), 'the chat\'s day')
    assert.deepEqual(sectionOf(dentist, 'Linked').blocks[0].items.map((link) => link.title), ['Dr. Amara Okoye'])

    const deposit = await open('memory-6', 'memory')
    assert.match(deposit.subtitle, /^Saved /, 'a deleted chat has no day: the day it was saved')
    assert.deepEqual(sectionOf(deposit, 'Came from').blocks, [
      { type: 'chat', thread_id: 'c-deleted-1', title: null, date: null, exists: false },
    ])
    assert.deepEqual(sectionOf(deposit, 'Linked').blocks[0].items.map((link) => link.ref), [
      { kind: 'person', id: 'person-1' }, { kind: 'file', id: 'file-lease' },
    ])
    const fromFile = await open('memory-7', 'memory')
    assert.deepEqual(sectionOf(fromFile, 'Came from').blocks[0].items.map((link) => link.title), ['Lease 2026.pdf'])
    assert.equal(fromFile.subtitle, null)
    assert.deepEqual(sectionOf(await open('memory-8', 'memory'), 'Came from').blocks, [
      { type: 'text', text: 'From a file that is no longer here' },
    ])
    const saved = await open('memory-4', 'memory')
    assert.equal(sectionOf(saved, 'Came from'), undefined, 'saved from no chat or file')
    assert.match(saved.subtitle, /^Saved /)

    const mark = await open('person-1', 'person')
    assert.equal(mark.subtitle, 'My landlord')
    assert.deepEqual(mark.actions, ['file', 'unfile', 'spaces'])
    assert.deepEqual(sectionOf(mark, 'Spaces'), { heading: 'Spaces', count: 0, blocks: [] }, 'in no space: the card alone')
    assert.equal(sectionOf(mark, 'How to reach them').count, null)
    assert.equal(sectionOf(mark, 'Notes').count, 3)
    assert.deepEqual(sectionOf(mark, 'How to reach them').blocks[0].rows.map((row) => row.state), [
      'Confirmed', 'Confirmed', 'Not confirmed',
    ])
    assert.deepEqual(sectionOf(mark, 'Notes').blocks.map((block) => block.type), ['text', 'text', 'lines'])
    assert.equal(sectionOf(mark, 'Notes').blocks[2].rows[0].state, 'Waiting for your yes')
    assert.deepEqual(sectionOf(mark, 'Memories that mention them').blocks[0].items.map((link) => link.ref.id), ['memory-6'])
    assert.equal((await open('person-5', 'person')).subtitle, null)
    assert.equal(sectionOf(await open('person-3', 'person'), 'Related').blocks[0].items[0].line, 'Maya is Priya’s friend')

    const lease = await open('file-lease', 'file')
    assert.match(lease.subtitle, /^Added [^·]*$/, 'ready: its day alone')
    assert.deepEqual(lease.actions, ['file', 'unfile', 'spaces'])
    assert.deepEqual(sectionOf(lease, 'Memories from it').blocks[0].items.map((link) => link.ref.id), ['memory-6', 'memory-7'])
    await refused(get('/v0/apps/knowledge/items/memory-999'), 404, 'not_found', 'no such item')
  })

  await check('Knowledge: a memory corrected and erased by hand; every refusal of a change', async () => {
    const id = await chat()
    const act = (item, body) => post(`/v0/apps/knowledge/items/${item}/act`, body)
    const corrected = await act('memory-4', { action: 'correct', text: '  You would like to move out by February.  ', thread_id: id })
    assert.deepEqual(corrected.body, { changed: [{ kind: 'memory', id: 'memory-4' }], line: 'You corrected a memory.' })
    const [top] = (await get('/v0/apps/knowledge/items')).body.rows
    assert.deepEqual([top.ref.id, top.title], ['memory-4', 'You would like to move out by February.'], 'trimmed, and newest')
    const turn = (await get(`/v0/threads/${id}`)).body.turns.at(-1)
    assert.deepEqual(turn.parts.at(-1), { type: 'hand', line: 'You corrected a memory.', refs: [{ kind: 'memory', id: 'memory-4' }] })

    await refused(act('memory-4', { action: 'correct' }), 422, 'text', 'no text')
    await refused(act('memory-4', { action: 'correct', text: '   ' }), 422, 'text', 'empty once trimmed')
    await refused(act('memory-4', { action: 'correct', text: 'x'.repeat(2001) }), 422, 'text', 'over 2,000 characters')
    await refused(act('memory-4', { action: 'correct', text: 7 }), 422, 'text', 'text not a string')
    await refused(act('memory-4', { action: 'correct', text: 'You would like to move out by February.' }), 422, 'unchanged', 'its own words')
    await refused(act('memory-4', { action: 'correct', text: 'Your dentist is Dr. Okoye at Harbor Dental.' }), 409, 'exists', "another memory's words")
    await refused(act('memory-4', { action: 'correct', text: 'unreachable words' }), 502, 'unreachable', 'the backend not reached')
    await refused(act('memory-4', { action: 'correct', text: 'rewritten meanwhile' }), 409, 'changed', 'Splash rewrote it meanwhile')
    assert.match((await get('/v0/apps/knowledge/items/memory-4')).body.title, /Splash wrote this again\.$/)
    await refused(act('person-1', { action: 'erase' }), 422, 'action', 'a person takes no action')
    await refused(act('file-lease', { action: 'correct', text: 'x' }), 422, 'action', 'a file takes no action')
    await refused(act('memory-4', { action: 'done' }), 422, 'action', "an action not Knowledge's")
    await refused(act('memory-4', { action: 'erase', thread_id: 7 }), 422, 'thread_id', 'thread_id not a string')
    await refused(act('memory-999', { action: 'erase' }), 404, 'not_found', 'no such memory')

    const { thread_id: busy } = (await post('/v0/threads')).body
    const slow = await fetch(`${base}/v0/threads/${busy}/messages`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ text: 'something slow', client_id: 'slow-k' }),
    })
    await refused(act('memory-4', { action: 'erase', thread_id: busy }), 409, 'busy', 'a turn runs in that chat')
    await post(`/v0/threads/${busy}/stop`)
    await slow.text()

    const erased = await act('memory-6', { action: 'erase', thread_id: id })
    assert.deepEqual(erased.body, { changed: [{ kind: 'memory', id: 'memory-6' }], line: 'You erased a memory.' })
    await refused(get('/v0/apps/knowledge/items/memory-6'), 404, 'not_found', 'erased')
    const mark = (await get('/v0/apps/knowledge/items/person-1')).body
    assert.equal(sectionOf(mark, 'Memories that mention them'), undefined, 'gone from the person it mentioned')
    assert.equal((await act('memory-5', { action: 'erase' })).body.line, null, 'no chat named: no line')
  })

  await check('Knowledge on the screen: checked, then read as nothing open', async () => {
    const id = await chat(null)
    const listed = (await get('/v0/apps/knowledge/items')).body.rows
    const screen = {
      app: 'knowledge', what: { tab: 'all' },
      rows: listed.slice(0, 3).map(({ ref: r, pos }) => ({ ref: r, pos })), open: listed[0].ref,
    }
    const sent = await events(`/v0/threads/${id}/messages`, { text: 'open the second one', client_id: 'k1', screen })
    assert.ok(!sent.some((e) => e.event === 'show'), 'no show')
    const said = sent.filter((e) => e.event === 'delta').map((e) => e.data.text).join('')
    assert.equal(said, 'Which list do you mean? Open it and ask again.', 'as with nothing on the screen')
    const mailRow = { ...screen, rows: [{ ref: { kind: 'mail', id: 'x' }, pos: 1 }] }
    await refused(post(`/v0/threads/${id}/messages`, { text: 'hi', client_id: 'k2', screen: mailRow }), 422, 'screen', 'a kind not of Knowledge')
  })

  await check('Knowledge: a file added is at the top, read in stages to ready; its line in the chat; each refusal', async () => {
    const id = await chat()
    const added = await addFile('Boiler notes.md', '# Boiler\nThe code is 4417.\n', id)
    assert.equal(added.status, 201)
    keys(added.body, ['changed', 'line'], 'added')
    const [fileRef] = added.body.changed
    ref(fileRef, 'file', 'added.changed[0]')
    assert.equal(added.body.line, 'You added a file.')
    const turn = (await get(`/v0/threads/${id}`)).body.turns.at(-1)
    assert.deepEqual(turn.parts.at(-1), { type: 'hand', line: 'You added a file.', refs: [fileRef] })
    const top = () => get('/v0/apps/knowledge/items').then(({ body }) => body.rows[0])
    const first = await top()
    assert.deepEqual(first.ref, fileRef, 'at the top')
    assert.deepEqual([first.title, first.line, first.progress], ['Boiler notes.md', 'Waiting to be read, stage 1 of 4', { done: 0, of: 0 }])
    const stages = new Set([first.line])
    const deadline = Date.now() + 10_000
    let row = first
    while (row.progress !== null) {
      assert.ok(Date.now() < deadline, 'read within ten seconds')
      await new Promise((resolve) => setTimeout(resolve, 150))
      row = await top()
      stages.add(row.line)
    }
    assert.ok(stages.has('Indexing it, stage 3 of 4') && stages.has('Saving it, stage 4 of 4'), [...stages].join(', '))
    assert.match(row.line, /^Added /)
    assert.match((await get(`/v0/apps/knowledge/items/${fileRef.id}`)).body.subtitle, /^Added [^·]*$/)
    assert.equal((await addFile('notes.md', 'words')).body.line, null, 'no chat, no line')

    await refused(addFile('photo.jpg', 'x'), 415, 'type', 'a kind it does not read')
    await refused(addFile('notes', 'x'), 415, 'type', 'no kind')
    await refused(addFile('empty.txt', ''), 422, 'empty', 'no bytes')
    await refused(addFile('copy.md', '# Boiler\nThe code is 4417.\n'), 409, 'exists', 'the same bytes')
    await refused(addFile('Lease 2026.pdf', 'other'), 409, 'exists', 'a file already there')
    await refused(addFile('big.pdf', new Uint8Array(20 * 1024 * 1024 + 1)), 413, 'too_big', 'over 20 MB')
    const response = await fetch(`${base}/v0/apps/knowledge/files`, { method: 'POST', body: 'x' })
    assert.deepEqual([response.status, await response.json()], [422, { error: 'file' }], 'not a form')
    assert.equal((await addFile('unreachable.md', 'x')).status, 500, 'a failure')
    const unreadable = (await addFile('unreadable scan.pdf', 'scan')).body.changed[0]
    const until = Date.now() + 5_000
    let opened
    do {
      assert.ok(Date.now() < until, 'given up within five seconds')
      await new Promise((resolve) => setTimeout(resolve, 150))
      opened = (await get(`/v0/apps/knowledge/items/${unreadable.id}`)).body
    } while (/ · Being read$/.test(opened.subtitle))
    assert.match(opened.subtitle, / · Could not be read$/)
  })

  await check('Knowledge: the Spaces tab, a space opened, made, edited, archived, deleted; filing; each refusal', async () => {
    const id = await chat()
    const act = (item, body) => post(`/v0/apps/knowledge/items/${item}/act`, body)
    const spaces = async (query = '') => (await get(`/v0/apps/knowledge/items?tab=spaces${query}`)).body
    const open = async (item) => {
      const { status, body } = await get(`/v0/apps/knowledge/items/${item}`)
      assert.equal(status, 200, item)
      knowledgeItem(body, item.split('-')[0], item)
      return body
    }
    const listed = await spaces()
    rows(listed.rows, 'knowledge', 'spaces')
    assert.deepEqual(
      listed.rows.map((row) => [row.title, row.line, row.archived]),
      [
        ['Health', '5 things · Check-ups, my knee, and training for a 10K in April.', false],
        ['Moving house', '2 things · Leaving 18 Alder Street by the end of February.', false],
        ['Old flat', 'Archived · 1 thing · The flat before this one.', true],
      ],
      'the active ones first, the most recently changed first, then the archived',
    )
    assert.deepEqual((await spaces('&q=ALDER')).rows.map((row) => row.title), ['Moving house'], 'what it is for, in any case')
    assert.deepEqual((await spaces('&q=Okoye')).rows, [], 'a search reads the spaces alone')
    assert.ok(!(await get('/v0/apps/knowledge/items?q=Health')).body.rows.some((row) => row.kind === 'space'), 'All finds no space')
    await refused(get('/v0/apps/knowledge/items?tab=people&q=Mark'), 422, 'query', 'tab and q on a tab of no search of its own')

    const health = await open('space-1')
    assert.deepEqual([health.title, health.subtitle, health.actions], ['Health', null, ['edit', 'archive', 'delete', 'add']])
    assert.deepEqual(sectionOf(health, "What it's for").blocks, [{ type: 'text', text: 'Check-ups, my knee, and training for a 10K in April.' }])
    assert.equal(sectionOf(health, "What it's for").count, null)
    assert.equal(sectionOf(health, 'In this space').count, 5)
    assert.deepEqual(
      sectionOf(health, 'In this space').blocks.map((block) => block.items.map((link) => link.ref.id)),
      [['person-4', 'memory-39', 'memory-40', 'memory-1', 'file-10k']],
      'one list: people, then memories, then files, the most recently filed first',
    )
    const old = await open('space-3')
    assert.deepEqual([old.subtitle, old.actions], ['Archived', ['edit', 'restore', 'delete']])
    const dentist = await open('memory-1')
    assert.deepEqual(sectionOf(dentist, 'Spaces').blocks[0].items.map((link) => [link.ref, link.title]), [
      [{ kind: 'space', id: 'space-1' }, 'Health'],
    ])

    const made = await post('/v0/apps/knowledge/spaces', { name: '  Garden  ', description: 'Beds, pots and the terrace.', thread_id: id })
    assert.equal(made.status, 201)
    assert.deepEqual(made.body, { changed: [{ kind: 'space', id: 'space-4' }], line: 'You made the space Garden.' })
    const turn = (await get(`/v0/threads/${id}`)).body.turns.at(-1)
    assert.deepEqual(turn.parts.at(-1), { type: 'hand', line: 'You made the space Garden.', refs: [{ kind: 'space', id: 'space-4' }] })
    const empty = await open('space-4')
    assert.deepEqual(sectionOf(empty, 'In this space'), { heading: 'In this space', count: 0, blocks: [] })
    assert.equal((await spaces()).rows[0].line, 'Nothing filed · Beds, pots and the terrace.', 'newest at the top')
    const bare = await post('/v0/apps/knowledge/spaces', { name: 'Books' })
    assert.deepEqual([bare.status, bare.body.line], [201, null], 'no description, no chat: no line')
    assert.equal(sectionOf(await open(bare.body.changed[0].id), "What it's for"), undefined)
    const make = (body) => post('/v0/apps/knowledge/spaces', body)
    await refused(make({ name: 'garden' }), 409, 'exists', 'a name another space has, in any case')
    await refused(make({ name: '   ' }), 422, 'text', 'no name')
    await refused(make({ name: 'x'.repeat(61) }), 422, 'text', 'a name over 60 characters')
    await refused(make({ name: 'Two\nlines' }), 422, 'text', 'a name of two lines')
    await refused(make({ name: 'Long', description: 'x'.repeat(501) }), 422, 'text', 'a description over 500 characters')
    await refused(make({ name: 7 }), 422, 'text', 'a name not words')
    await refused(make({ name: 'Chat', thread_id: 7 }), 422, 'thread_id', 'thread_id not a string')

    const renamed = await act('space-4', { action: 'edit', fields: { name: 'Gardening' }, thread_id: id })
    assert.deepEqual(renamed.body, { changed: [{ kind: 'space', id: 'space-4' }], line: 'You renamed Garden to Gardening.' })
    const about = await act('space-4', { action: 'edit', fields: { description: 'The beds.' }, thread_id: id })
    assert.equal(about.body.line, 'You changed what Gardening is about.')
    await refused(act('space-4', { action: 'edit', fields: { name: 'HEALTH' } }), 409, 'exists', 'renamed to a name another has')
    await refused(act('space-4', { action: 'edit', fields: { name: 'Gardening' } }), 422, 'unchanged', 'as it is')
    await refused(act('space-4', { action: 'edit', fields: { title: 'x' } }), 422, 'fields', 'a field a space has not')
    await refused(act('space-4', { action: 'edit' }), 422, 'fields', 'no fields')
    await refused(act('space-4', { action: 'edit', fields: { name: 7 } }), 422, 'fields', 'a field not words')
    await refused(act('space-4', { action: 'edit', fields: { name: '' } }), 422, 'text', 'no name')
    await refused(act('space-4', { action: 'correct', text: 'x' }), 422, 'action', 'a space is not corrected')
    await refused(act('space-4', { action: 'file', text: 'space-1' }), 422, 'action', 'a space is not filed')
    await refused(act('memory-2', { action: 'archive' }), 422, 'action', 'a memory is not archived')

    const filed = await act('memory-2', { action: 'file', text: 'space-4', thread_id: id })
    assert.deepEqual(filed.body, {
      changed: [{ kind: 'memory', id: 'memory-2' }, { kind: 'space', id: 'space-4' }],
      line: 'You added a memory to Gardening.',
    })
    assert.equal((await act('person-4', { action: 'file', text: 'space-4', thread_id: id })).body.line, 'You added Dr. Amara Okoye to Gardening.')
    assert.equal((await act('file-garden', { action: 'file', text: 'space-4', thread_id: id })).body.line, 'You added Garden plan.md to Gardening.')
    assert.deepEqual(sectionOf(await open('person-4'), 'Spaces').blocks[0].items.map((link) => link.title), ['Gardening', 'Health'])
    await refused(act('memory-2', { action: 'file', text: 'space-4' }), 409, 'changed', 'filed already')
    await refused(act('memory-2', { action: 'file', text: 'space-99' }), 409, 'changed', 'no such space')
    await refused(act('memory-2', { action: 'file', text: 'space-3' }), 409, 'changed', 'an archived space takes no filing')
    await refused(act('memory-2', { action: 'file', text: 'Health' }), 422, 'text', 'no space id')
    await refused(act('memory-2', { action: 'file' }), 422, 'text', 'no space named')
    await refused(act('memory-3', { action: 'unfile', text: 'space-4' }), 409, 'changed', 'not filed there')
    const out = await act('person-4', { action: 'unfile', text: 'space-4', thread_id: id })
    assert.equal(out.body.line, 'You took Dr. Amara Okoye out of Gardening.')
    assert.equal((await act('memory-2', { action: 'unfile', text: 'space-4', thread_id: id })).body.line, 'You took a memory out of Gardening.')
    assert.equal((await act('memory-8', { action: 'unfile', text: 'space-3' })).status, 200, 'taken out of an archived space')

    assert.equal((await act('space-4', { action: 'archive', thread_id: id })).body.line, 'You archived Gardening.')
    await refused(act('space-4', { action: 'archive' }), 409, 'changed', 'archived already')
    assert.equal((await spaces()).rows.at(-2).title, 'Gardening', 'among the archived, the most recently changed first')
    assert.equal((await act('space-4', { action: 'restore', thread_id: id })).body.line, 'You brought Gardening back.')
    await refused(act('space-4', { action: 'restore' }), 409, 'changed', 'active already')

    assert.equal((await act('memory-1', { action: 'erase' })).status, 200)
    assert.deepEqual(
      sectionOf(await open('space-1'), 'In this space').blocks.map((block) => block.items.map((link) => link.ref.id)),
      [['person-4', 'memory-39', 'memory-40', 'file-10k']],
      'a memory erased leaves the spaces it was in',
    )
    const deleted = await act('space-4', { action: 'delete', thread_id: id })
    assert.deepEqual(deleted.body, { changed: [{ kind: 'space', id: 'space-4' }], line: 'You deleted the space Gardening.' })
    await refused(get('/v0/apps/knowledge/items/space-4'), 404, 'not_found', 'deleted')
    assert.equal((await get('/v0/apps/knowledge/items/file-garden')).status, 200, 'what was filed in it stays')
    assert.deepEqual(sectionOf(await open('file-garden'), 'Spaces').blocks, [])
    const again = await make({ name: 'Garden' })
    assert.equal(again.body.changed[0].id, 'space-6', 'an id is never given again')
  })

  await check('Knowledge: several things added to a space at once; the spaces a thing is in, set at once', async () => {
    const id = await chat()
    const act = (item, body) => post(`/v0/apps/knowledge/items/${item}/act`, body)
    const added = await act('space-2', { action: 'add', items: ['memory-2', 'person-3', 'memory-4'], thread_id: id })
    assert.deepEqual(added.body, {
      changed: [{ kind: 'space', id: 'space-2' }, { kind: 'memory', id: 'memory-2' }, { kind: 'person', id: 'person-3' }],
      line: 'You added 2 things to Moving house.',
    }, 'the one in it already passed over')
    const turn = (await get(`/v0/threads/${id}`)).body.turns.at(-1)
    assert.equal(turn.parts.at(-1).line, 'You added 2 things to Moving house.')
    const one = await act('space-2', { action: 'add', items: ['person-3', 'file-garden'], thread_id: id })
    assert.deepEqual(one.body, {
      changed: [{ kind: 'file', id: 'file-garden' }, { kind: 'space', id: 'space-2' }],
      line: 'You added Garden plan.md to Moving house.',
    }, 'one thing filed: its own filing')
    await refused(act('space-2', { action: 'add', items: ['person-3'] }), 409, 'unchanged', 'all in it already')
    await refused(act('space-2', { action: 'add', items: [] }), 422, 'items', 'no things')
    await refused(act('space-2', { action: 'add' }), 422, 'items', 'no items')
    await refused(act('space-2', { action: 'add', items: 'memory-2' }), 422, 'items', 'items not a list')
    await refused(act('space-2', { action: 'add', items: Array(51).fill('memory-2') }), 422, 'items', 'over 50')
    await refused(act('space-2', { action: 'add', items: ['memory-2', 'memory-999'] }), 404, 'not_found', 'no such thing')
    await refused(act('space-2', { action: 'add', items: ['space-1'] }), 404, 'not_found', 'a space is no thing')
    await refused(act('space-3', { action: 'add', items: ['memory-2'] }), 409, 'changed', 'an archived space')
    await refused(act('memory-2', { action: 'add', items: ['person-3'] }), 422, 'action', 'a memory takes no add')

    const placed = await act('memory-2', { action: 'spaces', before: ['space-2'], items: ['space-1'], thread_id: id })
    assert.deepEqual(placed.body, {
      changed: [{ kind: 'memory', id: 'memory-2' }, { kind: 'space', id: 'space-1' }, { kind: 'space', id: 'space-2' }],
      line: 'You changed which spaces a memory is in.',
    }, 'into Health, out of Moving house')
    const lone = await act('person-3', { action: 'spaces', before: ['space-2'], items: [], thread_id: id })
    assert.equal(lone.body.line, 'You took Maya Ellison out of Moving house.')
    const into = await act('person-3', { action: 'spaces', before: [], items: ['space-1'], thread_id: id })
    assert.equal(into.body.line, 'You added Maya Ellison to Health.')
    await refused(act('person-3', { action: 'spaces', items: [] }), 422, 'before', 'missing original set')
    await refused(act('person-3', { action: 'spaces', before: [], items: [] }), 409, 'changed', 'stale set')
    await refused(act('person-3', { action: 'spaces', before: ['space-1'], items: ['space-1'] }), 409, 'unchanged', 'as it is')
    await refused(act('person-3', { action: 'spaces', before: ['space-1'], items: ['space-3'] }), 409, 'changed', 'into an archived space')
    await refused(act('person-3', { action: 'spaces', before: ['space-1'], items: ['space-99'] }), 409, 'changed', 'no such space')
    await refused(act('person-3', { action: 'spaces', items: ['Health'] }), 422, 'items', 'not a space id')
    await refused(act('person-3', { action: 'spaces' }), 422, 'items', 'no items')
    await refused(act('space-1', { action: 'spaces', items: [] }), 422, 'action', 'a space takes no spaces')
    assert.equal((await act('space-3', { action: 'restore' })).status, 200)
    assert.equal((await act('memory-9', { action: 'spaces', before: [], items: ['space-3'] })).status, 200)
    assert.equal((await act('space-3', { action: 'archive' })).status, 200)
    assert.equal((await act('memory-9', { action: 'spaces', before: ['space-3'], items: ['space-3', 'space-1'] })).status, 200, 'kept in an archived space named')
  })

  await check("Knowledge: a file's text for the page, and its bytes to be saved", async () => {
    const whole = await get('/v0/apps/knowledge/items/file-lease/text')
    assert.equal(whole.status, 200)
    keys(whole.body, ['text', 'cut'], 'text')
    assert.equal(whole.body.cut, false)
    assert.ok(whole.body.text.startsWith('Lease summary'))
    const head = (await get('/v0/apps/knowledge/items/file-lease/text?limit=600')).body
    assert.equal(head.cut, true)
    assert.ok(head.text.length <= 600 && whole.body.text.startsWith(head.text), 'its first characters')
    assert.ok(/\s/.test(whole.body.text[head.text.length]), 'cut at a word')
    await refused(get('/v0/apps/knowledge/items/file-lease/text?limit=0'), 422, 'limit', 'limit from 1')
    await refused(get('/v0/apps/knowledge/items/file-lease/text?limit=x'), 422, 'limit', 'limit a number')
    await refused(get('/v0/apps/knowledge/items/file-lease/text?limit=10000000'), 422, 'limit', 'limit of at most 7 digits')
    assert.equal((await get('/v0/apps/knowledge/items/file-lease/text?limit=9999999')).body.cut, false, 'a 7-digit limit')
    await refused(get('/v0/apps/knowledge/items/file-guide/text'), 409, 'being_read', 'being read')
    await refused(get('/v0/apps/knowledge/items/memory-1/text'), 404, 'not_found', 'not a file')
    const original = await fetch(`${base}/v0/apps/knowledge/items/file-lease/original`)
    assert.equal(original.status, 200)
    assert.equal(original.headers.get('content-type'), 'application/octet-stream')
    assert.equal(original.headers.get('x-content-type-options'), 'nosniff')
    assert.equal(original.headers.get('content-disposition'), `attachment; filename="Lease_2026.pdf"; filename*=UTF-8''Lease%202026.pdf`)
    await refused(get('/v0/apps/knowledge/items/person-1/original'), 404, 'not_found', 'not a file')
  })

  await check('POST /__reset: the stand-in as it starts', async () => {
    const id = await chat('show me my latest email')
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
    assert.equal((await get('/v0/apps/knowledge/items/memory-6')).status, 200, 'the memory erased before is back')
    const memory = (await get('/v0/apps/knowledge/items/memory-4')).body
    assert.equal(memory.title, "You'd like to be moved out before the end of February.", 'and the one corrected, as it was')
    const files = (await get('/v0/apps/knowledge/items?q=Boiler')).body.rows
    assert.deepEqual(files, [], 'the files added before are gone')
    const spaces = (await get('/v0/apps/knowledge/items?tab=spaces')).body.rows
    assert.deepEqual(spaces.map((row) => row.title), ['Health', 'Moving house', 'Old flat'], 'the spaces as they were')
    const drafts = (await get('/v0/apps/mail/items?tab=drafts')).body.rows
    assert.deepEqual(drafts.map((row) => row.ref.id), ['draft-3', 'draft-2', 'draft-1'], 'the drafts as they were')
    const week = (await get('/v0/apps/reminders/items?tab=week')).body.rows
    assert.ok(week.some((r) => r.text === 'Book the train to Lisbon' && r.time === null), 'the reminder edited before, as it was')
    const later = (await get('/v0/apps/reminders/items?tab=later')).body.rows
    assert.ok(later.some((r) => r.text === 'Renew the car insurance'), 'and the one deleted, back')
  })

  await check("Mail: a send Gmail was marked to confirm and did not carries the note for the person", async () => {
    const id = await chat()
    const shown = async () => {
      const { to, subject, body } = (await get('/v0/apps/mail/items/draft-1')).body
      return { to, subject, body }
    }
    const act = (body) => post('/v0/apps/mail/items/draft-1/act', body)
    await act({ action: 'edit', fields: { ...(await shown()), subject: 'Boiler, Gmail asks, quiet' } })
    assert.equal((await get('/v0/apps/mail/items/draft-1')).body.confirms, true, 'marked to ask')
    const sent = await act({ action: 'send', fields: await shown(), thread_id: id })
    assert.deepEqual(sent.body, {
      changed: [{ kind: 'draft', id: 'draft-1' }],
      line: 'You sent the email to landlord@example.com.',
      note: "Sent. Gmail didn't ask to confirm this time, so Splash will ask you itself before the next send.",
    })
    const turn = (await get(`/v0/threads/${id}`)).body.turns.at(-1)
    assert.ok(!JSON.stringify(turn).includes("didn't ask"), 'the note is not written into the chat')
  })

  console.log(`\nAll ${checks} checks passed.`)
  process.exit(0)
} catch (error) {
  console.error(`\nFAILED after ${checks} checks:`)
  console.error(error)
  process.exit(1)
}
