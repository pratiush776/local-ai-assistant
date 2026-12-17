import { useNavigate } from 'react-router'
import { MESSAGE_FIELD_ID } from './Composer'
import type { Finding, MorningAction } from '../core/day'
import { ChevronIcon } from './Icons'
import { FindingSources } from './FindingSources'

/** Every row retains the source's own delay, including scores that can't answer the question. */
export function EvidenceComparison({ finding, change }: { finding: Finding; change: (action: MorningAction) => void }) {
  const navigate = useNavigate()
  const result = finding.comparison
  if (!result) return null
  return (
    <details className="group/compare text-row">
      <summary className="flex min-h-11 w-fit cursor-pointer items-center gap-2 font-semibold hover:text-ink-muted [&::-webkit-details-marker]:hidden">
        Compare notes <span className="group-open/compare:rotate-180"><ChevronIcon /></span>
      </summary>
      <div className="grid gap-3 border-s-2 border-rule ps-4">
        <p className="font-semibold">{result.question}</p>
        {result.motivation && <>
          <p>{finding.initiative?.reason}</p>
          <blockquote className="text-ink-muted">You mentioned “{result.motivation.text}”</blockquote>
        </>}
        <table className="w-full text-start tabular-nums">
          <caption className="sr-only">Recorded scores and time before testing</caption>
          <thead className="text-meta text-ink-muted">
            <tr><th className="pb-1 text-start font-medium">Method</th><th className="pb-1 text-start font-medium">Tested after</th><th className="pb-1 text-end font-medium">Score</th></tr>
          </thead>
          <tbody>
            {result.rows.map((row, i) => (
              <tr key={i} className="border-t border-rule">
                <th scope="row" className="py-2 pe-2 text-start font-medium">{row.option}</th>
                <td className={row.comparable ? '' : 'text-ink-muted'}>{row.condition}</td>
                <td className="text-end font-semibold">{row.score}/{row.total}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p>{result.explanation}</p>
        <details>
          <summary className="w-fit cursor-pointer py-2 font-semibold">A fairer test</summary>
          <ol className="mt-1 grid list-decimal gap-1.5 ps-5">{result.steps.map(step => <li key={step}>{step}</li>)}</ol>
        </details>
        <FindingSources sources={finding.sources} />
        <div className="flex flex-wrap items-center gap-x-5 text-meta font-semibold">
          <button type="button" className="min-h-11 cursor-pointer underline decoration-rule underline-offset-4"
            onClick={() => {
              if (finding.initiative) void navigate('/today', { replace: true, state: { findingId: finding.id } })
              document.getElementById(MESSAGE_FIELD_ID)?.focus()
            }}>Discuss in chat</button>
          <button type="button" className="min-h-11 cursor-pointer text-ink-muted hover:text-ink"
            onClick={() => change({ action: 'dismiss_finding', finding_id: finding.id, version: finding.version })}>Dismiss comparison</button>
        </div>
      </div>
    </details>
  )
}
