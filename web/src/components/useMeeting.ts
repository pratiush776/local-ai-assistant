import { useEffect, useRef, useState } from 'react'
import { queryOptions, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { ApiError, type Api, type DesktopProfile } from '../core/api'
import { handsFree } from '../core/handsfree'
import { MEETING, PROFILE, type Meeting, type MeetingLine } from '../core/meeting'
import { putEmptyChat, threadsQuery, useServices, type Opening, type Paper } from '../services'
import { useDesktopProfile } from './useDesktopProfile'
import { refreshOwner } from './useNotes'

/** Where the meeting stands, for the rest of the page: the profile says it. */
function standsAt(client: QueryClient, { state, thread_id }: Meeting): void {
  client.setQueryData<DesktopProfile>(PROFILE, (profile) => profile && { ...profile, meeting: { state, thread_id } })
}

/**
 * The first meeting with its paper: read as its chat opens, after each answer
 * (`answerOver`) and wherever the notes are read anew (`refreshOwner`).
 */
const meetingQuery = (api: Api) =>
  queryOptions({
    queryKey: MEETING,
    queryFn: async ({ client, signal }) => {
      const meeting = await api.meeting()
      // A read given up says how it was before the one that took its place.
      if (!signal.aborted) standsAt(client, meeting)
      return meeting
    },
    staleTime: Infinity,
  })

/** The meeting as the backend answered a change. */
function meetingIs(client: QueryClient, meeting: Meeting): void {
  client.setQueryData(MEETING, meeting)
  standsAt(client, meeting)
}

/** The `lines` with the words `changed` gives them by their id; null: the line is taken out. */
const withChanges = (lines: MeetingLine[], changed: ReadonlyMap<string, string | null>): MeetingLine[] =>
  lines.flatMap((line) => {
    const text = changed.get(line.id)
    return text === null ? [] : [text === undefined ? line : { ...line, text }]
  })

/**
 * The first meeting's paper beside its chat `threadId`: while the talk is open, and from a
 * goodbye said there until the chat is left. Null where none stands, undefined until it is read.
 */
export function useMeetingPaper(threadId: string | undefined): Paper | null | undefined {
  const { api, voice, looks } = useServices()
  const client = useQueryClient()
  const navigate = useNavigate()
  const standing = useDesktopProfile()?.meeting
  // The chat the talk was open in while it is on the screen: its paper outlasts the goodbye.
  const [stood, setStood] = useState<string | null>(null)
  const here = threadId !== undefined && standing?.thread_id === threadId
    && (standing.state === 'talking' || (standing.state === 'done' && stood === threadId))
  const { data, isStale } = useQuery({ ...meetingQuery(api), enabled: here })
  const meeting = data?.thread_id === threadId ? data : undefined
  // What the page kept from before the chat was opened does not say that the talk is still open.
  if (here && stood !== threadId && meeting?.state === 'talking' && !isStale) setStood(threadId)
  if (stood !== null && stood !== threadId) setStood(null)
  useEffect(() => {
    // Read once more when the chat is opened again.
    if (here) return () => void client.invalidateQueries({ queryKey: MEETING, refetchType: 'none' })
  }, [here, client])

  // A line changed here is drawn so at once: by its id, its new words, or null when taken out.
  const [changed, setChanged] = useState<ReadonlyMap<string, string | null>>(new Map())
  const [sheet, openSheet] = useState(false)

  if (!here) return null
  if (!meeting) return undefined

  async function change(id: string, text: string | null) {
    const line = meeting?.lines.find((one) => one.id === id)
    if (!line) return
    const { revision } = line
    const asItIs = () => setChanged((all) => new Map([...all].filter(([one]) => one !== id)))
    setChanged((all) => new Map(all).set(id, text))
    try {
      await api.changeNote(id, text === null ? { action: 'forget', revision } : { action: 'edit', revision, text })
    } catch (error) {
      if (error instanceof ApiError && (error.status === 409 || error.status === 404)) {
        // It changed meanwhile: it is drawn as it is once that is read.
        await refreshOwner(client)
        asItIs()
        return
      }
      asItIs()
      // The page's word that the backend is not there is the chats list's (Shell).
      void client.invalidateQueries({ queryKey: threadsQuery(api).queryKey })
      return
    }
    client.setQueryData<Meeting>(MEETING, (now) => now && { ...now, lines: withChanges(now.lines, new Map([[id, text]])) })
    asItIs() // an id can come again: the name's is always the same
    void refreshOwner(client)
  }

  return {
    lines: withChanges(meeting.lines, changed),
    over: meeting.state === 'done',
    sheet,
    openSheet,
    takeOut: (id) => void change(id, null),
    reword: (id, text) => void change(id, text),
    seeDay: () => {
      handsFree.stop()
      voice.stopSpeaking()
      looks.closeOwn()
      openSheet(false)
      void navigate('/today')
    },
  }
}

/** Begins the first meeting (or goes back to the open one) and opens its chat. False when it could not. */
export function useBeginMeeting(): (began: (opening: Opening) => void, by: Opening['by']) => Promise<boolean> {
  const { api } = useServices()
  const client = useQueryClient()
  const navigate = useNavigate()
  const beginning = useRef(false)
  return async (began, by) => {
    if (beginning.current) return true
    beginning.current = true
    try {
      const meeting = await api.beginMeeting()
      const threadId = meeting.thread_id
      if (threadId === null || meeting.hello === null) throw new Error('no meeting was begun')
      // Its first line is on the screen at once.
      if (!client.getQueryData(['thread', threadId])) {
        putEmptyChat(api, client, threadId, { title: 'Getting to know you', hello: meeting.hello })
      }
      began({ threadId, by })
      void navigate(`/c/${encodeURIComponent(threadId)}`)
      meetingIs(client, meeting)
      return true
    } catch {
      void client.invalidateQueries({ queryKey: threadsQuery(api).queryKey })
      return false
    } finally {
      beginning.current = false
    }
  }
}

/** Skips the first meeting: Today as it always is. */
export function useSkipMeeting(): () => Promise<void> {
  const { api } = useServices()
  const client = useQueryClient()
  return async () => {
    try {
      meetingIs(client, await api.skipMeeting())
    } catch {
      void client.invalidateQueries({ queryKey: threadsQuery(api).queryKey })
    }
  }
}

/** An answer in the chat `threadId` is over: the meeting's paper is read again. */
export function answerOver(client: QueryClient, threadId: string): void {
  if (client.getQueryData<Meeting>(MEETING)?.thread_id === threadId) void client.invalidateQueries({ queryKey: MEETING })
}
