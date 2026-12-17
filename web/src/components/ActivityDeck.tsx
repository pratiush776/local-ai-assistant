import { useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import type { Activity } from '../core/day'
import { reducedMotion } from '../theme/motion'
import { rem } from '../theme/rem'
import { ChevronIcon } from './Icons'

type Props = { ideas: Activity[]; locked: boolean; children: (idea: Activity) => ReactNode }
const control = 'grid size-11 shrink-0 cursor-pointer place-items-center rounded-full hover:bg-paper aria-disabled:cursor-default aria-disabled:text-ink-muted/50 aria-disabled:hover:bg-transparent'
const edge = 'pointer-events-none absolute inset-x-0 bg-bone/80 backdrop-blur-[0.25rem] [mask-image:linear-gradient(to_bottom,black,transparent)] forced-colors:hidden'

// Real rows keep their own drag handlers, focus and identity. The browser
// owns the wheel, trackpad and touch physics, including a change of direction.
export function ActivityDeck({ ideas, locked, children }: Props) {
  const id = useId()
  const list = useRef<HTMLUListElement>(null)
  const thumb = useRef<HTMLDivElement>(null)
  const multiple = ideas.length > 1
  const [edges, setEdges] = useState({ above: false, below: multiple })

  const overflowing = multiple && (edges.above || edges.below)

  useLayoutEffect(() => {
    const view = list.current
    const marker = thumb.current
    if (!view || !marker) return

    const measure = () => {
      const height = view.clientHeight
      if (!height) return
      const range = view.scrollHeight - height
      const offset = Math.max(0, Math.min(range, view.scrollTop))
      const length = Math.max(rem(1), height * height / view.scrollHeight)
      const top = range ? (height - length) * offset / range : 0
      marker.style.height = length + 'px'
      marker.style.transform = `translateY(${top}px)`
      const above = offset > 1
      const below = range - offset > 1
      setEdges(old => old.above === above && old.below === below ? old : { above, below })
    }

    measure()
    const resize = new ResizeObserver(measure)
    resize.observe(view)
    for (const row of view.children) resize.observe(row)
    view.addEventListener('scroll', measure, { passive: true })
    return () => {
      resize.disconnect()
      view.removeEventListener('scroll', measure)
    }
  }, [ideas])

  function move(key: string) {
    const view = list.current
    if (locked || !view) return
    const rows = Array.from(view.querySelectorAll('li'))
    const focused = rows.findIndex(row => row.contains(document.activeElement))
    const backwards = key === 'ArrowUp' || key === 'ArrowLeft'
    // After free scrolling, move to the next card in the requested direction.
    const limit = view.scrollHeight - view.clientHeight
    const positions = rows.map(row => Math.max(0, Math.min(limit,
      row.offsetTop + (row.offsetHeight - view.clientHeight) / 2)))
    const index = key === 'Home' ? 0 : key === 'End' ? rows.length - 1
      : focused >= 0 ? focused + (backwards ? -1 : 1)
      : backwards ? positions.findLastIndex(y => y < view.scrollTop - 1)
      : positions.findIndex(y => y > view.scrollTop + 1)
    const row = rows[index]
    if (!row) return
    if (focused >= 0) row.querySelector('button')?.focus({ preventScroll: true })
    view.scrollTo({
      top: positions[index],
      behavior: reducedMotion() ? 'instant' : 'smooth',
    })
  }

  return (
    <section aria-labelledby="suggestions" className="@container min-w-0 shrink-0"
      onKeyDown={event => {
        if (!multiple || event.altKey || event.ctrlKey || event.metaKey) return
        if (!['Home', 'End', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(event.key)) return
        event.preventDefault()
        move(event.key)
      }}>
      <div className="mb-2 flex min-h-8 flex-wrap items-center justify-between gap-x-2">
        <h2 className="me-auto font-display text-title @min-[34rem]:text-panel-title" id="suggestions">Proposed activities</h2>
        <span className="hidden text-meta text-ink-muted @min-[30rem]:pointer-fine:inline">Drag to schedule</span>
        {overflowing && <div className="-my-1.5 flex items-center">
          <button type="button" className={control} aria-label="Previous activity" aria-controls={id}
            aria-disabled={locked || !edges.above} onClick={() => move('ArrowUp')}>
            <span className="rotate-180"><ChevronIcon /></span>
          </button>
          <button type="button" className={control} aria-label="Next activity" aria-controls={id}
            aria-disabled={locked || !edges.below} onClick={() => move('ArrowDown')}>
            <ChevronIcon />
          </button>
        </div>}
      </div>
      <div className={overflowing ? 'relative pe-3' : ''}>
        <div className="relative">
          <ul id={id} ref={list} data-activity-scroll role="list" aria-labelledby="suggestions"
            className={multiple ? `relative grid gap-2 [scrollbar-width:none] scroll-pt-5 scroll-pb-8 ${ideas.length > 2 ? 'max-h-42' : ''} ${locked ? 'overflow-hidden' : 'overflow-y-auto'}` : undefined}>
            {ideas.map(idea => <li key={idea.id} className="min-w-0">{children(idea)}</li>)}
          </ul>
          {overflowing && edges.above && <div aria-hidden="true" className={`${edge} top-0 h-5`} />}
          {overflowing && edges.below && <div aria-hidden="true" className={`${edge} bottom-0 h-8 rotate-180`} />}
        </div>
        {multiple && <div aria-hidden="true" className="pointer-events-none absolute inset-y-0 end-0 w-1 rounded-full bg-ink/10" hidden={!edges.above && !edges.below}>
          <div ref={thumb} data-activity-thumb className="rounded-full bg-ink-muted/70 forced-colors:bg-[CanvasText]" />
        </div>}
      </div>
    </section>
  )
}
