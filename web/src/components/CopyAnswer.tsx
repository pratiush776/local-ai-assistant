import { useEffect, useState } from 'react'
import { CopyIcon, Glyph, TickIcon } from './Icons'

const COPIED_MS = 1500

/**
 * The small ghost button under a finished answer: copies the answer's Markdown (its text
 * parts, a blank line between two; no question or receipt). For a
 * moment after a copy it shows a tick and is named "Copied", and a polite live region says
 * so. Where the device can hover, index.css hides it until its turn is hovered or holds
 * focus, except under the chat's last answer.
 */
export function CopyAnswer({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    if (!copied) return
    const timer = setTimeout(() => setCopied(false), COPIED_MS)
    return () => clearTimeout(timer)
  }, [copied])

  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
    } catch {
      return // the clipboard refused: nothing changes
    }
    setCopied(true)
  }

  return (
    <div className="copy-answer reply-control self-start">
      <button
        type="button"
        aria-label={copied ? 'Copied' : 'Copy answer'}
        onClick={() => void copy()}
        className="-ms-3.5 grid size-11 cursor-pointer place-items-center rounded-full text-ink-muted"
      >
        <Glyph shown={!copied}>
          <CopyIcon />
        </Glyph>
        <Glyph shown={copied}>
          <TickIcon />
        </Glyph>
      </button>
      <span aria-live="polite" className="sr-only">
        {copied ? 'Copied' : ''}
      </span>
    </div>
  )
}
