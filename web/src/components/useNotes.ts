import { useEffect } from 'react'
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { ApiError } from '../core/api'
import { MEETING, OWNER, PROFILE, type NoteChange, type OwnerNote } from '../core/meeting'
import { itemsGone, useServices } from '../services'

/** A corrected note can affect both Today and a linked Space. */
export function refreshOwner(client: QueryClient) {
  return Promise.all([PROFILE, OWNER, ['day'], ['items', 'knowledge'], ['item', 'knowledge']]
    .map(queryKey => client.invalidateQueries({ queryKey })))
}

export function useMeeting(threadId: string | null, running = false) {
  const { api, privateSession } = useServices()
  const client = useQueryClient()
  const query = useQuery({
    queryKey: [...MEETING, threadId],
    queryFn: () => api.meeting(threadId!),
    enabled: !!threadId && !privateSession,
    gcTime: 0,
    retry: 1,
    refetchInterval: query => {
      if (running || query.state.data?.busy) return 1_000
      const review = query.state.data?.reflection
      return review?.state === 'running' || (review?.state === 'queued' && review.mode === 'now') ? 2_000 : false
    },
  })
  // Explicit requests can be committed after the reply finishes streaming.
  const notes = query.data?.notes
  const state = query.data?.guide?.state
  const ready = query.data?.reflection?.state === 'ready'
  useEffect(() => {
    if (state && !privateSession) void refreshOwner(client)
  }, [state, ready, client, privateSession])
  useEffect(() => {
    if (threadId && !privateSession && notes?.some(n => n.state === 'saved')) void refreshOwner(client)
  }, [client, notes, threadId, privateSession])
  return query
}

export function useNoteChange(note: OwnerNote) {
  const { api } = useServices()
  const client = useQueryClient()
  const change = useMutation({
    mutationFn: (action: Omit<NoteChange, 'revision'>) => api.changeNote(note.id, { ...action, revision: note.revision }),
    networkMode: 'always',
    async onSettled(_data, error, { action }) {
      if (!error && note.memory_id && (action === 'forget' || action === 'undo')) {
        itemsGone(client, 'knowledge', [{ kind: 'memory', id: note.memory_id }])
      }
      await Promise.all([refreshOwner(client), client.invalidateQueries({ queryKey: MEETING })])
    },
  })
  const error = change.error instanceof ApiError ? change.error.status : null
  const problem = !change.error ? null : error === 409 || error === 404
    ? 'This note changed. Review the latest version.'
    : error === 422 ? 'Check the wording and try again.' : 'Couldn’t update this note. Try again.'
  return { ...change, problem }
}
