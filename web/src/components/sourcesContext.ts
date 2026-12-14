import { createContext } from 'react'
import type { Look } from '../core/looks'
import type { Source } from '../core/types'

/** Opens an item in the chat's island; `opener` is the control pressed, which takes the focus back when it closes. */
export type OpenLook = (look: Look, opener: HTMLElement) => void

/**
 * The sources the answer being drawn cites, for its markers: the page's number of each of
 * the model's (`display`), the cited sources in that order, and what opens one in the island.
 */
export interface MarkedSources {
  display: ReadonlyMap<number, number>
  cited: readonly Source[]
  onOpen?: OpenLook
}

export const SourcesContext = createContext<MarkedSources | null>(null)
