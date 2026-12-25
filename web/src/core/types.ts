// The backend contract, written by hand from web/API.md (v0, step 2, let it act).

/**
 * Where the model is: `waking` while it loads, `ready`; `in_use` by another Splash on this
 * Mac, `missing` from it, or `unreachable` when it did not start for any other reason.
 */
export type ModelState = 'waking' | 'ready' | 'in_use' | 'missing' | 'unreachable'

export interface Status {
  /** Current local time in a fictional session, as an ISO date and time. */
  demo_at?: string
  decision_chat?: boolean
  initiative_chat?: boolean
  model: ModelState
  /** The model's name as a person reads it. */
  model_label: string
  version: string
  /** Timed Mac alerts are configured. Permission and delivery are up to macOS. */
  reminder_alerts?: boolean
  /** A render has paused chat until it finishes. `null` otherwise. */
  away: Away | null
}

/** The media job that currently needs the memory used by chat and voice. */
export interface Away {
  job_id: string
  thread_id: string
  kind: 'picture' | 'video'
}

/**
 * Whether what was said in a chat is in the assistant's memory: `none` nothing has been
 * said, `pending` not saved, `saving` being saved now, `saved` saved and nothing said since.
 */
export type Memory = 'none' | 'pending' | 'saving' | 'saved'

export interface ThreadSummary {
  thread_id: string
  pinned?: true
  title: string
  /** ISO 8601, UTC. */
  last_message_at: string
  running: boolean
  /** The backend is writing the chat's name: the list is read again until it is done. */
  naming: boolean
  memory: Memory
  /** Present only on a pending chat whose automatic saves have paused. */
  memory_paused?: true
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
  review_voice?: boolean
  expressive?: boolean
  spoken_replies: SpokenReplies
  picture_quality?: 'normal' | 'quick'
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
  pictures: { installed: boolean; on: boolean; generation?: boolean; editing?: boolean }
  video?: { installed: boolean }
}

/**
 * A feature switched on or off: the features as the backend has them after it, or `busy`
 * (an answer is being written, or a chat is being saved or deleted: nothing was saved).
 */
export type FeatureSwitch = Features | 'busy'

/**
 * Where a connection stands: signed in (`connected`), a client kept and no sign-in
 * (`signed_out`), nothing kept (`needs_setup`: the first sign-in gives the client),
 * a sign-in in the browser under way (`signing_in`), or a `problem` (said in `detail`).
 */
export type ConnectionState = 'connected' | 'signed_out' | 'needs_setup' | 'signing_in' | 'problem'

/** The OAuth client a connection signs in with, as the person types it in Settings. */
export interface OAuthClient {
  client_id: string
  client_secret: string
}

/** An outside service this copy of Splash reads, as Settings lists it. */
export interface Connection {
  /** The server's name in the connections settings ("gmail"). */
  name: string
  /** The service, in words ("Gmail"). */
  service: string
  state: ConnectionState
  /** The problem, in a plain sentence; only with `problem`. */
  detail?: string
  /**
   * Only with `problem`: it is a failed sign-in, with a client kept and no sign-in, so it
   * signs in again with that client or another.
   */
  client_kept?: boolean
  /** While it signs in: how long the sign-in waits for the browser at most, in seconds. */
  wait_seconds?: number
  /**
   * Connected with a sign-in that lacks some of what this copy asks for: what it can't do
   * yet ("send email"), and what a new sign-in asks for ("sending"). Both or neither.
   */
  lacks?: string
  allow?: string
  /** One line about the last sign-in, when it ended unfinished or didn't go through. */
  note?: string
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
  | 'model_in_use'
  | 'model_missing'
  | 'context_overflow'
  | 'max_steps'
  | 'working_room'
  | 'needs_decision'
  | 'busy'
  /** The message was taken back: the chat holds nothing of the turn. */
  | 'taken_back'
  /** The model can not take the message's attachments: the turn's `ending` says so. */
  | 'unsupported'

/** What a question is about; it picks the card's icon. `other` is a tool of an outside service. */
export type DecisionKind =
  | 'memory'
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
  /** How the voice says the value, when it says it in other words; not drawn. */
  said?: string
}

/**
 * The words of a change, for its question and for its receipt (web/API.md, "Decision"): one
 * made at once has those of the question it did not ask. Every word is written by the tool,
 * never by the model; the screen writes none of its own.
 */
export interface Decision {
  request_id: string
  kind: DecisionKind
  source_ids?: string[]
  region?: EditRegion
  /** The question. */
  title: string
  /** The words of the yes button. */
  action: string
  rows: DecisionRow[]
  /** One plain sentence about the consequence. */
  note: string | null
  /** Set when text written by someone else was read before this was asked. */
  warning: string | null
  /** Only its button says yes: it carries a warning, or the change can not be taken back. */
  needs_press: boolean
  /** The receipt's words, by how it ended. */
  done: string
  not_done: string
  failed: string
  /** The `request_id` of the question this one corrects. */
  replaces: string | null
  /** The items the change acts on, fixed when it was asked; none for something new. */
  refs: Ref[]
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

/**
 * What the receipt of a change offers: `open` it can be taken back, `done` it was, `null` it
 * can not be.
 */
export type Undo = 'open' | 'done' | null

export interface TextPart {
  type: 'text'
  /** Markdown, without any closing sentence about how the turn ended; never empty. */
  text: string
}

export interface DecisionPart {
  type: 'decision'
  decision: Decision
  outcome: Outcome
  undo: Undo
}

/** A change made without asking; `uncertain` when Splash stopped while making it. */
export interface ChangePart {
  type: 'change'
  change: Decision
  outcome: Extract<Outcome, 'doing' | 'done' | 'uncertain'>
  undo: Undo
}

/** A list or an item the assistant showed: opened again from its turn's line (Open). */
export interface ShownPart {
  type: 'shown'
  show: ShownList
  /** How many rows were shown; the items gone since are left out of `show.rows`. */
  count: number
}

/** The quiet line a change made by hand leaves in the chat that was in view. */
export interface HandPart {
  type: 'hand'
  line: string
  refs: Ref[]
}

/** Something shown for a message; a turn's parts are in the order shown. */
export type Part = TextPart | DecisionPart | ChangePart | ShownPart | HandPart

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

/** Left, top, right and bottom, as fractions of the first picture's displayed dimensions. */
export type EditRegion = [number, number, number, number]

/** The first picture is the source. Only an edit can use references or a region. */
export interface PictureIntent {
  edit?: true
  region?: EditRegion
  animate?: true
}

/**
 * Where a job stands: `waiting` in line, `working` (step by step), or ended: `done`,
 * `failed`, `cancelled`.
 */
export type JobState = 'waiting' | 'working' | 'done' | 'failed' | 'cancelled'

/** What every job carries, a picture's or a video's (web/API.md, the job contract). */
interface JobBase {
  id: string
  /** For an edit or animation, the first id is the picture it was made from. */
  source_ids?: string[]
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
  /**
   * While it waits first in line: what it waits for before it starts, the turn that asked
   * for it to end (`turn`) or that turn's answer to finish being spoken (`speech`); else `null`.
   */
  held: JobHold | null
  /** What Splash says of it once it ended `done` or `failed`; else `null`. */
  said: string | null
}

/** What a job first in line waits for before it starts. */
export type JobHold = 'turn' | 'speech'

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
  /** Set for a video queued together with the picture that will supply frame zero. */
  source_job_id?: string
  stage: VideoStage
  /** Its length in seconds. */
  length_s: number
  /** The piece being made, from 1, of its `pieces`. */
  piece: number
  pieces: number
}

export type Job = PictureJob | VideoJob

/**
 * A step Splash took in a turn (a look-up, or a change made without asking that failed), as it
 * ended: the line code wrote for it from the tool and its arguments ("Searched the web:
 * tide times", "Could not open email 4"), and whether it was done. A change that was made is
 * its receipt's, never a step.
 */
export interface Step {
  name: string
  line: string
  ok: boolean
}

/** What a source of an answer is. */
export type SourceKind = 'mail' | 'file' | 'memory' | 'person' | 'chat' | 'web'

/**
 * Something the turn read for its answer: `n` is the model's own number for it, which the
 * answer cites it by (`[Sn]`), and `cited` whether it does. The cited ones come first, in
 * the order the answer first cites them, and the page numbers them 1, 2, …; the rest follow
 * in the order they were read, with no number. Its panel's Open goes by `ref` to the
 * island, or by `url` (a web page) to a new tab; with neither there is no Open. `text` is
 * the passage read, which the panel shows: someone else's words, never drawn as HTML.
 */
export interface Source {
  n: number
  kind: SourceKind
  name: string
  detail: string | null
  text: string
  ref: Ref | null
  url: string | null
  cited: boolean
  /** A returned search result shown as outside text under a simple lookup. */
  search_result?: boolean
}

export interface Turn extends PictureIntent {
  turn_id: string
  /** Whether this message came from the microphone. Legacy turns may omit this. */
  voice_input?: boolean
  user: string
  /** The texts the person pasted into it, when there are any. */
  pasted?: string[]
  /** The files attached to the person's message. */
  user_attachments: Attachment[]
  parts: Part[]
  /** The files attached to Splash's replies in the turn, in order. */
  reply_attachments: Attachment[]
  /** The pictures and videos the turn set to be made, in order; a done one's file is in `reply_attachments` too. */
  jobs: Job[]
  /** Its steps, in the order they ended. */
  steps: Step[]
  /** What it read for its answer: the ones its text cites first, in the order it first cites them. */
  sources: Source[]
  stopped: StopCode | null
  /** The sentence the turn ended with, when the backend keeps one (an `unsupported` turn's). */
  ending: string | null
  /** What its message changed in the notes about the person; `null` for nothing. */
  noted: Noted | null
}

/** What a message changed in the notes about the person (web/API.md). */
export interface Noted {
  /** The notes it gave that still stand as they were written, but for the `open` ones. */
  lines: string[]
  /** Those of what is still open: to do, decide or talk about some other time. */
  open: string[]
  /** How many older notes it took out that can be put back, but for the `settled` ones. */
  out: number
  /** How many of what was still open it took out that can be put back. */
  settled: number
}

/**
 * An item, by its store's own stable id (always a string on the wire; every kind but an
 * email carries its kind in it: `reminder-42`, `event-7`). `kind` is one of `mail`, `draft`,
 * `reminder`, `event`, `memory`, `person`, `file`; Mail's Drafts tab lists drafts,
 * Calendar's rows are events and reminders, the Clock's are reminders, and Knowledge's are
 * memories, people and files.
 */
export interface Ref {
  kind: string
  id: string
}

/**
 * One conversation of a Mail list, at its position on the list (from 1): its sender,
 * subject and date are its newest message's.
 */
export interface MailRow {
  ref: Ref
  pos: number
  sender: string
  subject: string
  /** Written for a person ("9:27 AM", "Yesterday"). */
  when: string
  /** How many messages the conversation has; 1 for a single email. */
  count: number
  /** Any message in it is unread. */
  unread: boolean
  starred: boolean
  /** A draft answers it: the row says "Draft". */
  draft: boolean
}

/** One message of an open email. Its text is someone else's: shown as plain text only. */
export interface MailMessage {
  who: string
  when: string
  text: string
  unread: boolean
}

/**
 * An email open in Mail (`GET /v0/apps/mail/items/{id}`): its messages newest first, and the
 * drafts that answer it, oldest first, which it shows after its messages.
 */
export interface OpenEmail {
  ref: Ref
  subject: string
  messages: MailMessage[]
  drafts: OpenDraft[]
}

/**
 * One draft of Mail's Drafts tab, at its position on the list: whom it is to, its subject,
 * the first words of its text, and when it was last changed. The person's own text.
 */
export interface DraftRow {
  ref: Ref
  pos: number
  to: string
  subject: string
  preview: string
  /** Written for a person ("9:27 AM", "Yesterday"). */
  when: string
}

/**
 * A draft open in Mail (`GET /v0/apps/mail/items/draft-{id}`): its recipient, subject and
 * whole text as stored, when it was changed, and, for a reply, the conversation it answers:
 * its ref, and its subject (`null` when the copy of the mailbox does not hold that email);
 * and whether Gmail asks its own confirmation of its send (`confirms`: the page then asks
 * none of its own before the press, and puts Gmail's to the person when it comes).
 */
export interface OpenDraft {
  ref: Ref
  to: string
  subject: string
  body: string
  when: string
  reply: { ref: Ref; subject: string | null } | null
  confirms: boolean
  /** One delivery is in flight, or its outcome needs checking in Gmail. */
  sending?: true
  unconfirmed?: string
}

/** One reminder of a Reminders or a Calendar list, at its position on the list. */
export interface ReminderRow {
  ref: Ref
  pos: number
  text: string
  /**
   * Written for a person ("Monday, December 7 at 4:00 PM"); on Calendar, in a list of one
   * day, its time alone ("4:00 PM", "Any time"), but for an overdue one.
   */
  when: string
  /** The day as stored, `YYYY-MM-DD`: what its form starts from. */
  date: string
  /** The time of day as stored, `HH:MM`, or `null` for none. */
  time: string | null
  done: boolean
  /** Not done, and of a day before today. */
  overdue: boolean
  /** Its notes, the person's extra details, or `null` for none. */
  note: string | null
}

/** One event of a Calendar list, at its position on the list. */
export interface EventRow {
  /** Older events have no recorded origin. */
  origin?: 'demo' | 'local'
  ref: Ref
  pos: number
  title: string
  /**
   * Written for a person: its times alone in a list of one day ("10:00–11:00 AM"), with
   * its day in a list of several days or when it ends on another day ("Monday, December
   * 7, 2:00–3:30 PM").
   */
  when: string
  /** The day it starts as stored, `YYYY-MM-DD`, and its start and end times, `HH:MM`: what its form starts from. */
  date: string
  start: string
  end: string
  /** Where it is, when it says. */
  where: string | null
  /** The address of who invited the person, for an invitation; null for their own event. */
  invited_by: string | null
}

/** One row of a Calendar list: an event, or a reminder not done, told by its ref's kind. */
export type CalendarRow = EventRow | ReminderRow

/** One thing still to come today on the Clock, at its position on the list. */
export interface ClockRow {
  ref: Ref
  pos: number
  text: string
  when: string
}

/**
 * The kinds of Knowledge's items: what Splash keeps about the person (memories, people,
 * files), and the spaces the person files them into, an area of their life each.
 */
export type KnowledgeKind = 'memory' | 'person' | 'file' | 'space'

/**
 * One item of Knowledge's list, at its position on the list, of one shape whatever its
 * kind: a memory's text, a person's name, a file's name or a space's name (`title`), one
 * muted line (`line`, possibly empty; a space's says "Archived" when it is, how many
 * things are filed in it, and what it is for), and when it was observed, changed or added
 * (`date`, ISO 8601 in UTC; `null` when the store has none). `progress` is how far a file
 * being read is (`of` is 0 until its number of passages is known), else `null`. A space's
 * row alone says whether it is archived (`archived`).
 */
export interface KnowledgeRow {
  ref: Ref
  pos: number
  kind: KnowledgeKind
  title: string
  line: string
  date: string | null
  progress: { done: number; of: number } | null
  archived?: boolean
}

/** A row of any app's list. */
export type Row = MailRow | DraftRow | CalendarRow | ClockRow | KnowledgeRow

/** Plain words of a Knowledge item opened. */
export interface TextBlock {
  type: 'text'
  text: string
}

/** Label and value rows, such as an address and whether it is confirmed (`state`). */
export interface LinesBlock {
  type: 'lines'
  rows: { label: string; value: string; state: string | null }[]
}

/** Other Knowledge items, each opened by its ref; `line` as its row has it, or how it is related. */
export interface LinksBlock {
  type: 'links'
  items: { ref: Ref; title: string; line: string }[]
}

/**
 * The chat a memory came from: `exists` false when that chat was deleted (its `title` and
 * `date` are then `null`); else `date` is the moment of its last message.
 */
export interface ChatBlock {
  type: 'chat'
  thread_id: string
  title: string | null
  date: string | null
  exists: boolean
}

/** A block of a Knowledge item opened: a closed set; one of a type the page does not know is left out. */
export type KnowledgeBlock = TextBlock | LinesBlock | LinksBlock | ChatBlock

/**
 * A section of a Knowledge item opened: its heading, its blocks, and how many rows they
 * show (`count`, the number after its heading; `null` for a section drawn with none).
 */
export interface KnowledgeSection {
  heading: string
  blocks: KnowledgeBlock[]
  count?: number | null
}

/**
 * A Knowledge item opened (`GET /v0/apps/knowledge/items/{id}`), one shape whatever its
 * kind, so the page draws it without knowing the kind: its title, a muted subtitle, its
 * sections of blocks, and what `.../act` takes for it (`actions`).
 */
export interface OpenKnowledge {
  ref: Ref
  kind: KnowledgeKind
  title: string
  subtitle: string | null
  sections: KnowledgeSection[]
  actions: string[]
}

/** The text Splash read from a file (`GET …/items/{id}/text`): whole, or its first characters (`cut`). */
export interface FileText {
  text: string
  cut: boolean
}

/**
 * A space made by hand (`POST /v0/apps/knowledge/spaces`): its ref, and the quiet line
 * written in the chat on the screen (`null` with none).
 */
export interface MadeSpace {
  changed: Ref[]
  line: string | null
}

/** The open item of each app that has one, as `GET /v0/apps/{app}/items/{id}` gives it. */
export interface OpenItems {
  /** An email, or a draft (its ref's kind says which). */
  mail: OpenEmail | OpenDraft
  knowledge: OpenKnowledge
}

/** An item open in the island, by its app: an email or a draft in Mail, or a Knowledge item. */
export type OpenItem = { app: 'mail'; item: OpenEmail | OpenDraft } | { app: 'knowledge'; item: OpenKnowledge }

/** One tab along the top of an app's list ("All", "Today"). */
export interface AppTab {
  id: string
  label: string
}

/** The apps the island holds. */
export type AppId = 'mail' | 'reminders' | 'calendar' | 'clock' | 'knowledge'

/**
 * An app as `GET /v0/apps` lists it: the kinds of its items (`kind` is the first of
 * them; Knowledge holds four), whether it takes search words (`search`) and opens an
 * item (`open`), the hand actions it takes, and its tabs (the first is where it opens;
 * none for the Clock).
 */
export interface AppInfo {
  app: AppId
  title: string
  kind: string
  kinds: string[]
  search: boolean
  open: boolean
  actions: string[]
  tabs: AppTab[]
}

/** One batch of an app's list (`GET /v0/apps/{app}/items`); `next` asks for the batch after it. */
export interface Items<R extends Row = Row> {
  rows: R[]
  next: string | null
  /** The backend's short words for the list ("unread emails"). */
  what: string
}

/** What a list the assistant showed is: its tab, the person's search words, and its words. */
export interface What {
  tab: string | null
  q: string | null
  label: string
}

/**
 * A list or an item the assistant showed (the `show` event): its rows, and the item open
 * on it in full. `what` is `null` for an item opened with no list.
 */
export interface Show {
  id: string
  app: AppId
  what: What | null
  rows: Row[]
  next: string | null
  open: OpenEmail | null
}

/**
 * The `show` that closes the island: the assistant closed the app on the screen. It is no
 * part of its turn, so its turn's line has no Open for it.
 */
export interface ShowClosed {
  app: null
  open: null
}

/** A show as a chat records it: its rows read again with the chat, the item open on it by its ref. */
export interface ShownList extends Omit<Show, 'open'> {
  open: Ref | null
}

/** A question waiting in a chat (`GET /v0/waiting`), with the items it is about. */
export interface WaitingQuestion {
  thread_id: string
  request_id: string
  /** The question's title. */
  title: string
  /** The chat's title. */
  thread_title: string
  refs: Ref[]
}

/**
 * What is on the person's screen as a message is sent (web/API.md, "What is on the
 * screen"): the app, which list (a tab, their search words, or a list the assistant
 * showed), the rows on the screen by their ref and position, and the item open.
 */
export interface Screen {
  app: AppId
  what: { tab: string | null } | { q: string } | { shown: string }
  rows: { ref: Ref; pos: number }[]
  open: Ref | null
}

/** Only positions within the verified day leave the browser. */
export interface TodayScreen {
  app: 'today'
  view: string
  kind: 'item' | 'finding' | 'idea' | 'opening' | 'transfer' | 'overlap'
  indices: number[]
}

export type MessageScreen = Screen | TodayScreen

export interface Thread {
  /** The line Splash opened the first meeting with: this chat's first words, in no turn. */
  hello?: string
  thread_id: string
  pinned?: true
  title: string
  turns: Turn[]
  running: boolean
  naming: boolean
  /** What was said in it is being noted: the chat is read again until it is done. */
  noting: boolean
  memory: Memory
  memory_paused?: true
  deleting: boolean
  /** ISO 8601, UTC. */
  created_at: string
  stats: Stats
}

export type TurnEvent =
  | { id: number; event: 'turn'; data: { thread_id: string; client_id: string } }
  /** A piece of the answer; `ending`: the sentence the turn ends with, written by the backend. */
  | { id: number; event: 'delta'; data: { text: string; ending?: boolean } }
  /** The assistant is writing a request: `label` is the sentence to show until its step begins. */
  | { id: number; event: 'naming'; data: { label: string } }
  /** A step began (or, after a yes, the change): `label` is the sentence to show while it runs. */
  | { id: number; event: 'tool_call'; data: { name: string; label: string } }
  /** That step ended: `line` is what it leaves in the turn's steps. */
  | { id: number; event: 'tool_result'; data: Step }
  | { id: number; event: 'decision'; data: Decision }
  /** A change was made without asking. */
  | { id: number; event: 'change'; data: Omit<ChangePart, 'type'> }
  | {
      id: number
      event: 'outcome'
      data: { request_id: string; outcome: 'done' | 'failed' | 'declined'; undo?: 'open' }
    }
  /** A change of an earlier turn was taken back, as the message asked: what its receipt offers now. */
  | { id: number; event: 'undone'; data: { request_id: string; undo: 'done' | null } }
  /** A list made, or an item opened, for the person; or the island closed. */
  | { id: number; event: 'show'; data: Show | ShowClosed }
  /** Items the assistant changed. */
  | { id: number; event: 'changed'; data: { refs: Ref[] } }
  /** A picture or a video was set to be made: the job as it stands. */
  | { id: number; event: 'job'; data: Job }
  /** What the answer used, once, before `done`. */
  | { id: number; event: 'sources'; data: { sources: Source[] } }
  | { id: number; event: 'done'; data: { stopped: StopCode | null } }

export type TurnEventKind = TurnEvent['event']
