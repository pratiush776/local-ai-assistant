export interface PreparationChoices {
  enabled: boolean
  knowledge: boolean
  topics: string[]
  hour: number
}

export interface Preparation extends PreparationChoices {
  epoch?: number
  state: 'off' | 'idle' | 'running' | 'ready' | 'partial' | 'failed'
  checked_at: string | null
  count: number
  projects: { key: string; action: string; done: boolean; next_step: string | null }[]
}

/** Only explicit topic saves may include unsaved text. Switches and time
 * changes must never inadvertently grant a new search. */
export function choices(value: Preparation, edits: Partial<PreparationChoices>): PreparationChoices {
  const { enabled, knowledge, topics, hour } = value
  return { enabled, knowledge, topics, hour, ...edits }
}

export function parseTopics(raw: string): string[] | undefined {
  const lines = raw.split('\n').map(line => line.trim()).filter(Boolean)
  if (lines.length > 3 || lines.some(line => line.length < 3 || line.length > 100)) return
  if (new Set(lines.map(line => line.toLowerCase())).size !== lines.length) return
  return lines
}
