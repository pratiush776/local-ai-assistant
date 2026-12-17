import { useEffect, useId, useRef, useState, type PointerEvent, type ReactNode } from 'react'
import { curve, motionMs, reducedMotion } from '../theme/motion'
import { AppIcon, CloseIcon } from './Icons'

/** A toast previews one live entry. The Island owns its evidence and actions. */
export interface Toast<T> {
  id: string
  entry: T
  label: string
  icon: string
  title: string
  interval?: string
  line?: string | null
  timing?: ReactNode
  note?: string
}

type History = { order: string[]; dismissed: string[] }

function readHistory(key: string): History {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key) ?? 'null')
    const ids = (list: unknown) => Array.isArray(list) && list.every(id => typeof id === 'string')
    if (ids(saved?.order) && ids(saved?.dismissed)) return saved
  } catch { /* The in-memory stack also works without storage. */ }
  return { order: [], dismissed: [] }
}

// Keep the producer's order for simultaneous arrivals. Countdown changes
// and a refresh of the same data must not move an existing notification.
function newestFirst(previous: string[], current: string[]) {
  return [...current.filter(id => !previous.includes(id)), ...previous.filter(id => current.includes(id))]
}

export function ToastStack<T>({ items, storageKey, open }: {
  items: Toast<T>[]; storageKey: string; open: (entry: T) => void
}) {
  const list = useRef<HTMLOListElement>(null)
  const [history, setHistory] = useState(() => readHistory(storageKey))
  const order = newestFirst(history.order, items.map(item => item.id))
  if (order.length !== history.order.length || order.some((id, i) => id !== history.order[i])) {
    setHistory({ ...history, order })
  }
  useEffect(() => {
    try { sessionStorage.setItem(storageKey, JSON.stringify(history)) } catch { /* Session storage unavailable. */ }
  }, [history, storageKey])

  function dismiss(id: string) {
    const stack = list.current
    const focused = document.activeElement?.closest('[data-toast]')
    if (stack && focused?.getAttribute('data-toast') === id) {
      const neighbour = focused.nextElementSibling ?? focused.previousElementSibling
      const target = neighbour?.querySelector<HTMLElement>('[data-dismiss]') ??
        stack.closest('[data-day-scroll]')?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')
      target?.focus({ preventScroll: true })
    }
    setHistory(h => ({ ...h, dismissed: [...h.dismissed, id] }))
  }
  const visible = order.filter(id => !history.dismissed.includes(id))
  if (!visible.length) return null
  return (
    <ol ref={list} data-toast-stack="" aria-label="Notifications" aria-live="polite" aria-relevant="additions"
      className="mx-2 grid shrink-0 gap-2 overflow-clip p-0.5 @min-[34rem]:mx-4">
      {visible.map(id => {
        const toast = items.find(item => item.id === id)!
        return <ToastRow key={id} toast={toast} open={open} dismiss={() => dismiss(id)} />
      })}
    </ol>
  )
}

function ToastRow<T>({ toast, open, dismiss }: { toast: Toast<T>; open: (entry: T) => void; dismiss: () => void }) {
  const title = useId()
  const row = useRef<HTMLLIElement>(null)
  const drag = useRef<{ id: number; x: number; y: number } | null>(null)
  const moved = useRef(false)
  const leaving = useRef(false)
  function slide(x: number, remove: boolean) {
    const el = row.current
    if (!el || leaving.current) return
    leaving.current = remove
    el.style.translate = ''
    if (reducedMotion()) {
      if (remove) dismiss()
      return
    }
    const animation = el.animate([
      { translate: x + 'px', opacity: 1 },
      { translate: remove ? (x ? Math.sign(x) * 100 + '%' : '0 -0.25rem') : 'none', opacity: remove ? 0 : 1 },
    ], { duration: motionMs('--motion-fast'), easing: curve('--ease-out'), fill: remove ? 'forwards' : 'none' })
    if (remove) animation.onfinish = dismiss
  }
  function move(event: PointerEvent<HTMLButtonElement>) {
    const start = drag.current
    if (!start || start.id !== event.pointerId) return
    const x = event.clientX - start.x
    const y = event.clientY - start.y
    if (!moved.current) {
      if (Math.max(Math.abs(x), Math.abs(y)) < 8) return
      if (Math.abs(x) < Math.abs(y) * 1.5) { drag.current = null; return }
      moved.current = true
    }
    if (row.current && !reducedMotion()) row.current.style.translate = x + 'px'
  }
  function end(event: PointerEvent<HTMLButtonElement>) {
    const start = drag.current
    if (!start || start.id !== event.pointerId) return
    drag.current = null
    if (!moved.current) return
    const x = event.clientX - start.x
    slide(x, event.type === 'pointerup' && Math.abs(x) >= Math.min(90, event.currentTarget.clientWidth * 0.25))
  }
  return (
    <li ref={row} data-toast={toast.id}
      className="flex min-w-0 items-center rounded-card bg-paper shadow-xs motion-safe:transition-[opacity,box-shadow] motion-safe:duration-(--motion-fast) motion-safe:starting:opacity-0 pointer-fine:hover:shadow-sm">
      <button type="button" data-day-detail="" className="flex min-w-0 flex-1 touch-pan-y touch-pinch-zoom cursor-pointer select-none flex-col items-start gap-0.5 rounded-card py-2.5 ps-3.5 text-start text-chip focus-visible:-outline-offset-2 @min-[38rem]:flex-row @min-[38rem]:items-center @min-[38rem]:gap-4 @min-[38rem]:py-3 @min-[38rem]:ps-4"
        onPointerDown={e => {
          if (e.button !== 0 || !e.isPrimary || leaving.current) return
          moved.current = false
          drag.current = { id: e.pointerId, x: e.clientX, y: e.clientY }
          e.currentTarget.setPointerCapture(e.pointerId)
        }}
        onPointerMove={move} onPointerUp={end} onPointerCancel={end} onLostPointerCapture={end}
        onClick={e => { if (!leaving.current && (!moved.current || e.detail === 0)) open(toast.entry) }}>
        <span className="flex shrink-0 flex-wrap items-center gap-x-1.5 text-ink-muted @min-[38rem]:min-w-30 @min-[38rem]:flex-col @min-[38rem]:items-start">
          <span className="flex items-center gap-1.5 font-semibold"><AppIcon app={toast.icon} />{toast.label}</span>
          {toast.interval && <span className="tabular-nums @min-[38rem]:ps-5.5">
            <span aria-hidden="true" className="@min-[38rem]:hidden">· </span>{toast.interval}
          </span>}
        </span>
        <span className="grid w-full min-w-0 gap-0.5 @min-[38rem]:flex-1">
          <span id={title} className="line-clamp-2 text-row font-semibold">{toast.title}</span>
          {toast.line && <span className="truncate text-ink-muted">{toast.line}</span>}
        </span>
        {toast.timing && <span className="flex flex-wrap gap-x-1.5 tabular-nums @min-[38rem]:shrink-0 @min-[38rem]:flex-col @min-[38rem]:items-end [&_time]:whitespace-nowrap">
          <span className="font-medium">{toast.timing}</span>
          {toast.note && <span className="text-ink-muted"><span aria-hidden="true" className="@min-[38rem]:hidden">· </span>{toast.note}</span>}
        </span>}
      </button>
      <button type="button" data-dismiss="" aria-label="Dismiss notification" aria-describedby={title}
        className="mx-0.5 grid size-11 shrink-0 cursor-pointer place-items-center rounded-full text-ink-muted hover:text-ink"
        onClick={() => slide(0, true)}>
        <CloseIcon />
      </button>
    </li>
  )
}
