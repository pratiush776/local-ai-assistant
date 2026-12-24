import { useCallback, useEffect, useRef, useSyncExternalStore } from 'react'
import { useMutation, useQueries, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { ApiError } from '../core/api'
import { MEETING, OWNER, PROFILE, type NoteChange, type OwnerNote } from '../core/meeting'
import { NOTING_POLL_MS } from '../core/noted'
import type { Thread } from '../core/types'
import { itemsGone, threadQuery, useServices } from '../services'

/** Notes changed: they show in About me, on the first meeting's paper, on Today and in Knowledge. */
export function refreshOwner(client: QueryClient) {
  return Promise.all([PROFILE, OWNER, MEETING, ['day'], ['items', 'knowledge'], ['item', 'knowledge']]
    .map(queryKey => client.invalidateQueries({ queryKey })))
}

/** The chats the page has read whose last words are being noted, by id. */
const noting = (client: QueryClient): string[] =>
  client.getQueryCache().findAll({ queryKey: ['thread'] })
    .flatMap(({ state }) => (state.data as Thread | undefined)?.noting && state.status !== 'error'
      ? [(state.data as Thread).thread_id] : [])

/**
 * A chat is read again while what was said in it is being noted; once it is not, what shows
 * the notes or the name is read anew. The chat on the screen (`threadId`) is followed, and
 * on Today those left while they were being noted: a message can change the greeting. Not
 * behind another chat, since the model reads a chat ahead each time it is read.
 */
export function useNotesFollower(threadId: string | undefined): void {
  const { api } = useServices()
  const client = useQueryClient()
  const subscribe = useCallback((changed: () => void) => client.getQueryCache().subscribe((event) => {
    if (event.type === 'updated' && event.query.queryKey[0] === 'thread') changed()
  }), [client])
  const all = useSyncExternalStore(subscribe, () => noting(client).join(' '))
  const followed = all.split(' ').filter((id) => id !== '' && (threadId === undefined || id === threadId))
  useQueries({
    queries: followed.map((id) => ({ ...threadQuery(api, id), staleTime: Infinity, refetchInterval: NOTING_POLL_MS })),
  })
  const before = useRef<string[]>([])
  useEffect(() => {
    if (before.current.some((id) => !followed.includes(id))) void refreshOwner(client)
    before.current = followed
  })
}

export function useNoteChange(note: OwnerNote) {
  const { api } = useServices()
  const client = useQueryClient()
  const change = useMutation({
    mutationFn: (action: Omit<NoteChange, 'revision'>) => api.changeNote(note.id, { ...action, revision: note.revision }),
    networkMode: 'always',
    async onSettled(_data, error, { action }) {
      if (!error && note.memory_id && action === 'forget') {
        itemsGone(client, 'knowledge', [{ kind: 'memory', id: note.memory_id }])
      }
      await refreshOwner(client)
    },
  })
  const error = change.error instanceof ApiError ? change.error.status : null
  const problem = !change.error ? null : error === 409 || error === 404
    ? 'This note changed. Review the latest version.'
    : error === 422 ? 'Check the wording and try again.' : 'Couldn’t update this note. Try again.'
  return { ...change, problem }
}
