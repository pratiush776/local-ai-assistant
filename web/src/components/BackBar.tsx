import type { ReactNode } from 'react'
import { BackIcon } from './Icons'

/**
 * The bar above an item open in the island (an email, a draft, a Knowledge item): the quiet
 * way back at its left, named after where it goes (`back`), with the id the focus is handed
 * to (`id`), and what says where the item is (`children`) at its right.
 */
export function BackBar({
  id,
  back,
  onBack,
  children,
}: {
  id: string
  back: string
  onBack: () => void
  children?: ReactNode
}) {
  return (
    <div className="flex shrink-0 items-center justify-between gap-3 ps-2 pe-5 pt-1 @max-[32rem]:ps-0.5 @max-[32rem]:pe-3.5">
      <button
        type="button"
        id={id}
        onClick={onBack}
        className="flex min-h-11 min-w-0 cursor-pointer items-center gap-1.5 rounded-full px-3 text-meta font-medium text-ink-muted pointer-fine:hover:bg-tint pointer-fine:hover:text-ink"
      >
        <BackIcon />
        <span className="sr-only">Back to </span>
        <span className="truncate">{back}</span>
      </button>
      {children}
    </div>
  )
}
