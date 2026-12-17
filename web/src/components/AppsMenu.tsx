import { useLayoutEffect, useRef, useState, type KeyboardEvent, type RefObject } from 'react'
import { APP_SWITCHER_ID, APPS, appName } from '../core/apps'
import type { AppId } from '../core/types'
import { useShell } from '../services'
import type { IslandPhase } from '../theme/island'
import { ROW_HOVER } from '../theme/panel'
import { AppIcon, ChevronIcon, CollapseIcon, GridIcon, TickIcon } from './Icons'
import { IslandScroll } from './Island'
import { useIslandDismiss } from './islandDismiss'
import { useDrawer } from './useDrawer'

export function AppsButton({ size, onChoose }: { size: string; onChoose?: () => void }) {
  const drawer = useDrawer()
  return (
    <button type="button" data-apps-menu="" aria-haspopup="menu" aria-expanded={!!drawer.source}
      className={`flex cursor-pointer items-center gap-2 rounded-row px-3 text-start font-medium hover:text-ink-muted ${ROW_HOVER} aria-expanded:bg-tint pointer-fine:active:bg-tint ${size}`}
      onClick={event => {
        drawer.toggle('sidebar', event.currentTarget)
        onChoose?.()
      }}>
      <GridIcon />Apps
    </button>
  )
}

export function AppSwitcher({ app }: { app: AppId }) {
  const drawer = useDrawer()
  const name = appName(app)
  return (
    <button type="button" id={APP_SWITCHER_ID} aria-label={`Switch app, current: ${name}`}
      aria-haspopup="menu" aria-expanded={!!drawer.source}
      onClick={event => drawer.toggle('switch', event.currentTarget)}
      className="group flex min-h-11 cursor-pointer items-center rounded-full outline-none">
      <span data-island-title="" className="flex min-h-8 items-center gap-2 rounded-full bg-ink ps-3 pe-2.5 text-chip font-semibold text-paper outline-offset-2 outline-ink group-focus-visible:outline-2 @max-[32rem]:min-h-7 @max-[32rem]:text-meta">
        <AppIcon app={app} />{name}<ChevronIcon />
      </span>
    </button>
  )
}

/** Three columns, with the second row centred. Keep a single tab stop and
 * let arrows move between tiles. Enter and Space use native button clicks. */
export function AppGrid({ current, onChoose, phase }: {
  current?: AppId
  onChoose: (app: AppId) => void
  phase: IslandPhase
}) {
  const drawer = useDrawer()
  const switching = drawer.source === 'switch'
  const menu = useRef<HTMLDivElement>(null)
  const initial = switching ? Math.max(0, APPS.findIndex(app => app.id === current)) : 0
  const [focused, setFocused] = useState(initial)
  useLayoutEffect(() => {
    if (phase !== 'open') return
    menu.current?.querySelector<HTMLElement>('[tabindex="0"]')?.focus({ preventScroll: true })
  }, [phase])

  function navigate(event: KeyboardEvent, index: number) {
    const count = APPS.length
    const target = {
      Home: 0, End: count - 1,
      ArrowLeft: (index + count - 1) % count, ArrowRight: (index + 1) % count,
      ArrowDown: index < 3 ? Math.min(index + 3, count - 1) : index - 3,
      ArrowUp: index >= 3 ? index - 3 : Math.min(index + 3, count - 1),
    }[event.key]
    if (target === undefined) return
    event.preventDefault()
    menu.current?.querySelectorAll('button')[target]?.focus()
  }
  return (
    <>
      <div className="grid shrink-0 grid-cols-[1fr_auto_1fr] items-center px-2 pt-2">
        <h2 data-island-title="" className="col-start-2 flex items-center gap-2 rounded-full px-3 py-1.5 font-display text-title"><GridIcon />Apps</h2>
        <button type="button" className="flex size-11 cursor-pointer items-center justify-center justify-self-end rounded-full text-ink-muted hover:bg-tint hover:text-ink"
          aria-label="Close apps" onClick={() => drawer.close(true)}><CollapseIcon /></button>
      </div>
      <IslandScroll className="overscroll-contain">
        <div ref={menu} role="menu" aria-label="Apps" className="grid grid-cols-6 gap-y-1 px-2 pt-1 pb-2 @min-[24rem]:px-5">
          {APPS.map(({ id, name }, index) => (
            <button key={id} type="button" role={switching ? 'menuitemradio' : 'menuitem'}
              aria-checked={switching ? current === id : undefined}
              tabIndex={focused === index ? 0 : -1} onFocus={() => setFocused(index)}
              onKeyDown={event => navigate(event, index)}
              onClick={() => {
                drawer.close(current === id)
                if (current !== id) onChoose(id)
              }}
              className={`group col-span-2 flex min-w-0 cursor-pointer flex-col items-center justify-center gap-2 rounded-card py-3 text-chip font-semibold hover:bg-ink/10 focus-visible:-outline-offset-2 @min-[24rem]:text-row ${index === 3 ? 'col-start-2' : ''}`}>
              <span className="relative grid size-13 place-items-center rounded-[1.1rem] bg-ink text-paper motion-safe:transition-transform motion-safe:group-hover:-translate-y-0.5 [&>svg]:size-6 @min-[24rem]:size-15 @min-[24rem]:[&>svg]:size-7">
                <AppIcon app={id} />
                {id === current && <span className="absolute -end-1 -bottom-1 grid size-5 place-items-center rounded-full border-2 border-ink bg-paper text-ink"><TickIcon /></span>}
              </span>
              {name}
            </button>
          ))}
        </div>
      </IslandScroll>
    </>
  )
}

/** A standalone drawer grows out of Splash. With an app already open,
 * ChatApp shows the same grid above the preserved app instead. */
export function DrawerIsland({ island, phase }: { island: RefObject<HTMLElement | null>; phase: IslandPhase }) {
  const { openApp } = useShell()
  const drawer = useDrawer()
  useIslandDismiss(island, phase, focus => drawer.close(focus !== null))
  return <AppGrid phase={phase} onChoose={openApp} />
}
