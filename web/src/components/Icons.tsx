import type { ReactNode } from 'react'
import type { DecisionKind } from '../core/types'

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

export function TodayIcon() {
  return (
    <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round">
      <path d="M1.5 11h13M5 14h6M8 2v1.5M2.7 4l1 1m9.6-1-1 1M4 11a4 4 0 0 1 8 0" />
    </svg>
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

export function SendIcon() {
  return (
    <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M8 13V3M3.5 7.5L8 3l4.5 4.5" />
    </svg>
  )
}

/** On the microphone in the message box: hold it to talk. */
export function MicIcon() {
  return (
    <svg aria-hidden="true" className="size-4.5" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <rect x="6.5" y="2" width="5" height="9" rx="2.5" />
      <path d="M4 8.5a5 5 0 0 0 10 0M9 13.5V16" />
    </svg>
  )
}

/** On a picture that did not upload: try it again. */
export function RetryIcon() {
  return (
    <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M13 8a5 5 0 1 1-1.46-3.54" />
      <path d="M13 2.75v2.75h-2.75" />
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

export function SettingsIcon() {
  return (
    <svg aria-hidden="true" className="size-4.5" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
      <path d="M2.5 5h7M13.5 5h2M2.5 13h2M8.5 13h7" />
      <circle cx="11.5" cy="5" r="2" />
      <circle cx="6.5" cy="13" r="2" />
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

// The question card and the receipts of changes: 1.125rem line icons on an 18-unit grid.

/** A question card's icon, by what the change is about; a kind it does not know reads as `other`. */
export function KindIcon({ kind }: { kind: DecisionKind }) {
  return (
    <svg aria-hidden="true" className="size-4.5 shrink-0" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      {kind === 'reminder' ? (
        // A bell.
        <>
          <path d="M4.5 12.5V8a4.5 4.5 0 0 1 9 0v4.5l1.5 1.5H3z" />
          <path d="M7.5 16a1.5 1.5 0 0 0 3 0" />
        </>
      ) : kind === 'event' ? (
        // A calendar.
        <>
          <rect x="2.5" y="3.5" width="13" height="12" rx="2.5" />
          <path d="M2.5 7.5h13M6 2v3M12 2v3" />
        </>
      ) : kind === 'person' ? (
        <>
          <circle cx="9" cy="6.5" r="3" />
          <path d="M3.5 15.5a5.5 5.5 0 0 1 11 0" />
        </>
      ) : kind === 'draft' || kind === 'email' ? (
        // An envelope.
        <>
          <rect x="2.5" y="4" width="13" height="10" rx="2" />
          <path d="M3 5l6 4.5L15 5" />
        </>
      ) : kind === 'memory' ? (
        <path d="M5 2.5h8v13l-4-3-4 3z" />
      ) : kind === 'file' ? (
        // A page with a folded corner.
        <>
          <path d="M10.5 2.5H5.5a1.5 1.5 0 0 0-1.5 1.5v10a1.5 1.5 0 0 0 1.5 1.5h7a1.5 1.5 0 0 0 1.5-1.5V6z" />
          <path d="M10.5 2.5V6H14" />
        </>
      ) : kind === 'video' ? (
        // A film camera.
        <>
          <rect x="2.25" y="4.5" width="9.75" height="9" rx="1.875" />
          <path d="M12 7.875l3.75-2.25v6.75L12 10.125" />
        </>
      ) : (
        // Anything else (a tool of an outside service): a dot in a circle.
        <>
          <circle cx="9" cy="9" r="6.5" />
          <circle cx="9" cy="9" r="1.5" fill="currentColor" />
        </>
      )}
    </svg>
  )
}

/** On a Mail row: filled (and read out) when the user starred it, an outline when not. */
export function StarIcon({ starred }: { starred: boolean }) {
  const path = <path d="M8 1.5l1.9 4.1 4.5.5-3.3 3.1.9 4.4L8 11.4l-4 2.2.9-4.4-3.3-3.1 4.5-.5z" />
  return starred ? (
    <svg role="img" aria-label="Starred" className="size-3.5 shrink-0 text-ink" viewBox="0 0 16 16" fill="currentColor">
      {path}
    </svg>
  ) : (
    <svg aria-hidden="true" className="size-3.5 shrink-0 text-ink-muted" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round">
      {path}
    </svg>
  )
}

/**
 * An app's icon, on its name in the island and in the Apps menu: Mail an envelope,
 * Reminders a bell and Calendar a calendar (as on a question card), Clock a clock face,
 * Knowledge three linked points; an app the page does not know, the Apps grid.
 */
export function AppIcon({ app }: { app: string }) {
  if (app === 'storage') return (
    <svg aria-hidden="true" className="size-4 shrink-0" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round">
      <path d="M1.5 9.5 3.7 3a1 1 0 0 1 1-.7h6.6a1 1 0 0 1 1 .7l2.2 6.5" />
      <rect x="1.5" y="8.5" width="13" height="5" rx="1.5" />
      <path d="M4 11h.1M6.4 11h.1" />
    </svg>
  )
  if (app === 'mail') return <MailIcon />
  if (app === 'knowledge') {
    return (
      <svg aria-hidden="true" className="size-4 shrink-0" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
        <circle cx="4" cy="4.5" r="2" />
        <circle cx="12" cy="5.5" r="2" />
        <circle cx="6.5" cy="12" r="2" />
        <path d="M6 4.75l4-.25M5 6.3l.9 3.8M10.7 7l-2.7 3.6" />
      </svg>
    )
  }
  if (app === 'reminders' || app === 'calendar' || app === 'clock') {
    return (
      <svg aria-hidden="true" className="size-4 shrink-0" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
        {app === 'reminders' ? (
          <>
            <path d="M4 11V7.25a4 4 0 0 1 8 0V11l1.25 1.25H2.75z" />
            <path d="M6.75 14.25a1.25 1.25 0 0 0 2.5 0" />
          </>
        ) : app === 'calendar' ? (
          <>
            <rect x="2" y="3" width="12" height="11" rx="2" />
            <path d="M2 6.75h12M5.25 1.75v2.5M10.75 1.75v2.5" />
          </>
        ) : (
          <>
            <circle cx="8" cy="8" r="6.25" />
            <path d="M8 4.75V8l2.25 1.5" />
          </>
        )}
      </svg>
    )
  }
  return <GridIcon />
}

function MailIcon() {
  return (
    <svg aria-hidden="true" className="size-4 shrink-0" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <rect x="1.5" y="3" width="13" height="10" rx="2" />
      <path d="M2 4.5 8 9l6-4.5" />
    </svg>
  )
}

/** In the filled circle of a Reminders row ticked done. */
export function CheckIcon() {
  return (
    <svg aria-hidden="true" className="size-3" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2.75 6.25 5 8.5l4.25-4.75" />
    </svg>
  )
}

/** Before a step of a turn that could not be done. */
export function CrossIcon() {
  return (
    <svg aria-hidden="true" className="size-3" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round">
      <path d="M3.5 3.5l5 5M8.5 3.5l-5 5" />
    </svg>
  )
}

/** On the island's close button: it folds up, back into Splash. */
export function CollapseIcon() {
  return (
    <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
      <path d="M4 10l4-4 4 4" />
    </svg>
  )
}

/** After the app's name at the head of the island: it opens the menu of the apps. */
export function ChevronIcon() {
  return (
    <svg aria-hidden="true" className="size-3 shrink-0" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
      <path d="M3 4.5 6 7.5l3-3" />
    </svg>
  )
}

/** In Mail's search box. */
export function SearchIcon() {
  return (
    <svg aria-hidden="true" className="size-4 shrink-0" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
      <circle cx="7" cy="7" r="4.5" />
      <path d="M10.5 10.5 14 14" />
    </svg>
  )
}

/** On the Apps button of the chats panel. */
export function GridIcon() {
  return (
    <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="currentColor">
      <rect x="2" y="2" width="5" height="5" rx="1.4" />
      <rect x="9" y="2" width="5" height="5" rx="1.4" />
      <rect x="2" y="9" width="5" height="5" rx="1.4" />
      <rect x="9" y="9" width="5" height="5" rx="1.4" />
    </svg>
  )
}

/** On Mail's way back from an open email. */
export function BackIcon() {
  return (
    <svg aria-hidden="true" className="size-3.5" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
      <path d="M9 2.5L4.5 7 9 11.5" />
    </svg>
  )
}

/** Before a question card's warning. */
export function ShieldIcon() {
  return (
    <svg aria-hidden="true" className="mt-[0.0625rem] size-4.5 shrink-0" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <path d="M9 2 3.5 4.2v4.3c0 3.3 2.3 5.9 5.5 7.5 3.2-1.6 5.5-4.2 5.5-7.5V4.2z" />
      <path d="M9 6v3.6M9 11.9v.1" />
    </svg>
  )
}

/** Before a done receipt. */
export function DoneIcon() {
  return (
    <svg aria-hidden="true" className="mt-0.5 size-4.5 shrink-0" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M3.5 9.5 7 13l7.5-8" />
    </svg>
  )
}

/** Before the receipt of a change that was taken back. */
export function UndoIcon() {
  return (
    <svg aria-hidden="true" className="size-4.5 shrink-0" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <path d="M6.25 4 3 7.25l3.25 3.25" />
      <path d="M3.25 7.25h7.5a3.75 3.75 0 0 1 0 7.5H7.5" />
    </svg>
  )
}

/** A circled "!": before a receipt for a change that failed or may not have happened. */
export function AlertIcon() {
  return (
    <svg aria-hidden="true" className="mt-0.5 size-4.5 shrink-0" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
      <circle cx="9" cy="9" r="6.75" />
      <path d="M9 5.5v4M9 12.4v.1" />
    </svg>
  )
}

/**
 * A Knowledge item's icon, by its kind, on its row, its links and over it opened: a memory
 * a bookmark, a person and a file as on a question card, a chat a speech bubble; a kind the
 * page does not know, a dot in a circle.
 */
export function ItemIcon({ kind }: { kind: string }) {
  if (kind === 'person' || kind === 'file' || kind === 'memory') return <KindIcon kind={kind} />
  return (
    <svg aria-hidden="true" className="size-4.5 shrink-0" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      {kind === 'chat' ? (
        <path d="M3 4.5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H8l-3.5 3v-3H5a2 2 0 0 1-2-2z" />
      ) : kind === 'space' ? (
        // A space: layers, what is filed in it held together.
        <path d="M9 2.5l6.5 3.25L9 9 2.5 5.75zM2.5 9 9 12.25 15.5 9M2.5 12.25 9 15.5l6.5-3.25" />
      ) : (
        <>
          <circle cx="9" cy="9" r="6.5" />
          <circle cx="9" cy="9" r="1.5" fill="currentColor" />
        </>
      )}
    </svg>
  )
}

/**
 * A source's icon on its tag, by its kind: an email an envelope, a web page a globe, the
 * rest as Knowledge draws them.
 */
export function SourceIcon({ kind }: { kind: string }) {
  if (kind === 'mail') return <KindIcon kind="email" />
  if (kind !== 'web') return <ItemIcon kind={kind} />
  return (
    <svg aria-hidden="true" className="size-4.5 shrink-0" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="9" cy="9" r="6.5" />
      <path d="M2.5 9h13M9 2.5c-2.25 2.5-2.25 10.5 0 13M9 2.5c2.25 2.5 2.25 10.5 0 13" />
    </svg>
  )
}

/** On a memory's "Correct". */
export function PencilIcon() {
  return (
    <svg aria-hidden="true" className="size-4 shrink-0" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <path d="M10.75 2.75l2.5 2.5L6 12.5l-3.25.75.75-3.25z" />
    </svg>
  )
}

/** On a memory's "Erase". */
export function EraseIcon() {
  return (
    <svg aria-hidden="true" className="size-4 shrink-0" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2.75 4.5h10.5M6.25 4.5V3h3.5v1.5M4.25 4.5l.6 8.4a1.5 1.5 0 0 0 1.5 1.35h3.3a1.5 1.5 0 0 0 1.5-1.35l.6-8.4" />
    </svg>
  )
}

/** After a source's "Open page": it leaves Splash, in a new tab. */
export function ExternalIcon() {
  return (
    <svg aria-hidden="true" className="size-3.5 shrink-0" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M7 4.5h6.5V11M13.5 4.5 5 13" />
    </svg>
  )
}

/** Between two steps of a Knowledge page's trail. */
export function TrailChevronIcon() {
  return (
    <svg aria-hidden="true" className="size-3 shrink-0 text-ink-muted" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <path d="M4.5 2.5 8 6l-3.5 3.5" />
    </svg>
  )
}

/** At the end of a Knowledge card's row that opens something, and after "Read all" and "New space…". */
export function RowChevronIcon() {
  return (
    <svg aria-hidden="true" className="size-3.5 shrink-0" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
      <path d="M5 2.5 9.5 7 5 11.5" />
    </svg>
  )
}

/** On a file's "Download original". */
export function DownloadIcon() {
  return (
    <svg aria-hidden="true" className="size-4 shrink-0" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <path d="M8 2.5v8M4.8 7.5 8 10.7l3.2-3.2M3 13.5h10" />
    </svg>
  )
}

/** Before a person's phone number. */
export function PhoneIcon() {
  return (
    <svg aria-hidden="true" className="size-4.5 shrink-0" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <path d="M4.5 2.5h2.6l1.2 3.4-1.7 1.2a8.6 8.6 0 0 0 4.3 4.3l1.2-1.7 3.4 1.2v2.6a1.5 1.5 0 0 1-1.6 1.5A12 12 0 0 1 3 4.1a1.5 1.5 0 0 1 1.5-1.6Z" />
    </svg>
  )
}

/** After a memory's chat's "Open chat", and a source's Open into the island. */
export function ChevronRightIcon() {
  return (
    <svg aria-hidden="true" className="size-3.5 shrink-0" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M7 4.5 11.5 9 7 13.5" />
    </svg>
  )
}
