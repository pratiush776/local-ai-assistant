import { createContext, useContext, useRef, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../core/api'
import { useServices } from '../services'
import { FIELD } from './RowEdit'
import { SplashFace } from './Splash'
import { SwitchRow } from './SwitchRow'

const PROFILE = ['desktop-profile']
const Name = createContext<string | null>(null)
const WELCOME_FIELD = 'welcome-name'

/** Mount the rest of the app only once its local profile is ready. */
export function DesktopWelcome({ children }: { children: ReactNode }) {
  const { api } = useServices()
  const face = useRef<HTMLElement>(null)
  const { data, error, refetch } = useQuery({
    queryKey: PROFILE, queryFn: api.profile, staleTime: Infinity, retry: false,
  })
  if (data?.onboarded) return <Name value={data.name}>{children}</Name>
  if (!data && !error) return <p className="sr-only" role="status">Opening your profile…</p>

  return (
    <main className="flex min-h-full flex-col items-center px-side py-7">
      <div className="my-auto flex w-full max-w-[29rem] flex-col gap-8">
        <div className="grid justify-items-center gap-5">
          <div aria-hidden="true" className="grid size-16 scale-[1.8] place-items-center">
            <SplashFace ref={face} fieldId={WELCOME_FIELD} away={false} />
          </div>
          <h1 className="text-center font-display text-display">Welcome to Splash</h1>
        </div>
        {!data ? (
          <div role="alert" className="text-center text-message">
            <p>Couldn’t open your profile on this Mac.</p>
            <button className="min-h-11 cursor-pointer font-semibold underline" onClick={() => void refetch()}>
              Try again
            </button>
          </div>
        ) : (
          <ProfileForm name={data.name} firstRun />
        )}
      </div>
    </main>
  )
}

/** Only the personal desktop window supplies a name, including an intentionally blank one. */
export function GreetingName() {
  const name = useContext(Name)
  const { privateSession } = useServices()
  return name === null || privateSession ? null : <ProfileForm name={name} />
}

function ProfileForm({ name, firstRun = false }: { name: string; firstRun?: boolean }) {
  const { api } = useServices()
  const client = useQueryClient()
  const [draft, setDraft] = useState(name)
  const [prepare, setPrepare] = useState(false)
  const save = useMutation({
    mutationFn: api.saveProfile,
    networkMode: 'always',
    onSuccess(profile) {
      client.setQueryData(PROFILE, profile)
      setDraft(profile.name)
      if (!firstRun) void client.invalidateQueries({ queryKey: ['day'] })
    },
  })
  const field = firstRun ? WELCOME_FIELD : 'settings-name'
  const invalid = save.error instanceof ApiError && save.error.status === 422
  const disabled = save.isPending || (!firstRun && draft.trim() === name)
  return (
    <form className="flex flex-col gap-2" onSubmit={event => {
      event.preventDefault()
      if (!disabled) save.mutate(firstRun ? { name: draft.trim(), prepare } : { name: draft.trim() })
    }}>
      <div className="flex items-baseline justify-between gap-2">
        <label htmlFor={field} className="text-message font-medium">
          {firstRun ? 'What should I call you?' : 'Preferred name'}
        </label>
        {firstRun && <span id="name-optional" className="text-meta text-ink-muted">Optional</span>}
      </div>
      <div className="flex min-w-0 gap-2">
        <input
          id={field}
          type="text"
          autoComplete="off"
          autoCorrect="off"
          spellCheck={false}
          placeholder="First name or nickname"
          maxLength={40}
          value={draft}
          readOnly={save.isPending}
          aria-invalid={invalid || undefined}
          aria-describedby={invalid ? 'name-problem' : firstRun ? 'name-optional' : undefined}
          className={firstRun ? 'min-h-12 w-full min-w-0 rounded-row border border-rule bg-paper px-4 text-body' : FIELD + ' min-w-0'}
          onChange={event => {
            setDraft(event.target.value)
            save.reset()
          }}
        />
        {!firstRun && (
          <button type="submit" disabled={disabled}
            className="min-h-11 cursor-pointer rounded-full bg-tint px-5 text-row font-semibold disabled:cursor-default disabled:opacity-60">
            {save.isPending ? 'Saving…' : 'Save'}
          </button>
        )}
      </div>
      {save.isError && (
        <p id="name-problem" role="alert" className="text-row text-ink-muted">
          {invalid ? 'Use a name without angle brackets or hidden characters.' : 'Couldn’t save your choices. Try again.'}
        </p>
      )}
      {firstRun && <>
        <div className="my-4">
          <SwitchRow id="welcome-prepare" label="Prepare my day" checked={prepare} disabled={save.isPending}
            line="Suggest unfinished tasks from recent chats in Today."
            onCheckedChange={setPrepare} />
        </div>
        <button type="submit" disabled={disabled}
          className="min-h-12 cursor-pointer rounded-full bg-ink px-5 text-message font-semibold text-paper disabled:cursor-default disabled:opacity-60">
          {save.isPending ? 'Saving…' : 'Open Today'}
        </button>
        <p className="mt-2 text-center text-meta leading-relaxed text-ink-muted">
          Splash saves chats on this Mac. Unpinned chats can expire after 30 days of inactivity.
          Saved memories stay in Knowledge. Use Private chat to skip history and memory.
        </p>
      </>}
    </form>
  )
}
