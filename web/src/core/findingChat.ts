import type { FindingReply } from './api'
import type { Finding, Morning, MorningAction } from './day'

export interface Exchange extends FindingReply {
  question: string
  update?: string
}

/** Send one preceding owner report only in reply to an explicit clarification. */
export function priorReport(record: Finding['record'], turns: Exchange[]) {
  const last = turns.at(-1)
  return record && last?.clarify ? last.question : undefined
}

/** Only the open Island holds these turns. A recall can quote what the user
 * actually typed, but it never adds a report to the saved note's sources. */
export function appendExchange(turns: Exchange[], record: Finding['record'], question: string, reply: FindingReply): Exchange[] {
  const turn: Exchange = { ...reply, question }
  if (record && reply.record_reply === 'stop') return [turn]
  if (record && reply.record_reply === 'recall') {
    const latest = turns.findLast(t => t.record_reply === 'update' && !t.clarify)
    turn.update = latest?.reviewed_text ?? latest?.question
  }
  // A failed Keep restores the reviewed words and removes the latest turn.
  // Don't attach the first fragment a second time when the user tries again.
  const last = turns.at(-1)
  if (last?.clarify) return [...turns.slice(0, -1), { ...last, clarify: null, record_reply: null }, turn]
  return [...turns, turn]
}

/** Consent applies to the last visible report, never a draft or an older turn. */
export type KeepUpdate = Extract<MorningAction, { action: 'keep_update' }>

export function keepUpdate(finding: Finding, turns: Exchange[]): KeepUpdate | null {
  const turn = turns.at(-1)
  if (!finding.record || turn?.record_reply !== 'update' || turn.clarify || !turn.can_keep || !turn.keep_token) return null
  return {
    action: 'keep_update', finding_id: finding.id, version: finding.version,
    update_text: turn.reviewed_text ?? turn.question, keep_token: turn.keep_token,
  }
}

/** Never carry an unconfirmed report into a new revision or changed source. */
export function recoverReport(action: KeepUpdate, revision: number, current?: Morning | null) {
  if (!current || current.revision !== revision) return null
  const same = current.findings?.some(f => f.record && f.id === action.finding_id && f.version === action.version)
  return same ? action.update_text : null
}
