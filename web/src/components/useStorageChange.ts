import { useMutation, useQueryClient } from '@tanstack/react-query'
import { StorageError } from '../core/storage'
import { threadQuery, threadsQuery, useServices } from '../services'

type Change =
  | { type: 'pin'; thread: string; pinned: boolean }
  | { type: 'keep' | 'remove'; thread: string; id: string }
  | { type: 'unkeep'; id: string }

/** Only refresh history after a confirmed write. The summary, sidebar, viewer
 * and open conversation all need to agree even when a file has two links. */
export function useStorageChange() {
  const { api, pictures, privateSession } = useServices()
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (action: Change) => {
      if (privateSession) throw new Error('Private chat')
      switch (action.type) {
        case 'pin': return api.storage.pin(action.thread, action.pinned)
        case 'keep': return api.storage.keep(action.thread, action.id)
        case 'remove': return api.storage.remove(action.thread, action.id)
        case 'unkeep': return api.storage.unkeep(action.id)
      }
    },
    onSettled: async (_, error, action) => {
      if (error && !(error instanceof StorageError && error.status === 404)) return
      const refresh = [client.invalidateQueries({ queryKey: ['storage'] })]
      if (action.type === 'remove') pictures.release(action.id)
      if (action.type === 'pin') refresh.push(client.invalidateQueries({ queryKey: threadsQuery(api).queryKey }))
      if (action.type === 'pin' || action.type === 'remove') {
        refresh.push(client.invalidateQueries({ queryKey: threadQuery(api, action.thread).queryKey }))
      }
      await Promise.all(refresh)
    },
  })
}

export function storageProblem(error: unknown): string {
  if (error instanceof StorageError) {
    if (error.status === 409) return 'Finish any pending question or work in this chat, then try again.'
    if (error.status === 404) return 'This item is no longer available.'
  }
  return 'Couldn’t update storage. Please try again.'
}
