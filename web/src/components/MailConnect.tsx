import { useEffect, useRef } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { mailNotice, type MailNotice } from '../core/connections'
import { QUIET } from '../core/hand'
import { connectionsQuery, gmailConnected, useServices } from '../services'
import { openSettings } from './settingsDoor'

/**
 * In place of Mail's list while Gmail isn't connected: why, by where Gmail's connection
 * stands (`mailNotice`), and the button that opens Settings on Connections. Once Gmail is
 * connected (signed in here or in Settings), Mail's lists are read again.
 */
export function MailConnect() {
  const { api } = useServices()
  const queryClient = useQueryClient()
  const { data: connections } = useQuery(connectionsQuery(api))
  const gmail = connections?.find((connection) => connection.name === 'gmail')
  const state = gmail?.state
  const was = useRef(state)
  useEffect(() => {
    if (state === 'connected' && was.current !== undefined && was.current !== 'connected') {
      void gmailConnected(queryClient)
    }
    was.current = state
  }, [state, queryClient])
  const personal = typeof window !== 'undefined' && 'splashDesktop' in window && window.splashDesktop === true
  const notice = personal && connections && !gmail
    ? { line: 'No inbox is connected. You can still write and save drafts on this Mac.', action: null }
    : mailNotice(gmail)
  return <MailNoticeBlock notice={notice} onAction={() => openSettings('connections')} />
}

/** The notice as it is drawn: its line, and its one button when it has one. */
export function MailNoticeBlock({ notice, onAction }: { notice: MailNotice; onAction: () => void }) {
  return (
    <div className="flex flex-col items-start gap-3 border-t border-rule px-5 py-4 @max-[32rem]:px-3.5">
      <p role="status" className="text-message text-ink-muted">
        {notice.line}
      </p>
      {notice.action && (
        <button type="button" onClick={onAction} className={QUIET}>
          {notice.action}
        </button>
      )}
    </div>
  )
}
