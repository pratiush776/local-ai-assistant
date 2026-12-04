// The line icons of the approved screens, drawn in currentColor and sized in rem.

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

/** On a chat's delete button. */
export function BinIcon() {
  return (
    <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2.75 4.25h10.5" />
      <path d="M6.25 4.25V3.1c0-.33.27-.6.6-.6h2.3c.33 0 .6.27.6.6v1.15" />
      <path d="M4.25 4.25l.6 8.35c.05.66.6 1.15 1.25 1.15h3.8c.66 0 1.2-.5 1.25-1.15l.6-8.35" />
    </svg>
  )
}

// The memory marks of a chat's row: saved, not saved yet, being saved.

export function SavedMarkIcon() {
  return (
    <svg aria-hidden="true" className="size-3.5" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2.75 7.5l2.75 2.75L11.25 4" />
    </svg>
  )
}

export function PendingMarkIcon() {
  return (
    <svg aria-hidden="true" className="size-3.5" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.5">
      <circle cx="7" cy="7" r="4.75" />
    </svg>
  )
}

export function SavingMarkIcon() {
  return (
    <svg aria-hidden="true" className="size-3.5" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.5">
      <circle cx="7" cy="7" r="4.75" />
      <path d="M7 2.25a4.75 4.75 0 0 1 0 9.5z" fill="currentColor" stroke="none" />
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
