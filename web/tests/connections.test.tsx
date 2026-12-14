import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { AppList, type ListFeed } from '../src/components/AppList'
import { MailNoticeBlock } from '../src/components/MailConnect'
import { ActionsLine } from '../src/components/MailDrafts'
import { ConnectionRow } from '../src/components/Settings'
import { ApiError } from '../src/core/api'
import { allowLabel, connectionLine, mailNotice, refusedNotConnected, SAME_ACCOUNT } from '../src/core/connections'
import { refusedSend, SEND_SIGN_IN_LINE } from '../src/core/mail'
import type { Connection } from '../src/core/types'

const noop = () => {}

const gmail = (changes: Partial<Connection> = {}): Connection => ({
  name: 'gmail',
  service: 'Gmail',
  state: 'connected',
  ...changes,
})

const row = (connection: Connection) =>
  renderToStaticMarkup(
    <ConnectionRow
      connection={connection}
      onSignIn={noop}
      onAgain={noop}
      onCancel={noop}
      onSignOut={async () => {}}
    />,
  )

/** The words of each button the markup holds, in order. */
const buttons = (html: string) => [...html.matchAll(/<button[^>]*>(.*?)<\/button>/g)].map((m) => m[1])

describe("a connection's row", () => {
  it('says what a narrower sign-in can not do yet, and offers to allow it', () => {
    const narrow = gmail({ lacks: 'send email', allow: 'sending' })
    expect(connectionLine(narrow)).toBe("Connected · can't send email yet")
    expect(allowLabel(narrow)).toBe('Allow sending')
    const html = row(narrow)
    expect(html).toContain('aria-label="Gmail"')
    expect(html).toContain('Connected · can&#x27;t send email yet')
    expect(html).toContain(SAME_ACCOUNT)
    expect(buttons(html)).toEqual(['Allow sending', 'Sign out'])
    expect(html).not.toContain('Restart Splash')
  })

  it('is plainly connected when its sign-in lacks nothing', () => {
    const html = row(gmail())
    expect(connectionLine(gmail())).toBe('Connected')
    expect(allowLabel(gmail())).toBeNull()
    expect(html).not.toContain(SAME_ACCOUNT)
    expect(buttons(html)).toEqual(['Sign out'])
  })

  it('while it signs in, says how long it waits, and can open the page again or cancel', () => {
    const signing = gmail({ state: 'signing_in', wait_seconds: 300 })
    const html = row(signing)
    expect(html).toContain('Waiting for the browser… up to 5 minutes.')
    expect(buttons(html)).toEqual(['Open the sign-in page again', 'Cancel'])
    expect(connectionLine({ ...signing, wait_seconds: 60 })).toBe('Waiting for the browser… up to 1 minute.')
    expect(connectionLine({ ...signing, wait_seconds: undefined })).toBe('Waiting for the browser…')
  })

  it('says the line of a sign-in that ended unfinished, in the state it went back to', () => {
    const html = row(gmail({ state: 'signed_out', note: "The sign-in wasn't finished." }))
    expect(html).toContain('Signed out')
    expect(html).toContain('role="status"')
    expect(html).toContain('The sign-in wasn&#x27;t finished.')
    expect(buttons(html)).toEqual(['Sign in'])
  })

  it('gives the first sign-in as a one-time Terminal step', () => {
    const html = row(gmail({ state: 'needs_setup' }))
    expect(html).toContain('One-time setup in Terminal:')
    expect(html).toContain('uv run connections login gmail')
    expect(buttons(html)).toEqual([])
  })
})

describe('a send refused for the sign-in', () => {
  it('ends its line with the way to allow sending in Settings', () => {
    expect(refusedSend('sign_in')).toEqual({ done: false, line: SEND_SIGN_IN_LINE, close: true })
    const html = renderToStaticMarkup(<ActionsLine line={SEND_SIGN_IN_LINE} />)
    expect(html).toContain(SEND_SIGN_IN_LINE.replaceAll("'", '&#x27;'))
    expect(buttons(html)).toEqual(['Allow sending in Settings'])
    expect(html).toContain('underline')
  })

  it('has no link after any other line', () => {
    const other = refusedSend('not_sent')
    expect(other.done).toBe(false)
    const line = other.done ? '' : (other.line ?? '')
    expect(buttons(renderToStaticMarkup(<ActionsLine line={line} />))).toEqual([])
  })
})

describe('Mail while Gmail is not connected', () => {
  it('tells a refused list from an empty one', () => {
    expect(refusedNotConnected(new ApiError(409, 'refused', 'not_connected'))).toBe(true)
    expect(refusedNotConnected(new ApiError(409, 'refused', 'busy'))).toBe(false)
    expect(refusedNotConnected(new ApiError(502, 'failed', 'unreachable'))).toBe(false)
    expect(refusedNotConnected(null)).toBe(false)
  })

  it('says why by where the connection stands, each with its way on', () => {
    expect(mailNotice(gmail({ state: 'needs_setup' }))).toEqual({ line: "Gmail isn't connected.", action: 'Connect Gmail' })
    expect(mailNotice(undefined)).toEqual({ line: "Gmail isn't connected.", action: 'Connect Gmail' })
    expect(mailNotice(gmail({ state: 'signed_out' }))).toEqual({ line: "You're signed out of Gmail.", action: 'Sign in' })
    expect(mailNotice(gmail({ state: 'signing_in' }))).toEqual({ line: 'Finishing the Gmail sign-in…', action: null })
  })

  it('draws the notice in place of the rows, the tabs (Drafts too) still there', () => {
    const feed: ListFeed = { batch: null, ready: true, loaded: null, onMore: noop, onSeen: noop, asking: null }
    const html = renderToStaticMarkup(
      <AppList
        app="mail"
        name="all"
        tabs={[
          { id: 'all', label: 'All' },
          { id: 'drafts', label: 'Drafts' },
        ]}
        chosen="all"
        rows={[]}
        more={false}
        failure={null}
        feed={feed}
        onTab={noop}
        empty="No emails here."
        notice={<MailNoticeBlock notice={mailNotice(gmail({ state: 'signed_out' }))} onAction={noop} />}
      >
        {null}
      </AppList>,
    )
    expect(html).toContain('You&#x27;re signed out of Gmail.')
    expect(html).not.toContain('No emails here.')
    expect(buttons(html)).toEqual(['All', 'Drafts', 'Sign in'])
    const finishing = renderToStaticMarkup(
      <MailNoticeBlock notice={mailNotice(gmail({ state: 'signing_in' }))} onAction={noop} />,
    )
    expect(finishing).toContain('Finishing the Gmail sign-in…')
    expect(buttons(finishing)).toEqual([])
  })
})
