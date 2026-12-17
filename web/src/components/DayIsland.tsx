import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../core/api'
import { appName, fitsContent } from '../core/apps'
import type { Finding, Morning, MorningAction } from '../core/day'
import { appendExchange, keepUpdate, priorReport, recoverReport, type Exchange, type KeepUpdate } from '../core/findingChat'
import type { Screen } from '../core/types'
import { useServices } from '../services'
import { useIsland } from '../theme/island'
import { ChatApp } from './ChatApp'
import { FindingSources } from './FindingSources'
import { CloseIcon, SendIcon } from './Icons'
import { Island, IslandScroll } from './Island'
import { Splash } from './Splash'
import { DayControls, useDayIsland, TODAY_PLACE, dayPrompt, seen, promptKey, rememberPrompt, type DayReceipt } from './dayNotices'

type Change = (action: MorningAction, recover?: (current?: Morning | null) => boolean) => void

const plain = 'min-h-11 cursor-pointer rounded-full px-2 text-row font-semibold hover:text-ink-muted disabled:cursor-default'
const primary = 'min-h-11 cursor-pointer rounded-full bg-ink px-4 text-row font-semibold text-paper disabled:opacity-50'

function Notices({ morning, receipt, change, suspended, disabled, onOffer, onView }: {
  onView: (id: string) => void
  onOffer: (id?: string) => void
  morning: Morning; receipt: DayReceipt | null; change: Change; suspended: boolean; disabled: boolean
}) {
  const key = promptKey(morning)
  const [visited, setVisited] = useState<string | null>(() => seen(key) ? 'spent' : null)
  const [finished, setFinished] = useState<DayReceipt | null>(null)
  const offer = dayPrompt(morning)
  const note = receipt && receipt.revision === morning.revision && receipt !== finished &&
    (!receipt.undo || morning.ideas.some(i => i.id === receipt.undo && i.scheduled_at)) ? receipt : null
  const stamp = offer && morning.at + '/' + offer.id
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
    const timer = window.setTimeout(() => setFinished(note), note.undo ? 12_000 : 5_000)
    return () => window.clearTimeout(timer)
  }, [note, suspended])

  // Only the visible prompt takes the suggestion's place. A spent or
  // suppressed nudge must never remove a card on a later visit.
  const visibleId = morning.practical && show && visited !== 'spent' ? offer?.id : undefined
  useLayoutEffect(() => {
    if (!visibleId) return
    onOffer(visibleId)
    return () => onOffer(undefined)
  }, [visibleId, onOffer])
  if (suspended || (!note && (!show || !offer || visited === 'spent'))) return null
  return (
    <Compact label="Today">
      <div className="flex min-h-11 flex-wrap items-center justify-center gap-x-3 gap-y-1 px-4 py-1.5">
        <span role="status" className="text-row font-medium">
          {note ? note.message : (morning.minutes_free ?? 0) > 120
            ? 'Have ' + offer?.minutes + ' minutes for ' + offer?.title.toLowerCase() + '?'
            : morning.minutes_free + ' minutes open. Try ' + offer?.title.toLowerCase() + '?'}
        </span>
        {note ? note.undo && (
          <button type="button" className={primary} disabled={disabled}
            onClick={() => change({ action: 'remove', idea_id: note.undo! })}>Undo</button>
        ) : (
          <div className="flex flex-wrap items-center justify-center gap-1">
            {offer && morning.continuity && offer.id !== 'bridge'
              ? <button type="button" className={primary} onClick={() => onView(offer.id)}>View</button>
              : <button type="button" className={primary} onClick={() => change('start')}>Start</button>}
            <button type="button" className={plain} onClick={() => change('later')}>Later</button>
            <button type="button" className={plain} onClick={() => change('quiet')}>Quiet today</button>
          </div>
        )}
      </div>
    </Compact>
  )
}

/** The host is positioned above the day. Only the visible island takes pointer input. */
function Compact({ label, children }: { label: string; children: ReactNode }) {
  const section = useRef<HTMLElement>(null)
  return (
    <div className="mx-auto w-full max-w-measure origin-top motion-safe:transition-[opacity,scale] motion-safe:duration-(--motion-base) starting:scale-95 starting:opacity-0 [&_.island-wrap]:static [&_.island-wrap]:[--island-cap:min(72dvh,100dvh_-_8rem)] [&_.island]:h-auto [&_.island-face]:flex-none [&_.island-content]:pb-0">
      <Island ref={section} label={label} phase="open" folded={false} unfolding={false} fits>{children}</Island>
    </div>
  )
}

/** A card keeps its selection in Today and renders into the same slot as
 * invitations and questions. No copy of the evidence lives in the Island.
 * A refresh that withdraws the selection also unmounts the whole panel. */
export function DayPanel({ title, label, close, children }: {
  title: string; label: 'Details' | 'Add to calendar'; close: () => void; children: ReactNode
}) {
  const { panelSlot, showPanel } = useDayIsland()
  const box = useRef<HTMLDivElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)

  useLayoutEffect(() => {
    const source = document.activeElement
    const panel = box.current!
    showPanel?.()
    const focus = () => heading.current?.focus({ preventScroll: true })
    // A time picker can also open from a day with a question in the slot.
    const frame = panel.closest('[hidden]') ? requestAnimationFrame(focus) : undefined
    if (frame === undefined) focus()
    return () => {
      if (frame !== undefined) cancelAnimationFrame(frame)
      // A tab, a different card, or a full app can already own focus.
      if (panel.contains(document.activeElement) && source instanceof HTMLElement) {
        source.focus({ preventScroll: true })
      }
    }
  }, [panelSlot, showPanel])

  const panel = (
    <Compact label={label}>
      <div ref={box} className="flex min-h-0 flex-col wrap-anywhere"
        onKeyDown={event => {
          if (event.key === 'Escape' && !event.defaultPrevented && !event.nativeEvent.isComposing) {
            event.stopPropagation()
            close()
          }
        }}>
        <div className="flex shrink-0 items-start gap-3 px-5 pt-4 pb-2 @min-[26rem]:px-6 @min-[26rem]:pt-5">
          <h2 tabIndex={-1} ref={heading} className="focus:outline-none max-h-[20dvh] min-w-0 flex-1 overflow-y-auto overscroll-contain text-balance font-display text-panel-title">{title}</h2>
          <button type="button" aria-label={label === 'Details' ? 'Close details' : 'Close time picker'}
            className="-me-2 -mt-2 grid size-11 shrink-0 cursor-pointer place-items-center rounded-full hover:bg-tint" onClick={close}>
            <CloseIcon />
          </button>
        </div>
        <IslandScroll className="overscroll-contain">
          <div className="grid min-w-0 gap-4 px-5 pb-4 text-message text-pretty @min-[26rem]:px-6 @min-[26rem]:pb-5">
            {children}
          </div>
        </IslandScroll>
      </div>
    </Compact>
  )
  return panelSlot ? createPortal(panel, panelSlot) : panel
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
    <Compact label="Ask Splash">
      <div className="flex min-h-0 w-measure max-w-full flex-col px-4 py-3 wrap-anywhere"
        onKeyDown={e => { if (e.key === 'Escape' && !e.nativeEvent.isComposing) close() }}>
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
    </Compact>
  )
}

export function DayIsland({ morning, receipt, disabled, unavailable, change, children }: {
  morning?: Morning | null; receipt: DayReceipt | null; disabled: boolean; unavailable?: boolean
  change: Change; children: ReactNode
}) {
  const { looks } = useServices()
  const look = useSyncExternalStore(looks?.subscribe, () => looks.get(TODAY_PLACE), () => null)
  const home = useRef<HTMLElement>(null)
  const screen = useRef<(() => Screen | null) | null>(null)
  const opener = useRef<HTMLElement | null>(null)
  const returning = useRef(false)
  const app = useIsland(look, home)
  const away = app.phase !== 'closed'
  const covered = away || !!unavailable
  const [busy, setBusy] = useState(false)
  const [viewRequest, setViewRequest] = useState<{ id: string; revision: number }>()
  const [offeredId, setOfferedId] = useState<string>()
  const [dockSlot, setDockSlot] = useState<HTMLDivElement | null>(null)
  const [panelSlot, setPanelSlot] = useState<HTMLDivElement | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const showPanel = useCallback(() => setSelected(null), [])
  const [opened, setOpened] = useState<string[]>([])
  const topic = morning?.findings?.find(f => findingKey(f, morning.revision) === selected)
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
    <DayControls.Provider value={{ ask, recordChatOpen: !!topic?.record, setBusy, offeredId, viewRequest, dockSlot, panelSlot, showPanel }}>
      {morning?.practical && <div ref={setDockSlot} inert={covered} hidden={covered}
        className="absolute end-[calc(var(--spacing-side)+3.25rem)] top-4 z-15 wide:end-1 wide:top-0" />}
      {/* The resting face alone reserves space. Notices, details and the composer
          share a layer that never changes the page height or scroll origin. */}
      {morning && <div className="relative z-10 h-11 shrink-0" inert={covered}>
        <div className="absolute start-1/2 top-0 z-0 -translate-x-1/2 [&_.splash]:static">
          <Splash ref={home} place="home" away={away} working={false} fieldId="day-question" />
        </div>
        <div data-day-overlay="" className={`pointer-events-none absolute inset-x-0 top-0 px-2 wide:px-24 ${covered ? 'invisible' : ''}`} hidden={unavailable}>
          <Notices key={promptKey(morning)} morning={morning} receipt={receipt} onOffer={setOfferedId}
            onView={id => setViewRequest({ id, revision: morning.revision })}
            disabled={disabled} change={change} suspended={busy || !!topic || covered} />
          <div ref={setPanelSlot} hidden={!!topic} />
          {morning.findings?.map(finding => {
            const key = findingKey(finding, morning.revision)
            // Closing a record ends that conversation. Never replay a report
            // from a stale day or from another version of the evidence.
            if (finding.record ? key !== selected || unavailable : !opened.includes(key)) return null
            return <div key={key} hidden={key !== selected}>
              <FindingChat finding={finding} morning={morning} change={change} active={key === selected && !covered}
                disabled={disabled} close={close} />
            </div>
          })}
        </div>
      </div>}
      {children}
      {away && app.shown && (
        <Island ref={app.island} phase={app.phase} unfolding={app.unfolding} folded={app.folded}
          label={appName(app.shown.app)} fits={fitsContent(app.shown.app)}>
          <ChatApp place={TODAY_PLACE} threadId={null} look={app.shown} island={app.island}
            phase={app.phase} screenRef={screen} />
        </Island>
      )}
    </DayControls.Provider>
  )
}
