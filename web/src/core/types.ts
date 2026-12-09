// The backend contract, written by hand from web/API.md (v0, step 2, let it act).

export type ModelState = 'waking' | 'ready' | 'unreachable'

export interface Status {
  model: ModelState
  version: string
  /** A video is being made: Splash takes no message and no answer until it ends. `null` otherwise. */
  away: Away | null
}

/** What Splash is away making: a video job, of a chat. */
export interface Away {
  job_id: string
  thread_id: string
  kind: 'video'
}

/**
 * Whether what was said in a chat is in the assistant's memory: `none` nothing has been
 * said, `pending` not saved, `saving` being saved now, `saved` saved and nothing said since.
 */
export type Memory = 'none' | 'pending' | 'saving' | 'saved'

export interface ThreadSummary {
  thread_id: string
  title: string
  /** ISO 8601, UTC. */
  last_message_at: string
  running: boolean
  /** The backend is writing the chat's name: the list is read again until it is done. */
  naming: boolean
  memory: Memory
  /** Being saved to memory, then deleted. */
  deleting: boolean
}

export interface Stats {
  /** What the model read and wrote in the chat's latest answer; `null` before the first. */
  context_tokens: number | null
  window_tokens: number
  /** How many messages the user has sent. */
  turns: number
  /** How many times older turns were folded into a summary. */
  summaries: number
}

/** Why the backend refused a delete (409). */
export type DeleteRefusal = 'not_saved' | 'saving' | 'busy'

export type DeleteResult =
  | { kind: 'deleted' }
  /** The 202: the chat is being saved to memory and is deleted after. */
  | { kind: 'saving' }
  | { kind: 'refused'; reason: DeleteRefusal }
  /** The 404: there is no such chat, which the screen treats as deleted. */
  | { kind: 'missing' }

/**
 * How the backend took a save to memory: `saving` the 202 (saved in the background),
 * `nothing` the 204 (saved already, or nothing said), `busy` the 409 (a turn runs in the
 * chat or it is being deleted), `missing` the 404.
 */
export type SaveResult = 'saving' | 'nothing' | 'busy' | 'missing'

/** A model that can answer, as the backend lists it in Settings. */
export interface ModelInfo {
  /** The model server's own name: the model's key (the switch, `current`). */
  name: string
  /** The name shown for it ("Spark", "Qwen 3.5"), made by the backend. */
  label: string
  /** Its size on disk; `null` when the model server does not say. */
  size_bytes: number | null
  /** Its parameter count as the model server writes it ("4.4B"); `null` when it does not say. */
  parameters: string | null
  /** It can use tools. Splash acts through tools: one that can not is shown, not chosen. */
  tools: boolean
  /** What it can take in a message besides text: pictures, sound. */
  takes: ('image' | 'audio')[]
}

export interface Models {
  /** The model that answers. */
  current: string
  models: ModelInfo[]
}

/**
 * A switch of the model that answers: `switched` (the backend loads it now; the status
 * reads `waking` until it is ready), or `busy` (an answer is being written, or a chat is
 * being saved or deleted).
 */
export type ModelSwitch = 'switched' | 'busy'

/**
 * Which answers the page has read aloud: those to a spoken message (`spoken`, the
 * default), every one (`always`), or none (`never`).
 */
export type SpokenReplies = 'spoken' | 'always' | 'never'

/** How fast Splash speaks, when not at the voice's own pace. */
export type VoicePace = 'slow' | 'fast'

/**
 * What Settings keeps: which answers the page has read aloud, and the voice they are read
 * in (one of the backend's voices, its style, and its pace, `null` for its own).
 */
export interface Settings {
  spoken_replies: SpokenReplies
  voice: string
  voice_style: string
  voice_pace: VoicePace | null
}

/**
 * Where voice is: `off` (not installed, or not switched on), `loading` its engines after it
 * was switched on, `ready` to listen and speak, `away` while a video needs the memory (it
 * comes back by itself), or `failed` to start (switching it off and on tries again).
 */
export type VoiceReadiness = 'off' | 'loading' | 'ready' | 'away' | 'failed'

/** The features switched on and off in Settings. */
export type FeatureName = 'voice' | 'pictures'

/**
 * Voice and pictures: installed on this Mac (the machine file has it), switched on by the
 * person, and, for voice, where its engines are.
 */
export interface Features {
  voice: { installed: boolean; on: boolean; state: VoiceReadiness }
  pictures: { installed: boolean; on: boolean }
}

/**
 * A feature switched on or off: the features as the backend has them after it, or `busy`
 * (an answer is being written, or a chat is being saved or deleted: nothing was saved).
 */
export type FeatureSwitch = Features | 'busy'

/**
 * Where a connection stands: signed in (`connected`), a client kept and no sign-in
 * (`signed_out`), nothing kept (`needs_setup`: the first sign-in is done in Terminal),
 * a sign-in in the browser under way (`signing_in`), or a `problem` (said in `detail`).
 */
export type ConnectionState = 'connected' | 'signed_out' | 'needs_setup' | 'signing_in' | 'problem'

/** An outside service this copy of Splash reads, as Settings lists it. */
export interface Connection {
  /** The server's name in the connections settings ("gmail"). */
  name: string
  /** The service, in words ("Gmail"). */
  service: string
  state: ConnectionState
  /** The problem, in a plain sentence; only with `problem`. */
  detail?: string
}

export interface About {
  /** The folder this copy keeps its data in. */
  data_folder: string
}

/** How a turn ended; `null` on a turn means it answered normally. */
export type StopCode =
  | 'cancelled'
  | 'cut_off'
  | 'time'
  | 'repeat'
  | 'empty'
  | 'model_error'
  | 'context_overflow'
  | 'max_steps'
  | 'working_room'
  | 'needs_decision'
  | 'busy'
  /** The model in use can not take the message's attachments: the turn's `ending` says so. */
  | 'unsupported'

/** What a question is about; it picks the card's icon. `other` is a tool of an outside service. */
export type DecisionKind =
  | 'reminder'
  | 'event'
  | 'person'
  | 'draft'
  | 'email'
  | 'file'
  | 'picture'
  | 'video'
  | 'other'

/** One value the change saves, in plain words. */
export interface DecisionRow {
  label: string
  value: string
  /** What the value was before, trimmed to the words that differ; `null` when new or unchanged. */
  was: string | null
}

/**
 * A question asked before a change (web/API.md, "Asking before a change"). Every word on it
 * is written by the tool, never by the model; the screen writes none of its own.
 */
export interface Decision {
  request_id: string
  kind: DecisionKind
  /** The question. */
  title: string
  /** The words of the yes button. */
  action: string
  rows: DecisionRow[]
  /** One plain sentence about the consequence. */
  note: string | null
  /** Set when text written by someone else was read before this was asked. */
  warning: string | null
  /** The receipt's words, by how it ended. */
  done: string
  not_done: string
  failed: string
  /** The `request_id` of the question this one corrects. */
  replaces: string | null
}

/** What became of a question (web/API.md, the Outcome table). */
export type Outcome =
  | 'waiting'
  | 'doing'
  | 'done'
  | 'failed'
  | 'uncertain'
  | 'declined'
  | 'left'
  | 'replaced'

export interface TextPart {
  type: 'text'
  /** Markdown, without any closing sentence about how the turn ended; never empty. */
  text: string
}

export interface DecisionPart {
  type: 'decision'
  decision: Decision
  outcome: Outcome
}

/** Something the assistant showed for a message; a turn's parts are in the order shown. */
export type Part = TextPart | DecisionPart

/** What a file attached to a message is. */
export type AttachmentKind = 'image' | 'audio' | 'video'

/**
 * A file attached to a message, the person's or Splash's. Its bytes are read from
 * `GET /v0/threads/{id}/attachments/{attachment id}`.
 */
export interface Attachment {
  id: string
  kind: AttachmentKind
  media_type: string
}

/**
 * Where a job stands: `waiting` in line, `working` (step by step), or ended: `done`,
 * `failed`, `cancelled`.
 */
export type JobState = 'waiting' | 'working' | 'done' | 'failed' | 'cancelled'

/** What every job carries, a picture's or a video's (web/API.md, the job contract). */
interface JobBase {
  id: string
  state: JobState
  /** The steps finished; a video's are counted across all its pieces. */
  step: number
  steps: number
  /** Seconds since it started working; `null` before. */
  elapsed_s: number | null
  /** How many jobs are before it while it waits; 0 otherwise. */
  ahead: number
  /** What is being made: a picture's short sentence, a video's whole prompt. */
  description: string
  /** The picture or the video, once `done`. */
  attachment: Attachment | null
  /** The sentence that says why, once `failed`. */
  error: string | null
}

/** A picture being made in the background for a turn. */
export interface PictureJob extends JobBase {
  kind: 'picture'
  size: 'small' | 'medium' | 'large'
}

/** What a video job is doing. */
export type VideoStage = 'waiting' | 'reading' | 'drawing' | 'sharpening' | 'sound' | 'joining'

/** A video being made in the background for a turn, in pieces of equal steps. */
export interface VideoJob extends JobBase {
  kind: 'video'
  stage: VideoStage
  /** Its length in seconds. */
  length_s: number
  /** The piece being made, from 1, of its `pieces`. */
  piece: number
  pieces: number
}

export type Job = PictureJob | VideoJob

export interface Turn {
  turn_id: string
  user: string
  /** The files attached to the person's message. */
  user_attachments: Attachment[]
  parts: Part[]
  /** The files attached to Splash's replies in the turn, in order. */
  reply_attachments: Attachment[]
  /** The pictures and videos the turn set to be made, in order; a done one's file is in `reply_attachments` too. */
  jobs: Job[]
  stopped: StopCode | null
  /** The sentence the turn ended with, when the backend keeps one (an `unsupported` turn's). */
  ending: string | null
}

/** One email of a Mail list, by its number on the list. */
export interface MailRow {
  n: number
  sender: string
  subject: string
  /** Written for a person ("9:27 AM", "Yesterday"). */
  when: string
  unread: boolean
  starred: boolean
}

/** One message of an open email. Its text is someone else's: shown as plain text only. */
export interface MailMessage {
  who: string
  when: string
  text: string
}

export interface OpenEmail {
  /** Its number on the list. */
  n: number
  subject: string
  messages: MailMessage[]
}

/** One reminder of a Reminders list, by its number on the list. */
export interface ReminderRow {
  n: number
  text: string
  /** Written for a person ("Monday, December 7 at 4:00 PM"). */
  when: string
  done: boolean
  /** Not done, and of a day before today. */
  overdue: boolean
}

/** One event of a Calendar list, by its number on the list. */
export interface CalendarRow {
  n: number
  title: string
  /**
   * Written for a person: its times alone in a list of one day ("10:00–11:00 AM"), with
   * its day in a list of several days or when it ends on another day ("Monday, December
   * 7, 2:00–3:30 PM").
   */
  when: string
  /** Where it is, when it says. */
  where: string | null
}

/** One thing still to come today on the Clock, by its number on the list. */
export interface ClockRow {
  n: number
  text: string
  when: string
}

/** One tab along the top of an app's list ("All", "Today"). */
export interface AppTab {
  id: string
  label: string
}

/**
 * What an app's list is: the tab it is (`null` when it is no tab, as a search is), and
 * the user's own search words (`null` unless the list is their search; only Mail searches).
 */
export interface ViewFilter {
  tab: string | null
  search?: string | null
}

/**
 * What every app's view holds: `version` names this state for a click, `title` is plain
 * words for what the list is ("Latest", "Today"), the tabs are drawn in order, and
 * `asking` is the row number a waiting question is about. `rows` are the list's first
 * batches, and `more` says the list goes on past them (`more`, the click, loads the next
 * batch). `window` is the rows the backend takes as on the screen (rows 1 to 8 until the
 * page reports them; `null` for an empty list); the page reports it and never reads it.
 */
interface ListView {
  version: number
  title: string
  filter: ViewFilter
  tabs: AppTab[]
  asking: number | null
  more: boolean
  window: RowWindow | null
}

/** The first and last rows on the screen, by their numbers on the list. */
export interface RowWindow {
  first: number
  last: number
}

/**
 * Mail: a list of emails, and the one open on it. `fetched_at` is when Gmail gave the
 * list's first page: earlier than `as_of` when the list was shown from a page the backend
 * kept, which it may then be asking Gmail for again (`fromKeptPage`).
 */
export interface MailView extends ListView {
  app: 'mail'
  /** ISO 8601, UTC: when the list was read. */
  as_of: string
  /** ISO 8601, UTC: when Gmail gave the list's first page. */
  fetched_at: string | null
  filter: { tab: string | null; search: string | null }
  rows: MailRow[]
  open: OpenEmail | null
}

/** Reminders: the reminders of a tab, each ticked done or not from its row. */
export interface RemindersView extends ListView {
  app: 'reminders'
  rows: ReminderRow[]
}

/** Calendar: the events of a tab. */
export interface CalendarView extends ListView {
  app: 'calendar'
  /** ISO 8601, UTC: when the list was read. */
  as_of: string
  filter: { tab: string | null; search: null }
  rows: CalendarRow[]
  open: null
}

/** Clock: what is still to come today. It has no tabs, and nothing in it is asked about. */
export interface ClockView extends ListView {
  app: 'clock'
  /** ISO 8601, UTC: when the view was made. */
  as_of: string
  filter: { tab: null; search: null }
  rows: ClockRow[]
  open: null
  /**
   * The time and date when the view was made, as the backend writes them for a person
   * ("Sunday, December 6 at 2:30 PM"). Not shown: the face shows the page's own time.
   */
  now: string
}

/**
 * What a chat's island shows: the view of one app the backend keeps for the chat. A view
 * of an app the page does not know is still drawn, as the app's name and nothing else.
 */
export type View = MailView | RemindersView | CalendarView | ClockView

/** The apps a view can be of. */
export type AppId = View['app']

/**
 * A click in the island: open a row (Mail), tick a row done or not done (Reminders), go
 * back to the list, switch tab, search (Mail), load the list's next batch, or close the
 * app. `start` opens an app in a chat that has no view of it: none yet, or another app's,
 * which it replaces. `window` is no click: it tells the backend the first and last rows
 * on the screen, and leaves the view's version as it is.
 */
export type ViewAction =
  | { action: 'open'; row: number }
  | { action: 'done'; row: number }
  | { action: 'undone'; row: number }
  | { action: 'back' }
  | { action: 'tab'; tab: string }
  | { action: 'search'; query: string }
  | { action: 'more' }
  | { action: 'close' }
  | { action: 'start'; app: AppId }
  | { action: 'window'; first: number; last: number }

/**
 * How the backend took a click: the view it now shows (`null` once the app is closed), or
 * a refusal: `stale` the click named an older view, or a chat that has a view of that app
 * already for `start` (the chat is read again), `busy` a turn runs or a question waits.
 * `failed` is anything else (the app not reached or not there, a list or an email that
 * could not be made), the backend not reached included.
 */
export type ViewResult =
  | { kind: 'view'; view: View | null }
  | { kind: 'stale' }
  | { kind: 'busy' }
  | { kind: 'failed' }

export interface Thread {
  thread_id: string
  title: string
  turns: Turn[]
  running: boolean
  naming: boolean
  memory: Memory
  deleting: boolean
  /** ISO 8601, UTC. */
  created_at: string
  stats: Stats
  /** The chat's app view; `null` when no app is open in the chat. */
  view: View | null
}

export type TurnEvent =
  | { id: number; event: 'turn'; data: { thread_id: string; client_id: string } }
  /** A piece of the answer; `ending`: the sentence the turn ends with, written by the backend. */
  | { id: number; event: 'delta'; data: { text: string; ending?: boolean } }
  | { id: number; event: 'tool_call'; data: { name: string; label: string } }
  | { id: number; event: 'tool_result'; data: { name: string; ok: boolean } }
  | { id: number; event: 'decision'; data: Decision }
  | {
      id: number
      event: 'outcome'
      data: { request_id: string; outcome: 'done' | 'failed' | 'declined' }
    }
  /** The chat's app view changed; `null`: the assistant closed the app. */
  | { id: number; event: 'view'; data: { view: View | null } }
  /** A picture or a video was set to be made: the job as it stands. */
  | { id: number; event: 'job'; data: Job }
  | { id: number; event: 'done'; data: { stopped: StopCode | null } }

export type TurnEventKind = TurnEvent['event']
