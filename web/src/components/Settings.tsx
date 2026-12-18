import { useEffect, useId, useRef, useState, useSyncExternalStore, type FormEvent, type ReactNode } from 'react'
import { AlertDialog } from '@base-ui/react/alert-dialog'
import { Dialog } from '@base-ui/react/dialog'
import { Menu } from '@base-ui/react/menu'
import { Radio } from '@base-ui/react/radio'
import { RadioGroup } from '@base-ui/react/radio-group'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, type VoiceAbility } from '../core/api'
import { REFUSED_LINE } from '../core/apps'
import {
  allowLabel,
  CLIENT_FROM,
  CLIENT_MISSING,
  clientGiven,
  clientRefusedLine,
  connectionLine,
  SAME_ACCOUNT,
  takesAnotherClient,
} from '../core/connections'
import { SPOKEN_REPLIES } from '../core/replies'
import type {
  Connection,
  FeatureName,
  Features,
  ModelInfo,
  Models,
  ModelState,
  OAuthClient,
  Settings,
  SpokenReplies,
  VoicePace,
} from '../core/types'
import { permission } from '../core/voice'
import {
  connectionsQuery,
  featuresQuery,
  gmailSignedOut,
  settingsQuery,
  statusQuery,
  switchFeature,
  useServices,
  useVoice,
  voiceQuery,
} from '../services'
import { POPUP_MOTION } from '../theme/motion'
import { ROW_HOVER } from '../theme/panel'
import { rem } from '../theme/rem'
import { chooseTheme, chosenTheme, subscribeTheme, type ThemeChoice } from '../theme/theme'
import { MENU_ITEM } from './ChatMenu'
import { ChevronIcon, CloseIcon, SettingsIcon, TickIcon } from './Icons'
import { FIELD } from './RowEdit'
import { openSettings, SETTINGS_DOOR } from './settingsDoor'
import { SwitchRow } from './SwitchRow'
import { TodaySection } from './TodaySection'
import { StorageSection } from './Storage'

/** The sections, in the order the dialog lists them. */
const SECTIONS = [
  {
    id: 'appearance',
    title: 'Appearance',
    description: 'How Splash looks on this device.',
  },
  {
    id: 'model',
    title: 'Model',
    description: 'The model that answers you, and writes your memories in the background.',
  },
  {
    id: 'voice',
    title: 'Voice',
    description: 'How Splash listens and speaks.',
  },
  {
    id: 'pictures',
    title: 'Pictures',
    description: 'How Splash creates and edits pictures.',
  },
  {
    id: 'connections',
    title: 'Connections',
    description: 'The services Splash reads for you.',
  },
  { id: 'today', title: 'Today', description: 'How Splash prepares suggestions for your day.' },
  { id: 'storage', title: 'Storage', description: '' },
  { id: 'about', title: 'About', description: 'This copy of Splash.' },
] as const

export type SectionId = (typeof SECTIONS)[number]['id']

const MODELS_KEY = ['models']
/** How often a read is made again while something loads or signs in, in ms. */
const POLL_MS = 1000

const button =
  'min-h-11 shrink-0 cursor-pointer rounded-full px-5 text-row font-semibold disabled:cursor-default disabled:opacity-60'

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
      <SettingsPopup first="appearance" />
    </Dialog.Root>
  )
}

/**
 * The dialog `openSettings` opens: the same as the Settings button's, on the section asked
 * for. The shell holds it, where the page always is.
 */
export function SettingsDoor() {
  return (
    <Dialog.Root handle={SETTINGS_DOOR}>
      {({ payload }) => <SettingsPopup first={payload ?? 'appearance'} />}
    </Dialog.Root>
  )
}

/** A link in a line that opens Settings on Connections (underlined ink, as a link is). */
export function ConnectionsLink({ children }: { children: ReactNode }) {
  return (
    <button
      type="button"
      onClick={() => openSettings('connections')}
      className="cursor-pointer text-ink underline underline-offset-2"
    >
      {children}
    </button>
  )
}

/** The Settings dialog, open on the section `first`. */
function SettingsPopup({ first }: { first: SectionId }) {
  return (
    <>
      <Dialog.Portal>
        {/* Opened from the chats sheet the dialog is nested, and a nested backdrop is only
            drawn when forced. */}
        <Dialog.Backdrop
          forceRender
          className="fixed inset-0 bg-bone/80 transition-opacity duration-(--motion-base) ease-out data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:opacity-0"
        />
        {/* Drawn and moved as the delete dialog is; wider, and of a fixed height, where the
            section list sits beside the section. */}
        <Dialog.Popup
          initialFocus={() => first === 'storage' ? document.getElementById('settings-storage') : true}
          className={`fixed top-1/2 left-1/2 flex max-h-[calc(100dvh-2rem)] w-[min(26rem,100%-2rem)] -translate-x-1/2 -translate-y-1/2 flex-col gap-5 overflow-y-auto rounded-panel border border-rule bg-paper p-6 text-ink transition-[opacity,scale] duration-(--motion-base) ease-out data-ending-style:scale-96 data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:scale-96 data-starting-style:opacity-0 min-[40em]:h-[min(44rem,100dvh-2rem)] min-[40em]:w-[min(54rem,100%-2rem)] min-[40em]:overflow-hidden`}
        >
          <div className="-mt-2 -mr-2 flex items-center justify-between gap-3">
            <Dialog.Title className="font-display text-panel-title">Settings</Dialog.Title>
            <Dialog.Close
              aria-label="Close"
              className="flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink"
            >
              <CloseIcon />
            </Dialog.Close>
          </div>
          <SettingsBody first={first} />
        </Dialog.Popup>
      </Dialog.Portal>
    </>
  )
}

/**
 * The section list and the sections: beside each other from a window 40em wide (in `em`, so
 * zoom moves it too), one page of all sections under it. It opens on `first`: shown beside the
 * list, or scrolled to on the one page.
 */
function SettingsBody({ first }: { first: SectionId }) {
  const [shown, setShown] = useState<SectionId>(first)
  const content = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (first !== SECTIONS[0].id) document.getElementById(`settings-${first}`)?.scrollIntoView({ block: 'start' })
  }, [first])
  const sections: Record<SectionId, ReactNode> = {
    appearance: <AppearanceSection />,
    model: <ModelSection />,
    voice: <VoiceSection />,
    pictures: <PicturesSection />,
    connections: <ConnectionsSection />,
    today: <TodaySection />,
    storage: <StorageSection selected={shown === 'storage'} />,
    about: <AboutSection />,
  }

  return (
    <div
      className={`flex flex-col gap-8 min-[40em]:grid min-[40em]:min-h-0 min-[40em]:flex-1 min-[40em]:grid-cols-[10rem_minmax(0,1fr)] min-[40em]:gap-6`}
    >
      <nav aria-label="Settings sections" className={`hidden min-h-0 flex-col gap-0.5 overflow-y-auto min-[40em]:flex`}>
        {SECTIONS.map((section) => (
          <button
            key={section.id}
            type="button"
            aria-current={shown === section.id ? 'true' : undefined}
            onClick={() => {
              setShown(section.id)
              content.current?.scrollTo({ top: 0 })
            }}
            className={`flex min-h-11 cursor-pointer items-center rounded-row px-3 text-start text-row ${
              shown === section.id ? 'bg-tint font-semibold' : `font-medium ${ROW_HOVER}`
            }`}
          >
            {section.title}
          </button>
        ))}
      </nav>
      {/* Scrolled on its own beside the list, so it clips what it holds: it reaches further
          out, and is padded back, by 0.75rem each side for the rows that reach out as far
          (`rows`) and the focus rings at its sides, and by 0.375rem at the end, past where a
          focus ring reaches at the smallest root size. */}
      <div
        ref={content}
        className={`flex flex-col gap-8 min-[40em]:-mx-3 min-[40em]:-mb-1.5 min-[40em]:min-h-0 min-[40em]:overflow-y-auto min-[40em]:px-3 min-[40em]:pb-1.5`}
      >
        {SECTIONS.map((section) => (
          <section
            key={section.id}
            aria-labelledby={`settings-${section.id}`}
            className={`flex flex-col gap-3 ${section.id === 'storage' ? '-mx-3 rounded-panel bg-bone px-4 py-5 min-[40em]:p-6' : ''} ${shown === section.id ? '' : 'min-[40em]:hidden'}`}
          >
            <div className="flex flex-col gap-1">
              <h3 tabIndex={section.id === 'storage' ? -1 : undefined} id={`settings-${section.id}`} className={section.id === 'storage' ? 'scroll-mt-7 font-display text-[1.5rem] font-bold tracking-tight' : 'font-display text-title'}>
                {section.title}
              </h3>
              {section.description && <p className="text-meta text-ink-muted">{section.description}</p>}
            </div>
            {sections[section.id]}
          </section>
        ))}
      </div>
    </div>
  )
}

/** One choice of a radio group: the radio, then what it says, then anything at its end. */
function RadioRow({
  value,
  selected,
  disabled = false,
  end,
  children,
}: {
  value: string
  selected: boolean
  disabled?: boolean
  end?: ReactNode
  children: ReactNode
}) {
  return (
    <label
      className={`flex min-h-11 items-center gap-3 rounded-row px-3 py-2 ${selected ? 'bg-tint' : ''} ${
        disabled ? 'cursor-default' : 'cursor-pointer'
      }`}
    >
      <Radio.Root
        value={value}
        disabled={disabled}
        className="flex size-4.5 shrink-0 items-center justify-center rounded-full border border-ink-muted data-checked:border-ink data-disabled:opacity-60"
      >
        <Radio.Indicator className="size-2.5 rounded-full bg-ink" />
      </Radio.Root>
      <span className={`flex min-w-0 flex-1 flex-col ${disabled ? 'opacity-60' : ''}`}>
        {children}
      </span>
      {end}
    </label>
  )
}

/** The rows reach 0.75rem out each side, so a row's radio lines up with the heading. */
const rows = 'flex flex-col gap-0.5 -mx-3'

/** A line that says something did not work. */
function Problem({ children }: { children: ReactNode }) {
  return (
    <p role="alert" className="text-meta text-ink-muted">
      {children}
    </p>
  )
}

// ---------- Appearance ----------

const THEMES: { value: ThemeChoice; label: string }[] = [
  { value: 'light', label: 'Light' },
  { value: 'dark', label: 'Dark' },
  { value: 'system', label: 'Match the Mac' },
]

function AppearanceSection() {
  const choice = useSyncExternalStore(subscribeTheme, chosenTheme)
  return (
    <Choice
      id="settings-theme"
      label="Theme"
      value={choice}
      choices={THEMES}
      onChoose={(value) => chooseTheme(value as ThemeChoice)}
    />
  )
}

// ---------- Model ----------

const MODEL_LINES = {
  busy: 'Wait for the answer to finish, or stop it, then switch.',
  failed: "Couldn't switch models.",
}
const UNREACHABLE = "Can't reach the model server."

/**
 * "4.4B · 3.5 GB · ": the parameters, the size on disk in GB with one decimal and "can't
 * use tools", those known, each ending in the dot that leads to the model's own name.
 */
function modelDetails(model: ModelInfo): string {
  const size = model.size_bytes === null ? null : `${(model.size_bytes / 1e9).toFixed(1)} GB`
  return [model.parameters, size, model.tools ? null : "can't use tools"]
    .filter((part) => part !== null)
    .map((part) => `${part} · `)
    .join('')
}

/**
 * The models as a radio group. Picking one switches to it at once; its row says
 * "Loading…" while the status reads waking. A refused switch puts the selection back.
 */
function ModelSection() {
  const { api } = useServices()
  const queryClient = useQueryClient()
  // Read each time the dialog opens: the dialog's content is mounted only while it shows.
  const models = useQuery({
    queryKey: MODELS_KEY,
    queryFn: api.models,
    retry: false,
  })
  // The status, read again about once a second while it is waking. `round` counts the
  // switches made here, so each switch reads the status afresh.
  const [round, setRound] = useState(0)
  const { data: status } = useQuery({
    queryKey: ['status', 'settings', round],
    queryFn: api.status,
    refetchInterval: (query) => (query.state.data?.model === 'waking' ? POLL_MS : false),
    gcTime: 0,
  })
  const [picked, setPicked] = useState<string | null>(null)
  const [line, setLine] = useState<keyof typeof MODEL_LINES | null>(null)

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
    <>
      {models.data && (
        <RadioGroup
          aria-labelledby="settings-model"
          value={selected}
          onValueChange={(value) => void pick(value as string)}
          className={rows}
        >
          {models.data.models.map((model) => (
            <RadioRow
              key={model.name}
              value={model.name}
              selected={model.name === selected}
              disabled={!model.tools}
              end={
                model.name === loadingRow && (
                  <span className="shrink-0 text-meta text-ink-muted">Loading…</span>
                )
              }
            >
              <span className="text-row font-medium wrap-break-word">{model.label}</span>
              <span className="text-meta text-ink-muted">
                {modelDetails(model)}
                <span className="wrap-anywhere">{model.name}</span>
              </span>
            </RadioRow>
          ))}
        </RadioGroup>
      )}
      {(line || unreachable) && <Problem>{line ? MODEL_LINES[line] : UNREACHABLE}</Problem>}
    </>
  )
}

// ---------- Voice ----------

const REPLY_LABELS: Record<SpokenReplies, string> = {
  spoken: 'When I speak',
  always: 'Always',
  never: 'Never',
}
const REPLIES = SPOKEN_REPLIES.map((value) => ({ value, label: REPLY_LABELS[value] }))

const MICROPHONE: Record<PermissionState | 'unknown', string> = {
  granted: 'Allowed',
  denied: "Blocked: allow it for this page in the browser's settings",
  prompt: 'Not asked yet: hold the microphone button once',
  unknown: 'Not asked yet: hold the microphone button once',
}

/** Pace "Normal" is the voice's own (`null`); the menu names it with a word of its own. */
const NORMAL_PACE = 'normal'

const PACE_LABELS: Record<VoicePace | typeof NORMAL_PACE, string> = {
  slow: 'Slower',
  normal: 'Normal',
  fast: 'Faster',
}

const capitalised = (word: string) => word.charAt(0).toUpperCase() + word.slice(1)

const NOT_SET_UP = 'Not set up on this Mac.'
const SWITCH_LINES = {
  busy: 'Splash is answering. Try again in a moment.',
  failed: "Couldn't save that.",
}

/**
 * Switches a feature: the switch moves at once and is put back when the backend does not
 * take it, with a line that says why, until a change is taken.
 */
function useSwitchFeature(name: FeatureName) {
  const { api } = useServices()
  const queryClient = useQueryClient()
  const [line, setLine] = useState<keyof typeof SWITCH_LINES | null>(null)

  async function flip(on: boolean) {
    setLine(await switchFeature(queryClient, api, name, on))
  }

  return { flip, line: line && SWITCH_LINES[line] }
}

/** The breathing amber dot and "Loading…", while voice loads. */
function Loading() {
  return (
    <span className="flex items-center gap-2">
      <span
        aria-hidden="true"
        className="size-2.5 shrink-0 animate-breathe rounded-full bg-amber motion-reduce:animate-none"
      />
      Loading…
    </span>
  )
}

/**
 * The Voice switch, then the voice's own rows: shown while voice is ready; shown dimmed,
 * and out of reach, while it loads or is away (those of the spoken answers, which this Mac
 * lists whenever it can speak); hidden while it is off, failed or not set up.
 */
function VoiceSection() {
  const { api } = useServices()
  const { data: features, isError } = useQuery(featuresQuery(api))
  const { data: ability } = useQuery(voiceQuery(api))
  const { flip, line } = useSwitchFeature('voice')
  if (isError && !features) return <Problem>Can't reach Splash on this Mac.</Problem>
  if (!features || !ability) return null
  const { installed, on, state } = features.voice
  const waiting = state === 'loading' || state === 'away'

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-col gap-1">
        <SwitchRow
          id="settings-voice-switch"
          label="Voice"
          line={
            !installed ? (
              NOT_SET_UP
            ) : state === 'loading' ? (
              <Loading />
            ) : state === 'away' ? (
              'Away during a video'
            ) : (
              'Splash listens and speaks, on this Mac.'
            )
          }
          checked={installed && on}
          disabled={!installed}
          onCheckedChange={(next) => void flip(next)}
        />
        {state === 'failed' && (
          <Problem>Voice couldn't start. Switch it off and on to try again.</Problem>
        )}
        {line && <Problem>{line}</Problem>}
      </div>
      {state === 'ready' && (ability.speak || ability.listen) && (
        <div className="flex flex-col gap-5">
          {ability.speak && <SpokenReplies />}
          {ability.speak && <SpeakingVoice ability={ability} />}
          {ability.listen && <Microphone />}
        </div>
      )}
      {waiting && ability.sample_rate !== null && (
        <div inert className="flex flex-col gap-5 opacity-45">
          <SpokenReplies />
          <SpeakingVoice ability={ability} />
        </div>
      )}
    </div>
  )
}

/**
 * Saves a change to the settings at once: shown as made, put back if the backend does not
 * take it. Resolves whether it was taken; `failed` says the last one was not.
 */
function useSaveSettings() {
  const { api } = useServices()
  const queryClient = useQueryClient()
  const key = settingsQuery(api).queryKey
  const [failed, setFailed] = useState(false)

  async function save(change: Partial<Settings>): Promise<boolean> {
    const before = queryClient.getQueryData<Settings>(key)
    setFailed(false)
    if (before) queryClient.setQueryData<Settings>(key, { ...before, ...change })
    try {
      queryClient.setQueryData<Settings>(key, await api.saveSettings(change))
      return true
    } catch {
      queryClient.setQueryData<Settings | undefined>(key, before)
      setFailed(true)
      return false
    }
  }

  return { save, failed }
}

/** Which answers are read aloud; saved by the backend, applied by the page as it sends. */
function SpokenReplies() {
  const { api } = useServices()
  const { data: settings } = useQuery(settingsQuery(api))
  const { save, failed } = useSaveSettings()
  const choice = settings?.spoken_replies ?? 'spoken'

  return (
    <div className="flex flex-col gap-1">
      <Choice
        id="settings-spoken"
        label="Spoken replies"
        value={choice}
        choices={REPLIES}
        onChoose={(value) => void save({ spoken_replies: value as SpokenReplies })}
      />
      {failed && <Problem>Couldn't save that.</Problem>}
    </div>
  )
}

/**
 * The voice answers are read in: one of the backend's voices, a style and a pace, each a
 * small menu. A choice is saved at once and, once saved, the sample line plays in it;
 * "Hear it" plays it again, and is Stop while anything is being said.
 */
function SpeakingVoice({ ability }: { ability: VoiceAbility }) {
  const { api, voice } = useServices()
  const { speaking } = useVoice()
  const { data: settings } = useQuery(settingsQuery(api))
  const { save, failed } = useSaveSettings()
  if (!settings) return null
  const rate = ability.sample_rate

  async function choose(change: Partial<Settings>) {
    if (await save(change)) void voice.preview(rate)
  }

  const voices = ability.voices.map((v) => ({ value: v.name, label: v.label }))
  const styles = ability.styles.map((style) => ({ value: style, label: capitalised(style) }))
  const paces = (['slow', NORMAL_PACE, 'fast'] as const)
    .filter((pace) => pace === NORMAL_PACE || ability.paces.includes(pace))
    .map((pace) => ({ value: pace, label: PACE_LABELS[pace] }))

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <Choice
          id="settings-voice"
          label="Voice"
          value={settings.voice}
          choices={voices}
          onChoose={(name) => void choose({ voice: name })}
        />
        <Choice
          id="settings-style"
          label="Style"
          value={settings.voice_style}
          choices={styles}
          onChoose={(style) => void choose({ voice_style: style })}
        />
        <Choice
          id="settings-pace"
          label="Pace"
          value={settings.voice_pace ?? NORMAL_PACE}
          choices={paces}
          onChoose={(pace) =>
            void choose({ voice_pace: pace === NORMAL_PACE ? null : (pace as VoicePace) })
          }
        />
      </div>
      {/* Both words share one cell, so the button keeps its width as it changes. */}
      <button
        type="button"
        onClick={() => (speaking ? voice.stopSpeaking() : void voice.preview(rate))}
        className={`${button} grid place-items-center self-start bg-tint text-ink`}
      >
        <span className={`col-start-1 row-start-1 ${speaking ? 'invisible' : ''}`}>Hear it</span>
        <span className={`col-start-1 row-start-1 ${speaking ? '' : 'invisible'}`}>Stop</span>
      </button>
      {failed && <Problem>Couldn't save that.</Problem>}
    </div>
  )
}

/**
 * One setting picked from a list: its name, then a quiet button showing the choice, which
 * opens the list as a small menu (the pattern of the island's Apps menu), the choice ticked.
 */
function Choice({
  id,
  label,
  value,
  choices,
  onChoose,
}: {
  id: string
  label: string
  value: string
  choices: { value: string; label: string }[]
  onChoose: (value: string) => void
}) {
  const shown = choices.find((choice) => choice.value === value)?.label ?? value
  return (
    <div className="flex min-h-11 items-center justify-between gap-3">
      <span id={id} className="text-row font-medium">
        {label}
      </span>
      <Menu.Root>
        <Menu.Trigger
          aria-labelledby={`${id} ${id}-value`}
          className="flex min-h-11 min-w-0 cursor-pointer items-center gap-2 rounded-full bg-tint ps-4 pe-3.5 text-row font-semibold text-ink"
        >
          <span id={`${id}-value`} className="truncate">
            {shown}
          </span>
          <ChevronIcon />
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Positioner
            side="bottom"
            align="end"
            sideOffset={() => rem(0.25)}
            collisionPadding={rem(0.75)}
          >
            <Menu.Popup
              aria-labelledby={id}
              className={`flex max-h-(--available-height) w-44 flex-col overflow-y-auto rounded-row border border-rule bg-paper py-1 text-ink ${POPUP_MOTION}`}
            >
              <Menu.RadioGroup
                value={value}
                onValueChange={(chosen: string) => {
                  if (chosen !== value) onChoose(chosen)
                }}
              >
                {choices.map((choice) => (
                  <Menu.RadioItem
                    key={choice.value}
                    value={choice.value}
                    closeOnClick
                    className={MENU_ITEM}
                  >
                    {choice.label}
                    <Menu.RadioItemIndicator className="ms-auto flex">
                      <TickIcon />
                    </Menu.RadioItemIndicator>
                  </Menu.RadioItem>
                ))}
              </Menu.RadioGroup>
            </Menu.Popup>
          </Menu.Positioner>
        </Menu.Portal>
      </Menu.Root>
    </div>
  )
}

/** The browser's permission for this page to use the microphone, read when shown. */
function Microphone() {
  const [state, setState] = useState<PermissionState | 'unknown' | null>(null)
  useEffect(() => {
    let current = true
    void permission().then((found) => {
      if (current) setState(found)
    })
    return () => {
      current = false
    }
  }, [])
  return (
    <div className="flex flex-col gap-1">
      <h4 className="text-row font-semibold">Microphone</h4>
      <p className="text-message">{state === null ? '' : MICROPHONE[state]}</p>
    </div>
  )
}

// ---------- Pictures ----------

function PicturesSection() {
  const { api } = useServices()
  const { data: features, isError } = useQuery(featuresQuery(api))
  const { data: settings } = useQuery(settingsQuery(api))
  const { save, failed } = useSaveSettings()
  const { flip, line } = useSwitchFeature('pictures')
  if (isError && !features) return <Problem>Can't reach Splash on this Mac.</Problem>
  if (!features) return null
  const { installed, on, generation, editing } = features.pictures
  const capability = generation === false
    ? 'Edit existing pictures on this Mac. Creating new pictures is unavailable.'
    : 'Create and edit pictures on this Mac.'
  return (
    <div className="flex flex-col gap-1">
      <SwitchRow
        id="settings-pictures-switch"
        label="Pictures"
        line={installed ? capability : NOT_SET_UP}
        checked={installed && on}
        disabled={!installed}
        onCheckedChange={(next) => void flip(next)}
      />
      {line && <Problem>{line}</Problem>}
      {generation && settings?.picture_quality && (
        <div className="mb-2">
          <Choice
            id="settings-picture-quality"
            label="Generation quality"
            value={settings.picture_quality}
            choices={[{ value: 'normal', label: 'Normal' }, { value: 'quick', label: 'Quick' }]}
            onChoose={value => void save({ picture_quality: value === 'quick' ? 'quick' : 'normal' })}
          />
          <p className="text-meta leading-relaxed text-ink-muted">
            Quick creates faster drafts. Ask for Normal or Quick in chat to override this choice. Splash chooses edit settings automatically.
          </p>
          {failed && <Problem>Couldn’t save that quality.</Problem>}
        </div>
      )}
      {installed && editing !== undefined && (
        <p className="max-w-prose text-meta leading-relaxed text-ink-muted">
          {editing
            ? 'Attach a photo and describe a change, or choose Edit on a picture in chat. Each edit makes a copy.'
            : 'You can make basic edits like rotating a picture. To change the scene or remove objects, set up the image editing model.'}
        </p>
      )}
      {features.video?.installed && (
        <p className="max-w-prose text-meta leading-relaxed text-ink-muted">
          Choose Animate on one picture and describe the motion. Video also works when Pictures is off.
        </p>
      )}
    </div>
  )
}

// ---------- Connections ----------

/** The Terminal command that gives a server its first sign-in, run once in Splash's folder. */
function Terminal({ name }: { name: string }) {
  return (
    <p className="text-meta text-ink-muted">
      One-time setup in Terminal:{' '}
      <code className="rounded-tail border border-rule px-1.5 wrap-anywhere text-ink">
        uv run connections login {name}
      </code>
    </p>
  )
}

/**
 * Each connection of this copy, its state and its actions. While a sign-in runs the list is
 * read about once a second (`connectionsQuery`). Splash takes up at once what is signed in,
 * widened or signed out here.
 */
function ConnectionsSection() {
  const { api, live, looks } = useServices()
  const queryClient = useQueryClient()
  const connectionsRead = connectionsQuery(api)
  const { data: connections, isError } = useQuery(connectionsRead)
  const [failed, setFailed] = useState<string | null>(null)

  function put(connection: Connection) {
    queryClient.setQueryData<Connection[]>(connectionsRead.queryKey, (list) =>
      list?.map((c) => (c.name === connection.name ? connection : c)),
    )
  }

  /** Keep the client typed for `name` and start its sign-in; the line to show when that failed. */
  async function setUp(name: string, client: OAuthClient): Promise<string | null> {
    setFailed(null)
    try {
      put(await api.signIn(name, client))
      return null
    } catch (error) {
      void queryClient.invalidateQueries({ queryKey: connectionsRead.queryKey })
      return clientRefusedLine(error)
    }
  }

  async function act(name: string, call: (name: string) => Promise<Connection>) {
    setFailed(null)
    try {
      put(await call(name))
      // Signed out of Gmail: nothing the page kept of the mailbox stays on it.
      if (call === api.signOut && name === 'gmail') void gmailSignedOut(queryClient, looks, live)
    } catch (error) {
      setFailed(error instanceof ApiError && error.error === 'busy' ? REFUSED_LINE.busy : "That didn't work. Try again.")
      void queryClient.invalidateQueries({ queryKey: connectionsRead.queryKey })
    }
  }

  if (isError) return <Problem>Can't reach Splash on this Mac.</Problem>
  if (!connections) return null
  if (connections.length === 0) {
    return (
      <div className="flex flex-col gap-1">
        <p className="text-message">No connections are set up in this copy of Splash.</p>
        <Terminal name="gmail" />
      </div>
    )
  }
  return (
    <div className="flex flex-col gap-4">
      {connections.map((connection) => (
        <ConnectionRow
          key={connection.name}
          connection={connection}
          onSignIn={() => void act(connection.name, api.signIn)}
          onSetUp={(client) => setUp(connection.name, client)}
          onAgain={() => void act(connection.name, api.signInAgain)}
          onCancel={() => void act(connection.name, api.cancelSignIn)}
          onSignOut={() => act(connection.name, api.signOut)}
        />
      ))}
      {failed && <Problem>{failed}</Problem>}
    </div>
  )
}

/**
 * One connection: its service, where it stands (`connectionLine`), and its actions.
 * Connected with less than this copy asks for: "Allow sending" (or what it
 * lacks), which signs in again in the browser while the earlier sign-in stays in use, and a
 * line to choose the same account. While it signs in: open the sign-in page again, or
 * cancel. Connected: "Sign out". Not set up: the client's form, whose "Save and sign in"
 * starts the first sign-in. Signed out, or a failed sign-in with its client kept: "Sign in"
 * with that client, or "Use a different client", which opens the form in its place.
 */
export function ConnectionRow({
  connection,
  onSignIn,
  onSetUp,
  onAgain,
  onCancel,
  onSignOut,
}: {
  connection: Connection
  onSignIn: () => void
  onSetUp: (client: OAuthClient) => Promise<string | null>
  onAgain: () => void
  onCancel: () => void
  onSignOut: () => Promise<void>
}) {
  const { service, state } = connection
  const allow = allowLabel(connection)
  const [replacing, setReplacing] = useState(false)
  const another = takesAnotherClient(connection)
  const asking = state === 'needs_setup' || (another && replacing)
  // The form closed with its Cancel: the focus goes back to the button that opened it.
  const different = useRef<HTMLButtonElement>(null)
  const wasReplacing = useRef(false)
  useEffect(() => {
    if (wasReplacing.current && !replacing) different.current?.focus()
    wasReplacing.current = replacing
  }, [replacing])
  return (
    <div role="group" aria-label={service} className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <div className="flex min-w-0 flex-1 basis-48 flex-col gap-0.5">
        <span className="text-row font-medium">{service}</span>
        <span className="text-meta text-ink-muted">{connectionLine(connection)}</span>
        {allow && <span className="text-meta text-ink-muted">{SAME_ACCOUNT}</span>}
        {connection.note && (
          <span role="status" className="text-meta text-ink-muted">
            {connection.note}
          </span>
        )}
      </div>
      {another && !asking && (
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={onSignIn} className={`${button} bg-tint text-ink`}>
            Sign in
          </button>
          <button type="button" ref={different} onClick={() => setReplacing(true)} className={`${button} text-ink`}>
            Use a different client
          </button>
        </div>
      )}
      {asking && (
        <ClientForm
          service={service}
          onSetUp={async (client) => {
            const line = await onSetUp(client)
            if (line === null) setReplacing(false)
            return line
          }}
          onClose={state === 'needs_setup' ? undefined : () => setReplacing(false)}
        />
      )}
      {allow && (
        <button type="button" onClick={onSignIn} className={`${button} bg-tint text-ink`}>
          {allow}
        </button>
      )}
      {state === 'signing_in' && (
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={onAgain} className={`${button} bg-tint text-ink`}>
            Open the sign-in page again
          </button>
          <button type="button" onClick={onCancel} className={`${button} text-ink`}>
            Cancel
          </button>
        </div>
      )}
      {state === 'connected' && <SignOut service={service} onSignOut={onSignOut} />}
    </div>
  )
}

/**
 * The OAuth client a connection signs in with: its Client ID and Client secret (hidden, and
 * offered to no password manager), where they come from, and "Save and sign in", which keeps
 * the client and starts the sign-in in the browser. Both values leave the page's state as they
 * are sent; what went wrong is said under the form. With `onClose` (a different client, over
 * the kept one) it opens with the focus in its first field, and has a Cancel.
 */
function ClientForm({
  service,
  onSetUp,
  onClose,
}: {
  service: string
  onSetUp: (client: OAuthClient) => Promise<string | null>
  onClose?: () => void
}) {
  const ids = useId()
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [line, setLine] = useState<string | null>(null)
  const [sending, setSending] = useState(false)

  async function send(event: FormEvent) {
    event.preventDefault()
    if (sending) return
    const client = clientGiven(clientId, clientSecret)
    if (client === null) {
      setLine(CLIENT_MISSING)
      return
    }
    setClientId('')
    setClientSecret('')
    setLine(null)
    setSending(true)
    const failed = await onSetUp(client)
    setSending(false)
    setLine(failed)
  }

  const labelled = 'text-meta font-medium text-ink-muted'
  return (
    <form
      onSubmit={(event) => void send(event)}
      aria-label={`${service} client`}
      aria-describedby={`${ids}-from`}
      className="flex min-w-0 basis-full flex-col gap-3"
    >
      <div className="flex flex-col gap-1.5">
        <label htmlFor={`${ids}-id`} className={labelled}>
          Client ID
        </label>
        <input
          id={`${ids}-id`}
          type="text"
          value={clientId}
          onChange={(event) => setClientId(event.target.value)}
          readOnly={sending}
          autoFocus={onClose !== undefined}
          autoComplete="off"
          autoCapitalize="off"
          autoCorrect="off"
          spellCheck={false}
          className={FIELD}
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor={`${ids}-secret`} className={labelled}>
          Client secret
        </label>
        <input
          id={`${ids}-secret`}
          type="password"
          value={clientSecret}
          onChange={(event) => setClientSecret(event.target.value)}
          readOnly={sending}
          autoComplete="off"
          className={FIELD}
        />
      </div>
      <p id={`${ids}-from`} className="text-meta text-ink-muted">
        {CLIENT_FROM}
      </p>
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={sending} className={`${button} bg-tint text-ink`}>
          Save and sign in
        </button>
        {onClose && (
          <button type="button" disabled={sending} onClick={onClose} className={`${button} text-ink`}>
            Cancel
          </button>
        )}
      </div>
      {line && <Problem>{line}</Problem>}
    </form>
  )
}

/** Sign out, asked first in the house confirm pattern; Cancel and Escape change nothing. */
function SignOut({ service, onSignOut }: { service: string; onSignOut: () => Promise<void> }) {
  const [open, setOpen] = useState(false)
  const [sending, setSending] = useState(false)
  return (
    <AlertDialog.Root
      open={open}
      onOpenChange={(next) => {
        if (!next && sending) return
        setOpen(next)
      }}
    >
      <AlertDialog.Trigger className={`${button} bg-tint text-ink`}>Sign out</AlertDialog.Trigger>
      <AlertDialog.Portal>
        <AlertDialog.Backdrop
          forceRender
          className="fixed inset-0 bg-bone/80 transition-opacity duration-(--motion-base) ease-out data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:opacity-0"
        />
        <AlertDialog.Popup className="fixed top-1/2 left-1/2 flex max-h-[calc(100dvh-2rem)] w-[min(26rem,100%-2rem)] -translate-x-1/2 -translate-y-1/2 flex-col gap-5 overflow-y-auto rounded-panel border border-rule bg-paper p-6 text-ink transition-[opacity,scale] duration-(--motion-base) ease-out data-ending-style:scale-96 data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:scale-96 data-starting-style:opacity-0">
          <div className="flex flex-col gap-2">
            <AlertDialog.Title className="font-display text-panel-title">
              Sign out of {service}?
            </AlertDialog.Title>
            <AlertDialog.Description className="text-message text-ink-muted">
              Splash stops reading your mail until you sign in again.
            </AlertDialog.Description>
          </div>
          {/* Cancel first in the page's order, so it holds focus when the dialog opens; the
              filled button on top in a narrow window. */}
          <div className="flex flex-col-reverse gap-2 wide:flex-row wide:justify-end">
            <AlertDialog.Close disabled={sending} className={`${button} text-ink`}>
              Cancel
            </AlertDialog.Close>
            <button
              type="button"
              disabled={sending}
              onClick={() => {
                setSending(true)
                void onSignOut().finally(() => {
                  setSending(false)
                  setOpen(false)
                })
              }}
              className={`${button} bg-ink text-paper`}
            >
              Sign out
            </button>
          </div>
        </AlertDialog.Popup>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  )
}

// ---------- About ----------

const MODEL_STATE: Record<ModelState, string> = {
  ready: 'ready',
  waking: 'waking up',
  unreachable: "can't be reached",
}

/** Voice in About's words; a start that failed reads Off, as nothing listens or speaks. */
const VOICE_FACT: Record<Features['voice']['state'], string> = {
  off: 'Off',
  loading: 'Loading',
  ready: 'On',
  away: 'Away',
  failed: 'Off',
}

const voiceFact = ({ installed, state }: Features['voice']) =>
  installed ? VOICE_FACT[state] : 'Not set up'

const picturesFact = ({ installed, on }: Features['pictures']) =>
  !installed ? 'Not set up' : on ? 'On' : 'Off'

/** The label of the model that answers; its own name when it is not among those listed. */
function modelLabel({ current, models }: Models): string {
  return models.find((model) => model.name === current)?.label ?? current
}

function AboutSection() {
  const { api } = useServices()
  const { data: status } = useQuery(statusQuery(api))
  const { data: models } = useQuery({
    queryKey: MODELS_KEY,
    queryFn: api.models,
    retry: false,
  })
  const { data: features } = useQuery(featuresQuery(api))
  const { data: about } = useQuery({
    queryKey: ['about'],
    queryFn: api.about,
    staleTime: Infinity,
  })
  const facts: [string, string | undefined][] = [
    ['Version', status?.version],
    ['Model', models && status && `${modelLabel(models)} · ${MODEL_STATE[status.model]}`],
    ['Voice', features && voiceFact(features.voice)],
    ['Pictures', features && picturesFact(features.pictures)],
    ['Data', about?.data_folder],
  ]
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-0.5">
        {status?.demo_at ? <>
          <p className="text-row font-medium">You’re using a temporary demo profile.</p>
          <p className="text-meta text-ink-muted">
            The example data is fictional. Your chats and changes last for this session.
            No personal accounts are connected. Web searches send terms to a search provider.
            Opening a web page contacts that site.
          </p>
        </> : <>
          <p className="text-row font-medium">Your chat history is stored on this Mac.</p>
          <p className="text-meta text-ink-muted">
            Splash sends web search terms to a search provider. Opening a web page contacts that site.
            When Gmail is connected, Splash communicates with Google to read and update mail.
          </p>
        </>}
      </div>
      <dl className="grid grid-cols-[5rem_minmax(0,1fr)] gap-x-3 gap-y-2">
        {facts.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-meta text-ink-muted">{label}</dt>
            <dd className="text-message wrap-anywhere">{value ?? '…'}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}
