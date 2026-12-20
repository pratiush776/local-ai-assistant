import { useEffect, useId, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { ApiError } from '../core/api'
import { MEETING, OWNER, PROFILE } from '../core/meeting'
import { useServices } from '../services'
import { MESSAGE_FIELD_ID } from './Composer'
import { FIELD } from './RowEdit'
import { Profile, useDesktopProfile } from './useDesktopProfile'

/** Read the profile before choosing which Today to show. Both use the normal app shell. */
export function DesktopWelcome({ children }: { children: ReactNode }) {
  const { api } = useServices()
  const { data, error, refetch } = useQuery({
    queryKey: PROFILE, queryFn: api.profile, staleTime: Infinity, retry: false,
  })
  if (data) return <Profile value={data}>{children}</Profile>
  if (!error) return <p className="sr-only" role="status">Opening your profile…</p>
  return (
    <main className="flex min-h-full flex-col items-center justify-center gap-2 text-message">
      <p role="alert">Couldn’t open your profile on this Mac.</p>
      <button className="min-h-11 cursor-pointer font-semibold underline" onClick={() => void refetch()}>
        Try again
      </button>
    </main>
  )
}

export function Hello({ first }: { first: boolean }) {
  const { api } = useServices()
  const client = useQueryClient()
  const navigate = useNavigate()
  const profile = useDesktopProfile()
  useEffect(() => {
    document.getElementById(MESSAGE_FIELD_ID)?.focus()
  }, [])
  const skip = useMutation({
    mutationFn: () => api.saveProfile({ name: '', prepare: false }),
    networkMode: 'always',
    onSuccess(profile) {
      client.setQueryData(PROFILE, profile)
    },
  })
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-side text-center">
      <div className="mx-auto my-auto flex max-w-[27rem] flex-col items-center gap-3 py-6">
        <h1 className="font-display text-display text-balance">{first ? 'Hi, I’m Splash.' : 'Let’s get to know each other.'}</h1>
        <p className="text-body leading-relaxed text-balance">
          {profile?.name ? `Hi ${profile.name}. What’s taking up most of your time lately?` : 'What should I call you?'}
        </p>
        <p className="max-w-[21rem] text-row leading-relaxed text-balance text-ink-muted">
          {profile?.welcome ? 'We missed introductions last time. Your chats are still here.' : 'I’ll ask a few questions about your day and how I can help. You can skip any question.'}
        </p>
        <button type="button" disabled={skip.isPending}
          className="min-h-11 cursor-pointer rounded-full px-4 text-row font-medium text-ink-muted hover:bg-tint hover:text-ink"
          onClick={() => first ? skip.mutate() : navigate('/today', { replace: true })}>
          {first ? 'Explore on my own' : 'Back to Today'}
        </button>
        {skip.isError && <p role="alert" className="text-row text-ink-muted">Couldn’t save your choice. Try again.</p>}
      </div>
      <p className="mx-auto mb-3 max-w-[32rem] text-meta leading-relaxed text-balance text-ink-muted">
        This chat stays on your Mac. You’ll choose what I remember.
      </p>
    </div>
  )
}

/** Shared by General and Knowledge → About me. A change in either updates the greeting. */
export function GreetingName() {
  const profile = useDesktopProfile()
  return profile?.onboarded ? <ProfileForm key={profile.name} name={profile.name} /> : null
}

function ProfileForm({ name }: { name: string }) {
  const { api } = useServices()
  const client = useQueryClient()
  const field = useId()
  const [draft, setDraft] = useState(name)
  const save = useMutation({
    mutationFn: api.saveProfile,
    networkMode: 'always',
    onSuccess(profile) {
      client.setQueryData(PROFILE, profile)
      setDraft(profile.name)
      for (const queryKey of [['day'], OWNER, MEETING]) void client.invalidateQueries({ queryKey })
    },
  })
  const invalid = save.error instanceof ApiError && save.error.status === 422
  const disabled = save.isPending || draft.trim() === name
  return (
    <form className="flex flex-col gap-2" onSubmit={event => {
      event.preventDefault()
      if (!disabled) save.mutate({ name: draft.trim() })
    }}>
      <label htmlFor={field} className="text-message font-medium">Preferred name</label>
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
          aria-describedby={invalid ? field + '-problem' : undefined}
          className={FIELD + ' min-w-0'}
          onChange={event => {
            setDraft(event.target.value)
            save.reset()
          }}
        />
        <button type="submit" disabled={disabled}
          className="min-h-11 cursor-pointer rounded-full bg-tint px-5 text-row font-semibold disabled:cursor-default disabled:opacity-60">
          {save.isPending ? 'Saving…' : 'Save'}
        </button>
      </div>
      {save.isError && (
        <p id={field + '-problem'} role="alert" className="text-row text-ink-muted">
          {invalid ? 'Use a name without angle brackets or hidden characters.' : 'Couldn’t save your name. Try again.'}
        </p>
      )}
    </form>
  )
}
