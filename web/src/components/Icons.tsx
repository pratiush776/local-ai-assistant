import type { ReactNode } from 'react'

// The line icons of the approved screens, drawn in currentColor and sized in rem.

/**
 * One of two glyphs stacked in the one cell of a button's grid: the one in use shows, and
 * a change cross-fades the two with a slight scale.
 */
export function Glyph({ shown, children }: { shown: boolean; children: ReactNode }) {
  return (
    <span
      className={`col-start-1 row-start-1 transition-[opacity,scale] duration-(--motion-fast) ease-out ${
        shown ? '' : 'scale-80 opacity-0'
      }`}
    >
      {children}
    </span>
  )
}

export function PlusIcon() {
  return (
    <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
      <path d="M8 2.5v11M2.5 8h11" />
    </svg>
  )
}

export function LockIcon() {
  return (
    <svg aria-hidden="true" className="size-3.5" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2.5" y="6" width="9" height="6.5" rx="1.5" />
      <path d="M4.5 6V4.2a2.5 2.5 0 0 1 5 0V6" />
    </svg>
  )
}

export function MoonIcon() {
  return (
    <svg aria-hidden="true" className="size-4.5" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <path d="M15 10.5A6.5 6.5 0 0 1 7.5 3a6.5 6.5 0 1 0 7.5 7.5z" />
    </svg>
  )
}

export function SunIcon() {
  return (
    <svg aria-hidden="true" className="size-4.5" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
      <circle cx="9" cy="9" r="3.2" />
      <path d="M9 1.8v1.8M9 14.4v1.8M1.8 9h1.8M14.4 9h1.8M3.9 3.9l1.3 1.3M12.8 12.8l1.3 1.3M3.9 14.1l1.3-1.3M12.8 5.2l1.3-1.3" />
    </svg>
  )
}

export function SendIcon() {
  return (
    <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M8 13V3M3.5 7.5L8 3l4.5 4.5" />
    </svg>
  )
}

export function StopIcon() {
  return (
    <svg aria-hidden="true" className="size-3" viewBox="0 0 12 12">
      <rect width="12" height="12" rx="2" fill="currentColor" />
    </svg>
  )
}

/** The chats panel at the side of a window: on the Chats button and on the panel's close. */
export function PanelIcon() {
  return (
    <svg aria-hidden="true" className="size-4.5" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2.5" y="3.5" width="13" height="11" rx="2.5" />
      <path d="M7 3.5v11" />
    </svg>
  )
}

export function CloseIcon() {
  return (
    <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
      <path d="M3.5 3.5l9 9M12.5 3.5l-9 9" />
    </svg>
  )
}

export function CopyIcon() {
  return (
    <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <rect x="5.5" y="5.5" width="8" height="8" rx="1.75" />
      <path d="M10.5 5.5V4.25A1.75 1.75 0 0 0 8.75 2.5h-4.5A1.75 1.75 0 0 0 2.5 4.25v4.5c0 .97.78 1.75 1.75 1.75H5.5" />
    </svg>
  )
}

/** On a chat's menu button. */
export function DotsIcon() {
  return (
    <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="currentColor">
      <circle cx="3.25" cy="8" r="1.25" />
      <circle cx="8" cy="8" r="1.25" />
      <circle cx="12.75" cy="8" r="1.25" />
    </svg>
  )
}

export function TickIcon() {
  return (
    <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M3 8.5l3.2 3.2L13 4.8" />
    </svg>
  )
}
