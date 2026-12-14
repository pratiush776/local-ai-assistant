import { createContext } from 'react'
import type { Source } from '../core/types'

/** Opens `source`'s panel; `opener` is the tag or number pressed, which takes the focus back when it closes. */
export type OpenSource = (source: Source, opener: HTMLElement) => void

/**
 * The sources the answer being drawn cites, for its markers: the page's number of each of
 * the model's (`display`), the cited sources in that order, the model's number of the one
 * whose panel is open (`pressed`), and what opens a source's panel.
 */
export interface MarkedSources {
  display: ReadonlyMap<number, number>
  cited: readonly Source[]
  pressed: number | null
  onSource?: OpenSource
}

export const SourcesContext = createContext<MarkedSources | null>(null)
