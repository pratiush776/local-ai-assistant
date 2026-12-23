import { useMutation, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { ApiError } from '../core/api'
import { OWNER, PROFILE, type NoteChange, type OwnerNote } from '../core/meeting'
import { itemsGone, useServices } from '../services'

/** Notes changed: they show in About me, on Today and in Knowledge. */
export function refreshOwner(client: QueryClient) {
  return Promise.all([PROFILE, OWNER, ['day'], ['items', 'knowledge'], ['item', 'knowledge']]
    .map(queryKey => client.invalidateQueries({ queryKey })))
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
      await refreshOwner(client)
    },
  })
  const error = change.error instanceof ApiError ? change.error.status : null
  const problem = !change.error ? null : error === 409 || error === 404
    ? 'This note changed. Review the latest version.'
    : error === 422 ? 'Check the wording and try again.' : 'Couldn’t update this note. Try again.'
  return { ...change, problem }
}
