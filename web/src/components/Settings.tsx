import { useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { Radio } from '@base-ui/react/radio'
import { RadioGroup } from '@base-ui/react/radio-group'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { ModelInfo, Models } from '../core/types'
import { useServices } from '../services'
import { CloseIcon, SettingsIcon } from './Icons'

const MODELS_KEY = ['models']
/** How often the status is read while a model loads, in ms. */
const LOADING_POLL_MS = 1000

const UNREACHABLE = "Can't reach the model server."
const LINES = {
  busy: 'Wait for the answer to finish, or stop it, then switch.',
  failed: "Couldn't switch models.",
}

/** "4.4B · 3.5 GB": the parameters, then the size on disk in GB with one decimal. */
function modelDetails(model: ModelInfo): string {
  const size = model.size_bytes === null ? null : `${(model.size_bytes / 1e9).toFixed(1)} GB`
  return [model.parameters, size, model.tools ? null : "can't use tools"]
    .filter((part) => part !== null)
    .join(' · ')
}

/**
 * The Settings button of the chats panel's foot, and the dialog it opens. Escape, the
 * close button or a press outside closes it, and focus goes back to the button.
 */
export function SettingsButton() {
  return (
    <Dialog.Root>
      <Dialog.Trigger
        aria-label="Settings"
        className="flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink"
      >
        <SettingsIcon />
      </Dialog.Trigger>
      <Dialog.Portal>
        {/* Opened from the chats sheet the dialog is nested, and a nested backdrop is only
            drawn when forced. */}
        <Dialog.Backdrop
          forceRender
          className="fixed inset-0 bg-bone/80 transition-opacity duration-(--motion-base) ease-out data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:opacity-0"
        />
        {/* Drawn and moved as the delete dialog is. */}
        <Dialog.Popup className="fixed top-1/2 left-1/2 flex max-h-[calc(100dvh-2rem)] w-[min(26rem,100%-2rem)] -translate-x-1/2 -translate-y-1/2 flex-col gap-5 overflow-y-auto rounded-panel border border-rule bg-paper p-6 text-ink transition-[opacity,scale] duration-(--motion-base) ease-out data-ending-style:scale-96 data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:scale-96 data-starting-style:opacity-0">
          <div className="-mt-2 -mr-2 flex items-center justify-between gap-3">
            <Dialog.Title className="font-display text-panel-title">Settings</Dialog.Title>
            <Dialog.Close
              aria-label="Close"
              className="flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink"
            >
              <CloseIcon />
            </Dialog.Close>
          </div>
          <ModelSection />
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

/**
 * The models as a radio group. Picking one switches to it at once; its row says
 * "Loading…" while the status reads waking. A refused switch puts the selection back.
 */
function ModelSection() {
  const { api } = useServices()
  const queryClient = useQueryClient()
  // Read each time the dialog opens: the dialog's content is mounted only while it shows.
  const models = useQuery({ queryKey: MODELS_KEY, queryFn: api.models, retry: false })
  // The status, read again about once a second while it is waking. `round` counts the
  // switches made here, so each switch reads the status afresh.
  const [round, setRound] = useState(0)
  const { data: status } = useQuery({
    queryKey: ['status', 'settings', round],
    queryFn: api.status,
    refetchInterval: (query) => (query.state.data?.model === 'waking' ? LOADING_POLL_MS : false),
    gcTime: 0,
  })
  const [picked, setPicked] = useState<string | null>(null)
  const [line, setLine] = useState<keyof typeof LINES | null>(null)

  const current = models.data?.current
  const selected = picked ?? current
  // Right after a switch, before its first status read, the model is waking.
  const waking = status ? status.model === 'waking' : round > 0
  const loadingRow = picked ?? (waking ? current : undefined)

  async function pick(name: string) {
    if (name === selected) return
    setPicked(name)
    setLine(null)
    try {
      if ((await api.setModel(name)) === 'busy') {
        setLine('busy')
      } else {
        queryClient.setQueryData<Models>(MODELS_KEY, (data) => data && { ...data, current: name })
        setRound((r) => r + 1)
      }
    } catch {
      setLine('failed')
      void queryClient.invalidateQueries({ queryKey: MODELS_KEY })
    }
    setPicked(null)
  }

  const unreachable = models.isError || status?.model === 'unreachable'

  return (
    <section aria-labelledby="settings-model" className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <h3 id="settings-model" className="font-display text-title">
          Model
        </h3>
        <p className="text-meta text-ink-muted">
          The model that answers. Splash was built and measured on Spark; another model may use its tools less
          reliably.
        </p>
      </div>
      {models.data && (
        <RadioGroup
          aria-labelledby="settings-model"
          value={selected}
          onValueChange={(value) => void pick(value as string)}
          className="-mx-3 flex flex-col gap-0.5"
        >
          {models.data.models.map((model) => (
            <label
              key={model.name}
              className={`flex min-h-11 items-center gap-3 rounded-row px-3 py-2 ${
                model.name === selected ? 'bg-tint' : ''
              } ${model.tools ? 'cursor-pointer' : 'cursor-default'}`}
            >
              <Radio.Root
                value={model.name}
                disabled={!model.tools}
                className="flex size-4.5 shrink-0 items-center justify-center rounded-full border border-ink-muted data-checked:border-ink data-disabled:opacity-60"
              >
                <Radio.Indicator className="size-2.5 rounded-full bg-ink" />
              </Radio.Root>
              <span className={`flex min-w-0 flex-1 flex-col ${model.tools ? '' : 'opacity-60'}`}>
                <span className="text-row font-medium wrap-anywhere">{model.name}</span>
                <span className="text-meta text-ink-muted">{modelDetails(model)}</span>
              </span>
              {model.name === loadingRow && (
                <span className="shrink-0 text-meta text-ink-muted">Loading…</span>
              )}
            </label>
          ))}
        </RadioGroup>
      )}
      {(line || unreachable) && (
        <p role="alert" className="text-meta text-ink-muted">
          {line ? LINES[line] : UNREACHABLE}
        </p>
      )}
    </section>
  )
}
