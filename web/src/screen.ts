import { useOutletContext } from 'react-router'

/** What a screen tells the page around it (Shell). */
export interface ScreenContext {
  /** The conversation has scrolled away from its top: the top bar then shows a hairline. */
  setScrolled: (scrolled: boolean) => void
}

export function useScreenContext(): ScreenContext {
  return useOutletContext<ScreenContext>()
}
