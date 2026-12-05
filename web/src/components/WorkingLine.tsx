/**
 * The amber dot, breathing, and one plain sentence naming the work (or none yet). While
 * Splash is at home it shows the work instead, and the dot is off (`splash-home` in
 * index.css).
 */
export function WorkingLine({ sentence }: { sentence: string | null }) {
  return (
    <div
      role="status"
      className="flex min-h-7 items-center gap-3 pl-1 text-status text-ink-muted"
    >
      <span
        aria-hidden="true"
        className="working-dot size-2.5 shrink-0 animate-breathe rounded-full bg-amber motion-reduce:animate-none"
      />
      {sentence ?? <span className="sr-only">Working</span>}
    </div>
  )
}
