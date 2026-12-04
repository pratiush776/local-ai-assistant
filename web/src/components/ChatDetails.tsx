import type { ReactNode } from 'react'
import { Popover } from '@base-ui/react/popover'
import { contextShare, formatCount, formatStarted, formatTimes, MEMORY_WORDS } from '../core/details'
import type { Memory, Stats } from '../core/types'

/** From this share the ring and the bar turn from muted ink to ink. */
const FULL_FROM = 80

export interface Details {
  stats: Stats
  memory: Memory
  /** ISO 8601, UTC. */
  created_at: string
}

interface Props {
  details: Details
  /** The wide layout: the share is written beside the ring. */
  wide: boolean
}

/** Positioning takes pixels: this many rem, at the page's root size now. */
function rem(count: number): number {
  return count * Number.parseFloat(getComputedStyle(document.documentElement).fontSize)
}

/**
 * The top bar's ring that fills as the chat's context fills, and the small panel it
 * opens. The numbers are those of the chat's own read, so they change when the chat is
 * read again at the end of a turn.
 */
export function ChatDetails({ details, wide }: Props) {
  const { stats } = details
  const share = contextShare(stats)
  return (
    <Popover.Root>
      <Popover.Trigger
        aria-label="Chat details"
        className={`flex h-11 min-w-11 shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-full text-meta text-ink-muted ${
          wide ? 'px-2.5' : ''
        }`}
      >
        <ContextRing share={share} />
        {wide && share !== null && <span>{share}%</span>}
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner side="bottom" align="end" sideOffset={() => rem(0.25)} collisionPadding={rem(0.75)}>
          <Popover.Popup
            aria-label="Chat details"
            className="flex w-[min(18rem,100vw-1.5rem)] flex-col gap-4 rounded-panel border border-rule bg-paper p-5 text-ink"
          >
            <Line label="Context">
              {stats.context_tokens === null || share === null ? (
                <p>Nothing yet</p>
              ) : (
                <>
                  <p>
                    {formatCount(stats.context_tokens)} of {formatCount(stats.window_tokens)} tokens
                  </p>
                  <div className="mt-2 h-1 overflow-hidden rounded-full bg-rule">
                    <div
                      className={`h-full rounded-full ${share >= FULL_FROM ? 'bg-ink' : 'bg-ink-muted'}`}
                      style={{ width: `${share}%` }}
                    />
                  </div>
                </>
              )}
              <p className="mt-2 text-meta text-ink-muted">
                How much of this chat Splash reads for each answer. When it fills up, older
                messages are folded into a summary.
              </p>
            </Line>
            {stats.summaries > 0 && <Line label="Summarised">{formatTimes(stats.summaries)}</Line>}
            <Line label="Your messages">{formatCount(stats.turns)}</Line>
            <Line label="Memory">{MEMORY_WORDS[details.memory]}</Line>
            <Line label="Started">{formatStarted(details.created_at)}</Line>
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  )
}

function Line({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 text-row">
      <p className="text-meta text-ink-muted">{label}</p>
      <div className="font-medium">{children}</div>
    </div>
  )
}

/** Fills clockwise from the top with the share; empty (the track alone) when it is `null`. */
function ContextRing({ share }: { share: number | null }) {
  return (
    <svg aria-hidden="true" className="size-4.5 -rotate-90" viewBox="0 0 18 18" fill="none" strokeWidth="2">
      <circle cx="9" cy="9" r="6.5" className="stroke-rule" />
      {share !== null && share > 0 && (
        <circle
          cx="9"
          cy="9"
          r="6.5"
          pathLength={100}
          strokeDasharray={`${share} 100`}
          className={share >= FULL_FROM ? 'stroke-ink' : 'stroke-ink-muted'}
        />
      )}
    </svg>
  )
}
