import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Capture } from '../core/capture'
import { FILLED, QUIET } from '../core/hand'
import { handsFree } from '../core/handsfree'
import { useServices, voiceQuery, type Opening } from '../services'
import { afterTransitions } from '../theme/motion'
import { MESSAGE_FIELD_ID } from './Composer'
import { MicIcon } from './Icons'
import { SplashFace } from './Splash'
import { useBeginMeeting, useSkipMeeting } from './useMeeting'

/** Whether the microphone may be used, asked for on this press; it is closed again. */
async function allowed(): Promise<boolean> {
  const device = new Capture()
  const started = await device.start()
  device.close()
  return started === 'on'
}

/**
 * The first meeting's hello, over the whole window: Splash, its first line, and the two
 * ways to answer it, or none. Talk asks for the microphone first, so the talk begins
 * hands-free; refused, the same chat begins by typing. Where Splash can not listen there is
 * only Type. Once it is decided the hello fades out over what is under it.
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
  const { api, voice } = useServices()
  const { data: ability, isPending } = useQuery(voiceQuery(api))
  const face = useRef<HTMLElement>(null)
  const begin = useBeginMeeting()
  const skip = useSkipMeeting()
  const [busy, setBusy] = useState(false)
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])
  const talks = ability?.listen === true || ability?.state === 'loading'

  async function run(what: () => Promise<unknown>) {
    if (busy) return
    setBusy(true)
    await what()
    if (mounted.current) setBusy(false)
  }

  async function talk() {
    voice.preparePlayback(ability?.sample_rate ?? null) // the press wakes the sound for the first line
    // While voice still loads there is nothing to listen with yet: only the permission is asked for.
    const on = ability?.listen
      ? (await handsFree.start(voice, ability.streaming === true)) === 'on'
      : await allowed()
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
        <div className={`mt-4 flex flex-wrap justify-center gap-2.5 ${isPending ? 'invisible' : ''}`}>
          {talks && (
            <button type="button" disabled={busy} onClick={() => void run(talk)} className={`${FILLED} gap-2 px-6`}>
              <MicIcon />Talk
            </button>
          )}
          <button type="button" disabled={busy} onClick={() => void run(() => begin(onBegun, 'type'))}
            className={`${talks ? QUIET : FILLED} px-6`}>
            Type
          </button>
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
