import { useQuery } from '@tanstack/react-query'
import type { VoiceAbility } from '../core/api'
import { FILLED, QUIET } from '../core/hand'
import { useServices, voiceQuery } from '../services'
import { MicIcon } from './Icons'

/**
 * The two ways to begin the first meeting. Where Splash can not listen there is only Type,
 * and it is ink.
 */
export function TalkOrType({ busy, onTalk, onType }: {
  busy: boolean
  onTalk: (ability: VoiceAbility) => void
  onType: () => void
}) {
  const { api } = useServices()
  const { data: ability, isPending } = useQuery(voiceQuery(api))
  const talks = ability !== undefined && (ability.listen || ability.state === 'loading')
  return (
    <div className={`flex flex-wrap gap-2.5 ${isPending ? 'invisible' : ''}`}>
      {talks && (
        <button type="button" disabled={busy} onClick={() => onTalk(ability)} className={`${FILLED} gap-2 px-6`}>
          <MicIcon />Talk
        </button>
      )}
      <button type="button" disabled={busy} onClick={onType} className={`${talks ? QUIET : FILLED} px-6`}>
        Type
      </button>
    </div>
  )
}
