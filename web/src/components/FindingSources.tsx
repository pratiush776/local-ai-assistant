import type { FindingSource } from '../core/day'

// The research snapshot uses local calendar dates, independent of the browser's zone.
const shortDate = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeZone: 'UTC' })

export function EvidenceDate({ date }: { date: string }) {
  const day = date.slice(0, 10)
  const parsed = new Date(day + 'T00:00:00Z')
  if (!Number.isFinite(parsed.getTime())) return <>date unavailable</>
  return <time dateTime={day}>{shortDate.format(parsed)}</time>
}

function publication(url?: string | null) {
  if (!url || !URL.canParse(url)) return
  const link = new URL(url)
  if (link.protocol === 'https:' && !link.username && !link.password) return link
}

export function FindingSources({ sources, label = 'Sources' }: { sources: FindingSource[]; label?: string }) {
  if (!sources.length) return null
  return (
    <details className="text-row">
      <summary className="w-fit cursor-pointer py-3 font-semibold hover:text-ink-muted">{label} ({sources.length})</summary>
      <ul className="grid gap-4 pb-2">
        {sources.map(({ title, text, published, url }, pos) => {
          const link = publication(url)
          return <li key={pos}>
            <p className="font-semibold">
              {link ? <a href={link.href} target="_blank" rel="noopener noreferrer" className="underline decoration-ink-muted underline-offset-4">
                {title} <span className="text-meta font-normal text-ink-muted">({link.hostname})</span>
              </a> : title}
              {published && <span className="text-meta font-normal text-ink-muted"> · <EvidenceDate date={published} /></span>}
            </p>
            <blockquote className="mt-1 text-ink-muted">{text}</blockquote>
          </li>
        })}
      </ul>
    </details>
  )
}
