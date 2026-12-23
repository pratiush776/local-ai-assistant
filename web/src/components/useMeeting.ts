import { useEffect, useRef, useState } from 'react'
import { queryOptions, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import type { Api, DesktopProfile } from '../core/api'
import { handsFree } from '../core/handsfree'
import { MEETING, NOTES_POLL_MS, PROFILE, type Meeting, type MeetingLine } from '../core/meeting'
import { putEmptyChat, threadsQuery, useServices, type Opening, type Paper } from '../services'
import { useDesktopProfile } from './useDesktopProfile'
import { refreshOwner } from './useNotes'

/**
 * The open first meeting with its paper: read as the page opens, after each answer
 * (`answerOver`) and each change made here, and about once a second while its notes are
 * being written.
 */
const meetingQuery = (api: Api) =>
  queryOptions({
    queryKey: MEETING,
    queryFn: api.meeting,
    staleTime: Infinity,
    refetchInterval: (query) => (query.state.data?.writing ? NOTES_POLL_MS : false),
  })

/** The meeting as the backend answered a change: its paper, and where the profile says it stands. */
function meetingIs(client: QueryClient, meeting: Meeting): void {
  client.setQueryData(MEETING, meeting)
  client.setQueryData<DesktopProfile>(PROFILE, (profile) =>
    profile && { ...profile, meeting: { state: meeting.state, thread_id: meeting.thread_id } })
}

/**
 * The first meeting's paper while its chat `threadId` is on the screen, else null. Ending
 * it turns the microphone off, closes what opened by itself and shows Today.
 */
export function useMeetingPaper(threadId: string | undefined): Paper | null {
  const { api, voice, looks } = useServices()
  const client = useQueryClient()
  const navigate = useNavigate()
  const standing = useDesktopProfile()?.meeting
  const { data: meeting } = useQuery({ ...meetingQuery(api), enabled: standing?.state === 'talking' })
  // Lines taken off here are gone at once; an id is never given again.
  const [takenOff, setTakenOff] = useState<ReadonlySet<number>>(new Set())
  // Once open the choice stays open, whatever the talk does next.
  const [choosing, setChoosing] = useState<string | null>(null)
  const [sheet, openSheet] = useState(false)
  const [busy, setBusy] = useState(false)
  if (meeting?.closing && choosing !== meeting.thread_id) setChoosing(meeting.thread_id)

  // Ended elsewhere (another window): the profile is read again.
  const over = standing?.state === 'talking' && meeting !== undefined && meeting.thread_id !== standing.thread_id
  useEffect(() => {
    if (over) void client.invalidateQueries({ queryKey: PROFILE })
  }, [over, client])

  if (!meeting || standing?.state !== 'talking' || threadId === undefined || threadId !== meeting.thread_id) return null

  /** The page's word that the backend is not there is the chats list's (Shell). */
  const failed = () => void client.invalidateQueries({ queryKey: threadsQuery(api).queryKey })
  const reread = () => client.invalidateQueries({ queryKey: MEETING })

  async function takeOff(id: number) {
    setTakenOff((ids) => new Set(ids).add(id))
    try {
      await api.takeOffLine(id)
    } catch {
      setTakenOff((ids) => new Set([...ids].filter((one) => one !== id)))
      failed()
    }
    void reread()
  }

  async function keep(lines: MeetingLine[]) {
    if (busy) return
    setBusy(true)
    try {
      const ended = await api.keepLines(lines.map((line) => line.id))
      handsFree.stop()
      voice.stopSpeaking()
      looks.closeOwn()
      void navigate('/today')
      openSheet(false)
      meetingIs(client, ended)
      void refreshOwner(client)
    } catch {
      // A line changed meanwhile: the paper is read again, and nothing was kept.
      void reread()
      failed()
    } finally {
      setBusy(false)
    }
  }

  return {
    lines: meeting.lines.filter((line) => !takenOff.has(line.id)),
    choosing: choosing === threadId,
    question: meeting.question,
    writing: meeting.writing,
    busy,
    sheet,
    openSheet,
    finish: () => setChoosing(threadId),
    takeOff: (id) => void takeOff(id),
    keep: (lines) => void keep(lines),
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
        putEmptyChat(api, client, threadId, { title: 'Getting to know you', meeting: true, hello: meeting.hello })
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

/** An answer begins in the chat `threadId`: until it is over and read, the meeting asks nothing. */
export function answerBegun(client: QueryClient, threadId: string): void {
  if (client.getQueryData<Meeting>(MEETING)?.thread_id !== threadId) return
  void client.cancelQueries({ queryKey: MEETING })
  client.setQueryData<Meeting>(MEETING, (meeting) => meeting && { ...meeting, question: null })
}

/** An answer in the chat `threadId` is over: the meeting's paper is read again. */
export function answerOver(client: QueryClient, threadId: string): void {
  if (client.getQueryData<Meeting>(MEETING)?.thread_id === threadId) void client.invalidateQueries({ queryKey: MEETING })
}
