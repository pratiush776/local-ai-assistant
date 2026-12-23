import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { VoiceAbility } from '../core/api'
import { mayListen } from '../core/capture'
import { handsFree } from '../core/handsfree'
import { useServices, type Opening } from '../services'
import { afterTransitions } from '../theme/motion'
import { MESSAGE_FIELD_ID } from './Composer'
import { SplashFace } from './Splash'
import { TalkOrType } from './TalkOrType'
import { useBeginMeeting, useSkipMeeting } from './useMeeting'

/**
 * The first meeting's hello, over the whole window: Splash, its first line, and the two
 * ways to answer it, or none. Talk asks for the microphone first, so the talk begins
 * hands-free; refused, the same chat begins by typing. Once it is decided the hello fades
 * out over what is under it.
 */
export function Hello({ open, unreachable, onBegun }: {
  open: boolean
  unreachable: boolean
  onBegun: (opening: Opening) => void
}) {
  const [drawn, setDrawn] = useState(open)
  if (open && !drawn) setDrawn(true)
  const page = useRef<HTMLElement>(null)
  useLayoutEffect(() => {
    if (open || !drawn || !page.current) return
    let current = true
    void afterTransitions(page.current).then(() => {
      if (current) setDrawn(false)
    })
    return () => {
      current = false
    }
  }, [open, drawn])
  if (!drawn) return null
  return (
    <section ref={page} aria-labelledby="hello" inert={!open} data-leaving={open ? undefined : ''}
      className="hello fixed inset-0 z-30 flex flex-col overflow-y-auto bg-bone px-side pt-6 pb-[max(1.5rem,env(safe-area-inset-bottom))] text-center text-ink">
      <Ways unreachable={unreachable} onBegun={onBegun} />
    </section>
  )
}

function Ways({ unreachable, onBegun }: { unreachable: boolean; onBegun: (opening: Opening) => void }) {
  const { voice } = useServices()
  const face = useRef<HTMLElement>(null)
  const begin = useBeginMeeting()
  const skip = useSkipMeeting()
  const [busy, setBusy] = useState(false)
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  async function run(what: () => Promise<unknown>) {
    if (busy) return
    setBusy(true)
    await what()
    if (mounted.current) setBusy(false)
  }

  async function talk(ability: VoiceAbility) {
    voice.preparePlayback(ability.sample_rate) // the press wakes the sound for the first line
    // While voice still loads there is nothing to listen with yet: only the permission is asked for.
    const on = ability.listen
      ? (await handsFree.start(voice, ability.streaming === true)) === 'on'
      : await mayListen()
    if (!await begin(onBegun, on ? 'talk' : 'type')) handsFree.stop()
  }

  return (
    <>
      <div className="m-auto flex flex-col items-center gap-3 py-6">
        <span className="hello-face mb-5" aria-hidden="true">
          <SplashFace ref={face} fieldId={MESSAGE_FIELD_ID} away={false} />
        </span>
        <h1 id="hello" className="font-display text-display text-balance">Hi, I’m Splash.</h1>
        <p className="text-title font-normal text-ink-muted">What should I call you?</p>
        <div className="mt-4">
          <TalkOrType busy={busy} onTalk={(ability) => void run(() => talk(ability))}
            onType={() => void run(() => begin(onBegun, 'type'))} />
        </div>
        {unreachable && (
          <p role="status" className="text-meta text-ink-muted">Can't reach Splash on this Mac. Is it running?</p>
        )}
      </div>
      <button type="button" disabled={busy} onClick={() => void run(skip)}
        className="min-h-11 cursor-pointer self-center rounded-full px-4 text-row font-medium text-ink-muted hover:text-ink">
        Look around on my own
      </button>
    </>
  )
}
