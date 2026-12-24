import { useId, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../core/api'
import { MEETING, OWNER, PROFILE } from '../core/meeting'
import { useServices } from '../services'
import { FIELD } from './RowEdit'
import { Profile, useDesktopProfile } from './useDesktopProfile'

/** The profile is read before anything of the personal app is drawn. */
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

/** Shared by General and Knowledge → About me. A change in either updates the greeting. */
export function GreetingName() {
  const profile = useDesktopProfile()
  return profile ? <ProfileForm key={profile.name} name={profile.name} /> : null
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
