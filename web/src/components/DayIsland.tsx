import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../core/api'
import { appName, fitsContent } from '../core/apps'
import type { Finding, Morning, MorningAction } from '../core/day'
import { appendExchange, keepUpdate, priorReport, recoverReport, type Exchange, type KeepUpdate } from '../core/findingChat'
import { NEW_CHAT } from '../core/looks'
import type { Screen } from '../core/types'
import { useLook, useServices } from '../services'
import { useIsland } from '../theme/island'
import { handFocusTo } from '../theme/panel'
import { DrawerIsland } from './AppsMenu'
import { DRAWER, useDrawer } from './useDrawer'
import { ChatApp } from './ChatApp'
import { FindingSources } from './FindingSources'
import { CloseIcon, SendIcon } from './Icons'
import { Island, IslandScroll } from './Island'
import { useIslandDismiss } from './islandDismiss'
import { MESSAGE_FIELD_ID } from './Composer'
import { Splash } from './Splash'
import { DayControls, useDayIsland, dayPrompt, seen, promptKey, rememberPrompt, type DayPanelState, type DayReceipt } from './dayNotices'

type Change = (action: MorningAction, recover?: (current?: Morning | null) => boolean) => void

const plain = 'min-h-11 cursor-pointer rounded-full px-2 text-row font-semibold hover:text-ink-muted disabled:cursor-default'
const primary = 'min-h-11 cursor-pointer rounded-full bg-ink px-4 text-row font-semibold text-paper disabled:opacity-50'

function useNotice({ morning, receipt, change, suspended, disabled, onView }: {
  onView: (request: { id: string; revision: number }) => void
  morning?: Morning | null; receipt: DayReceipt | null; change: Change; suspended: boolean; disabled: boolean
}) {
  const key = morning ? promptKey(morning) : ''
  const [visited, setVisited] = useState<string | null>(() => key && seen(key) ? 'spent' : null)
  const [finished, setFinished] = useState<DayReceipt | null>(null)
  const offer = morning && dayPrompt(morning)
  const note = morning && receipt && receipt.revision === morning.revision && receipt !== finished &&
    (!receipt.undo || morning.ideas.some(i => i.id === receipt.undo && i.scheduled_at)) ? receipt : null
  const stamp = morning && offer && morning.at + '/' + offer.id
  const show = !!stamp && !suspended && !disabled && !note
  // Once seen, an interrupted prompt never queues up behind a newer task.
  if (visited && visited !== 'spent' && (!show || stamp !== visited)) setVisited('spent')

  useEffect(() => {
    if (!show || !stamp || visited) return
    rememberPrompt(key)
    // oxlint-disable-next-line react/set-state-in-effect -- count only an offer actually delivered
    setVisited(stamp)
  }, [show, stamp, key, visited])
  useEffect(() => {
    if (!note || suspended) return
    const timer = window.setTimeout(() => setFinished(note), note.undo || note.undoProject ? 12_000 : 5_000)
    return () => window.clearTimeout(timer)
  }, [note, suspended])

  // Only the visible prompt takes the suggestion's place. A spent or
  // suppressed nudge must never remove a card on a later visit.
  if (!morning || suspended || (!note && (!show || !offer || visited === 'spent'))) return {}
  return {
    dismissNotice: () => {
      if (note) setFinished(note)
      else setVisited('spent')
    },
    offeredId: morning.practical && !note ? offer?.id : undefined,
    notice: (
      <div className="flex min-h-11 flex-wrap items-center justify-center gap-x-3 gap-y-1 px-4 py-1.5">
        <span role="status" className="text-row font-medium">
          {note ? note.message : (morning.minutes_free ?? 0) > 120
            ? 'Have ' + offer?.minutes + ' minutes for ' + offer?.title.toLowerCase() + '?'
            : morning.minutes_free + ' minutes open. Try ' + offer?.title.toLowerCase() + '?'}
        </span>
        {note?.undoProject ? (
          <button type="button" className={primary} disabled={disabled}
            onClick={() => change({ action: 'project', key: note.undoProject!, done: false })}>Undo</button>
        ) : note ? note.undo && (
          <button type="button" className={primary} disabled={disabled}
            onClick={() => change({ action: 'remove', idea_id: note.undo! })}>Undo</button>
        ) : (
          <div className="flex flex-wrap items-center justify-center gap-1">
            {offer && morning.continuity && offer.id !== 'bridge'
              ? <button type="button" className={primary} onClick={() => onView({ id: offer.id, revision: morning.revision })}>View</button>
              : <button type="button" className={primary} onClick={() => change('start')}>Start</button>}
            <button type="button" className={plain} onClick={() => change('later')}>Later</button>
            <button type="button" className={plain} onClick={() => change('quiet')}>Quiet today</button>
          </div>
        )}
      </div>
    ),
  }
}

/** A card keeps its selection in Today and renders into the same slot as
 * invitations and questions. No copy of the evidence lives in the Island.
 * A refresh that withdraws the selection also unmounts the whole panel. */
export function DayPanel({ title, label, close, back, children }: {
  title: string; label: DayPanelState['label']; close: () => void; back?: () => void; children: ReactNode
}) {
  const { panelSlot, showPanel, setPanel, panelActive } = useDayIsland()
  const standalone = useRef<HTMLElement>(null)
  const source = useRef<Element | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  // Keep the current selection's close action without registering a new
  // panel (or moving focus) on every refresh.
  const latestClose = useRef(close)
  useLayoutEffect(() => { latestClose.current = close }, [close])

  useLayoutEffect(() => {
    source.current = document.activeElement
    showPanel?.()
    setPanel?.({ label, close: () => latestClose.current() })
    return () => setPanel?.(null)
  }, [label, setPanel, showPanel])

  useLayoutEffect(() => {
    const panel = box.current
    return () => {
      // A tab, a different card, or a full app can already own focus.
      if (panel?.contains(document.activeElement) && source.current instanceof HTMLElement) {
        source.current.focus({ preventScroll: true })
      }
    }
  }, [panelSlot])

  useLayoutEffect(() => {
    if (panelActive) heading.current?.focus({ preventScroll: true })
  }, [panelActive, panelSlot])

  function dismiss() {
    if (back) return back()
    if (!setPanel) return close()
    // A closing Island is inert. Give focus back before the fold starts.
    if (source.current instanceof HTMLElement) source.current.focus({ preventScroll: true })
    setPanel({ label, close, closing: true })
  }

  const panel = (
    <div ref={box} className="flex min-h-0 flex-col wrap-anywhere"
      onKeyDown={event => {
        if (event.key === 'Escape' && !event.defaultPrevented && !event.nativeEvent.isComposing) {
          event.stopPropagation()
          dismiss()
        }
      }}>
      <div className="flex shrink-0 items-start gap-3 px-5 pt-4 pb-2 @min-[26rem]:px-6 @min-[26rem]:pt-5">
        <h2 tabIndex={-1} ref={heading} className="focus:outline-none max-h-[20dvh] min-w-0 flex-1 overflow-y-auto overscroll-contain text-balance font-display text-panel-title">{title}</h2>
        <button type="button" aria-label={label === 'Details' ? 'Close details' : 'Close time picker'}
          className="-me-2 -mt-2 grid size-11 shrink-0 cursor-pointer place-items-center rounded-full hover:bg-tint" onClick={dismiss}>
          <CloseIcon />
        </button>
      </div>
      <IslandScroll className="overscroll-contain">
        <div className="grid min-w-0 gap-4 px-5 pb-4 text-message text-pretty @min-[26rem]:px-6 @min-[26rem]:pb-5">
          {children}
        </div>
      </IslandScroll>
    </div>
  )
  if (setPanel) return panelSlot && createPortal(panel, panelSlot)
  return <Island ref={standalone} label={label} phase="open" folded={false} unfolding={false} fits>{panel}</Island>
}

const findingKey = (finding: Finding, revision: number) =>
  JSON.stringify([finding.id, finding.version, finding.record ? revision : null])
export function FindingChatLog({ turns, record, corrected }: { turns: Exchange[]; record?: Finding['record']; corrected?: boolean }) {
  return (
    <div role="log" aria-label="Questions about this finding">
      {turns.map(({ question, answer, sources, update }, index) =>
        <div key={index} className="mt-3 grid gap-2">
          <p className="ms-auto w-fit rounded-row bg-tint px-3 py-2 whitespace-pre-wrap">{question}</p>
          {update ? <>
            <div>
              <p className="text-meta font-semibold text-ink-muted">Your latest chat update</p>
              <blockquote className="whitespace-pre-wrap">“{update}”</blockquote>
            </div>
            <details>
              <summary className="w-fit cursor-pointer py-2 font-semibold hover:text-ink-muted">
                {corrected ? 'Kept update' : record === 'question' ? 'Earlier question' : 'Saved note'}
              </summary>
              <p className="whitespace-pre-wrap">{answer}</p>
              <FindingSources sources={sources} />
            </details>
          </> : <>
            <p className="whitespace-pre-wrap">{answer}</p>
            <FindingSources sources={sources} />
          </>}
        </div>)}
    </div>
  )
}

export function KeepReport({ turns, finding, disabled, change }: {
  turns: Exchange[]; finding: Finding; disabled: boolean; change: (action: KeepUpdate) => void
}) {
  const hint = useId()
  const action = keepUpdate(finding, turns)
  if (!action) return null
  const combined = turns.at(-1)?.reviewed_text
  const { correction, linked_idea: title } = finding
  const consequence = [
    correction && 'Replaces your previous update.',
    title && (correction ? 'Keeps “' + title + '” paused.' : 'Pauses “' + title + '”.'),
  ].filter(Boolean).join(' ')
  return (
    <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
      {(combined || consequence) && <div id={hint} className="min-w-0 flex-[1_1_12rem]">
        {combined && <blockquote className="whitespace-pre-wrap">“{action.update_text}”</blockquote>}
        {consequence && <p className="text-meta text-ink-muted">{consequence}</p>}
      </div>}
      <button type="button" className={primary} disabled={disabled} aria-describedby={combined || consequence ? hint : undefined}
        onClick={() => change(action)}>Keep for this task</button>
    </div>
  )
}

/** Mounted under its evidence version. An unavailable or revised source drops both the visible answer
 * and any in-flight completion. Opening an app merely hides the same input. */
function FindingChat({ finding, morning, close, disabled, active, change }: {
  finding: Finding; morning: Morning; close: () => void; disabled: boolean; active: boolean; change: Change
}) {
  const { api } = useServices()
  const client = useQueryClient()
  const [draft, setDraft] = useState('')
  const [turns, setTurns] = useState<Exchange[]>([])
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const field = useRef<HTMLTextAreaElement>(null)
  const feed = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (active) field.current?.focus({ preventScroll: true })
  }, [active])
  useEffect(() => {
    if (feed.current) feed.current.scrollTop = feed.current.scrollHeight
  }, [turns, pending])

  const timing = finding.logistics?.question
  const gap = finding.comparison && finding.initiative?.question
  const score = gap && draft.trim().match(/^(?:I (?:got|scored) )?(\d{1,5})\s*(?:\/|out of)\s*([1-9]\d{0,4})[.!]?$/i)
  const reply = { finding_id: finding.id, version: finding.version }
  function keep(action: KeepUpdate) {
    // A new version closes this conversation. On a recoverable failure put
    // the original words back in the composer and discard the old token.
    change(action, current => {
      const text = recoverReport(action, morning.revision, current)
      if (!text || !field.current) return false
      setTurns(turns.slice(0, -1))
      setDraft(text)
      setError('I couldn’t confirm the update. Send it again to check before keeping it.')
      field.current.focus({ preventScroll: true })
      return true
    })
  }
  async function send() {
    const question = draft.trim()
    if (!active || pending || disabled || !question) return
    // Clicking Send would leave focus on a button that is about to be
    // disabled. Keep follow-up typing and Escape inside this Island.
    field.current?.focus({ preventScroll: true })
    if (timing) {
      const stamp = question.match(/^(?:today\s+)?(?:at\s+)?(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*(am|pm)(?:\s+today)?[.!]?$/i)
      if (stamp) {
        const hour = Number(stamp[1]) % 12 + (stamp[3].toLowerCase() === 'pm' ? 12 : 0)
        change({ action: 'ready_at', ...reply, time: String(hour).padStart(2, '0') + ':' + (stamp[2] ?? '00') })
        return
      }
    }
    if (score) {
      if (Number(score[1]) > Number(score[2])) {
        setError('The score is higher than the total. Check both numbers.')
        return
      }
      change({ action: 'answer_gap', ...reply, score: score[1] + '/' + score[2] })
      return
    }
    if (gap && /^(not yet|no|skip|pass)[.!]?$/i.test(question)) {
      change({ action: 'skip_gap', ...reply })
      return
    }
    setPending(true)
    setError('')
    try {
      const response = await api.askFinding(morning.revision, finding.id, finding.version, question,
        priorReport(finding.record, turns))
      setTurns(previous => appendExchange(previous, finding.record, question, response))
      setDraft('')
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 409) {
        setTurns([])
        setError('The day changed. Check the latest brief before asking again.')
        await client.invalidateQueries({ queryKey: ['day', 0] })
      } else setError('I couldn’t check this finding. Your question is still here.')
    } finally {
      setPending(false)
    }
  }

  return (
    <div className="flex min-h-0 w-measure max-w-full flex-col px-4 py-3 wrap-anywhere">
      <div className="flex shrink-0 items-center justify-between gap-2">
        <h2 className="font-display text-title">Ask Splash</h2>
        <button className={plain} type="button" aria-label="Close question" onClick={close}><CloseIcon /></button>
      </div>
      {gap && <div className="flex shrink-0 items-baseline justify-between gap-2 text-row">
          <p className="font-semibold">{gap}</p>
          <button className={plain + ' shrink-0'} type="button" disabled={pending || disabled}
            onClick={() => change({ action: 'skip_gap', ...reply })}>Not yet</button>
      </div>}
      {timing && <p className="font-semibold">{timing}</p>}
      <div ref={feed} className="max-h-[26dvh] min-h-0 overflow-y-auto overscroll-contain text-row">
        {timing ? <p className="text-meta text-ink-muted">Reply with a time today, such as 11:30 AM, to recheck both options.</p>
          : gap ? turns.length === 0 && <p className="text-meta text-ink-muted">Reply with a score like 7/10 to use it in this comparison, or ask a question.</p>
          : <p className="text-ink-muted">{finding.summary}</p>}
        <FindingChatLog turns={turns} record={finding.record} corrected={!!finding.correction} />
        {!pending && !error && !draft.trim() && <KeepReport turns={turns} finding={finding} disabled={!active || disabled} change={keep} />}
        {pending && <p role="status">Checking…</p>}
        {error && <p role="alert">{error}</p>}
      </div>
      <form className="mt-3 flex shrink-0 items-center gap-2 rounded-panel bg-tint p-1.5 ps-3"
        onSubmit={e => { e.preventDefault(); void send() }}>
        <textarea id={active ? 'day-question' : undefined} ref={field} rows={1} maxLength={500} aria-label="Ask about this finding"
          placeholder={gap || timing ? 'Reply or ask Splash…' : finding.record ? 'Ask about the note or share an update…' : finding.practice ? 'Tell me how it went or ask a question…' : 'Ask about this finding…'} value={draft} readOnly={pending || disabled}
          className="max-h-24 min-w-0 flex-1 resize-none text-message field-sizing-content placeholder:text-ink-muted"
          onChange={e => setDraft(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              void send()
            }
          }} />
        <button type="submit" className={primary} aria-label="Send question"
          disabled={disabled || pending || !draft.trim()}><SendIcon /></button>
      </form>
    </div>
  )
}

const TODAY_PANEL = { app: 'today' } as const

export function DayIsland({ morning, receipt, disabled, unavailable, change, children, screenRef, planner }: {
  planner?: ReactNode
  screenRef?: RefObject<(() => Screen | null) | null>
  morning?: Morning | null; receipt: DayReceipt | null; disabled: boolean; unavailable?: boolean
  change: Change; children: ReactNode
}) {
  const look = useLook(NEW_CHAT)
  const drawer = useDrawer()
  const home = useRef<HTMLElement>(null)
  const screen = useRef<(() => Screen | null) | null>(null)
  const opener = useRef<HTMLElement | null>(null)
  const returning = useRef(false)
  const [busy, setBusy] = useState(false)
  const [viewRequest, setViewRequest] = useState<{ id: string; revision: number }>()
  const [dockSlot, setDockSlot] = useState<HTMLDivElement | null>(null)
  const [panelSlot, setPanelSlot] = useState<HTMLDivElement | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [panel, setPanel] = useState<DayPanelState | null>(null)
  const showPanel = useCallback(() => {
    setSelected(null)
    setPanel(current => current?.closing ? { ...current, closing: false } : current)
  }, [])
  const [opened, setOpened] = useState<string[]>([])
  const topic = morning?.findings?.find(f => findingKey(f, morning.revision) === selected)
  const { notice, offeredId, dismissNotice } = useNotice({
    morning, receipt, change, disabled, onView: setViewRequest,
    suspended: busy || !!topic || !!panel || drawer.open || !!look || !!unavailable,
  })

  // One surface grows from Splash. Changing between the day and an app uses
  // the same fold as switching apps. A day panel stays mounted under the app.
  const day = !unavailable && !panel?.closing && (topic || panel || notice)
  const { island, phase, shown, folded, unfolding } = useIsland(look ?? (drawer.open ? DRAWER : day ? TODAY_PANEL : null), home)
  const away = phase !== 'closed'
  const app = !away || shown?.app === 'today' ? null : shown
  const covered = !!look || !!app || drawer.open || !!unavailable
  const active = !covered && phase === 'open'

  // Only an explicit close waits for the fade. Revoked evidence and changed
  // selections unmount immediately, as they do without an animation.
  const finished = panel?.closing && (!away || covered)
  if (finished && selected) setSelected(null)
  useLayoutEffect(() => {
    if (finished) panel.close()
  }, [finished, panel])
  const ask = (finding: Finding, trigger?: HTMLElement) => {
    if (!morning) return
    opener.current = trigger ?? (document.activeElement instanceof HTMLElement ? document.activeElement : null)
    const key = findingKey(finding, morning.revision)
    if (!finding.record) setOpened(keys => keys.includes(key) ? keys : [...keys, key])
    setSelected(key)
  }
  const close = () => {
    returning.current = true
    showPanel()
  }
  // ChatApp owns the listener while it covers Today. An outside press folds
  // the whole day panel. Escape backs out one level inside a question or edit.
  useIslandDismiss(island, covered ? 'closed' : phase, focus => {
    if (focus && topic) return close()
    if (panel) setPanel({ ...panel, closing: true })
    else if (topic) setSelected(null)
    else {
      dismissNotice?.()
      if (focus) handFocusTo(focus)
    }
  })
  // A second Escape can arrive before the next animation frame. Restore the
  // trigger once the panel is visible, even if the hidden chat still has focus.
  useLayoutEffect(() => {
    if (selected || !returning.current) return
    returning.current = false
    const trigger = opener.current
    opener.current = null
    if (trigger?.isConnected) trigger.focus({ preventScroll: true })
  }, [selected])

  return (
    <DayControls.Provider value={{
      ask, recordChatOpen: !!topic?.record, setBusy, offeredId, viewRequest, dockSlot, panelSlot, showPanel,
      setPanel, panelActive: active && !topic,
      contextOpen: !covered && !panel?.closing && !!(topic || panel), topic,
    }}>
      {(morning?.practical || planner) && <div ref={setDockSlot} inert={covered} hidden={covered}
        className="absolute end-(--spacing-side) top-4 z-15 flex items-center wide:end-1 wide:top-0">{planner}</div>}
      <Splash ref={home} away={away} working={false} fieldId={MESSAGE_FIELD_ID} />
      {(away || opened.length > 0) && (
        <div data-day-overlay="" className="pointer-events-none absolute inset-0 z-20" hidden={!away}>
          <Island ref={island} phase={phase} unfolding={unfolding} folded={folded}
            drawer={app?.app === 'drawer' || (!!app && drawer.open && phase === 'open')}
            label={app?.app === 'drawer' ? 'Apps' : app ? appName(app.app) : topic ? 'Ask Splash' : panel?.label ?? 'Today'}
            fits={!app || fitsContent(app.app)} day={!app}>
            {app?.app === 'drawer' && <DrawerIsland island={island} phase={phase} />}
            {app && app.app !== 'drawer' && <ChatApp place={NEW_CHAT} threadId={null} look={app} island={island}
              phase={phase} screenRef={screenRef ?? screen} />}
            {!app && notice}
            <div ref={setPanelSlot} hidden={!!app || !!topic || unavailable} className="flex min-h-0 flex-col" />
            {morning?.findings?.map(finding => {
              const key = findingKey(finding, morning.revision)
              // Closing a record ends that conversation. Never replay a report
              // from a stale day or from another version of the evidence.
              if (finding.record ? key !== selected || unavailable : !opened.includes(key)) return null
              return <div key={key} hidden={!!app || key !== selected || unavailable} className="flex min-h-0 flex-col">
                <FindingChat finding={finding} morning={morning} change={change} active={key === selected && active}
                  disabled={disabled} close={close} />
              </div>
            })}
          </Island>
        </div>
      )}
      {children}
    </DayControls.Provider>
  )
}
