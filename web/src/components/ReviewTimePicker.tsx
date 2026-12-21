import type { ReviewTime } from '../core/meeting'

const times = { now: 'Now', overnight: 'Overnight', skip: 'Skip review' }
const explanations = {
  now: 'I’ll work in the background when Splash is idle. You can keep chatting.',
  overnight: 'I’ll start at 3 am on this Mac, or when Splash is next open and idle.',
  skip: 'I’ll use only the details you’ve selected above.',
}

export function ReviewTimePicker({ mode, setMode, busy }: {
  mode: ReviewTime; setMode: (mode: ReviewTime) => void; busy: boolean
}) {
  return (
    <fieldset className="mt-6" disabled={busy}>
      <legend className="text-row font-semibold">Review the rest of this chat?</legend>
      <p className="mt-1 text-row text-ink-muted">I’ll look for other useful details and ask before saving them. Unchecked answers stay out.</p>
      <div className="my-3 flex flex-wrap gap-1 rounded-card bg-tint p-1">
        {(Object.keys(times) as ReviewTime[]).map(time => <label key={time} className="flex-1 cursor-pointer">
          <input type="radio" name="review-time" className="peer sr-only" checked={mode === time} onChange={() => setMode(time)} />
          <span className="block rounded-row px-1 py-2 text-center text-meta font-semibold whitespace-nowrap peer-checked:bg-paper peer-checked:shadow-xs peer-focus-visible:ring-1">{times[time]}</span>
        </label>)}
      </div>
      <p role="status" className="min-h-10 text-meta text-ink-muted">{explanations[mode]}</p>
    </fieldset>
  )
}
