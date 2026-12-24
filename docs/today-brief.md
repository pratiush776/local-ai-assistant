# Today brief

The brief answers “What changed, what needs a decision, and where is my day constrained?” A reader should be able to act on the main fact without opening the Island. The Island supplies the proof, the calculation, or a concrete next step.

## Choosing a surface

1. Start with the current local morning and permitted sources. Keep the latest version of each finding. Drop expired, withdrawn or superseded evidence. Routine entries live in Schedule. The next commitment and selected activity already appear in the notification stack.
2. Lead with verified changes. Preserve the producer’s choice of one optional decision through `initiative.surface`. Retain urgent updates even on quiet days. The model must not promote a background project or choose an alternative when the selected activity disappears.
3. When the day is ready, fewer than two findings lead and the user has not asked for quiet, derive up to two calendar observations. Show a conflict first. Otherwise, show a short change of location and a useful gap in time order. Never fill a quota with a calendar recap.
4. Group saved questions under Progress checks. When a structured progress check is available, show its question and the answer’s source name. Otherwise use the topic and source. On quiet or incomplete days use neutral topics. Evidence excerpts, personal materials and old versions belong in the Island. State missed or partial checks. An unavailable source cannot support a claim about what it contains.
5. Make a fact without additional evidence or an action plain text. Reserve the arrow, hover state and keyboard focus for rows that open something useful. A generic follow-up button alone does not qualify.

## What a producer supplies

Use [Finding](../src/assistant/today/findings.py) for evidence and [Morning](../web/src/core/day.ts) for the day snapshot. The client derives calendar calculations from that snapshot. Keep time, duration and eligibility in typed fields. No parsing of model prose for a clock change, calendar ID or action.

| Field | Contract |
| --- | --- |
| `id`, `version`, `expires_at` | Stable topic ID, version covering the facts and evidence, and a local expiry. Revalidate on refresh and before any write. |
| `kind`, `summary` | One concrete fact and its consequence or deadline, in ordinary language. Avoid duplicating an event description. A saved answer can include evidence after the topic separator. Never print the evidence portion on the page. |
| `initiative` | The server decides `brief` or `context`, explains relevance in `reason`, and supplies a specific question if a reply is needed. Do not print internal ranking explanations or raw source material as a headline. |
| `sources` | Original evidence with a recognisable label, text and any known date or safe link. Preserve provenance and conflicting information. Do not invent a second source. |
| `schedule_change` | Supply title, previous start, new start and end as ISO local wall times. A verified calendar notice supplies the receipt time. For a comparison of two local checks, leave receipt time null and cite the earlier observation. |
| `logistics`, `research`, `comparison`, `practice` | Supply the applicable structured reason, uncertainty, supporting observations, question or next step. Use existing actions only. |

## What a tap adds

| Situation | On the page | In the Island |
| --- | --- | --- |
| Time change | “Workshop moved 20 min earlier, to 10 AM.” | Previous start, new range, receipt time, time to start, sources and a jump to the changed hour. |
| Conflict or short transfer | Commitments in conflict, or the time between named venues. | Both entries with actual times and places, the constraint and a jump to Schedule. A gap never proves a trip is feasible. |
| Planning window | Length and endpoints of the longest remaining bounded gap. | Compare the alternatives and see which commitment, departure or reminder ends each one. Jump to the highlighted window. |
| Decision or research | The decision, blocker or deadline. | Relevant source, reasoning, limitations, and an applicable reply or action. |
| Saved progress | The question and source, or just the topic when checks are incomplete or quiet. | Dated note, correction if any, and why Splash checked. |

## Sources shared by both profiles

While background jobs are enabled, Splash checks the local calendar at launch and hourly. It keeps only times and digests for today and tomorrow. A changed start for the same local event can lead the brief until the event ends. Renamed, deleted or reverted events cannot support that claim.

Yesterday’s explicit next step can supply a short starter until the user makes or dismisses a plan. Reminders due today without a time can offer a five-minute start. Show at most three unscheduled starters. Check slots against commitments and plan blocks again when scheduling. Completing one of these sessions leaves the reminder and the plan intact. If no next commitment bounds the opening, omit finish and spare-time estimates.

The prepared sample records include fictional evidence and permissions for additional activities. Personal profiles never inherit those permissions. They do not read Mail or chat history for the brief.

Once a day Splash looks up the public topics the person approved in **Settings → Today** ([contract](../web/API.md#daily-preparation)). What it found leads the brief that day with its sources and limits. With no topic approved, nothing is searched. Opening the brief never starts a search.

## Overview notifications

A notification answers what is relevant now and when it matters. Use the [toast stack](../web/src/components/ToastStack.tsx) above the composer. Give each preview one live entry, a stable opaque identity for this occurrence, a category and icon, a title, and at most one short line of context. Add timing only when the source verifies it. Avoid raw notes and internal reasons. Skip any preview that cannot open useful details.

| Category | Preview | Island |
| --- | --- | --- |
| Up next or Now | Next commitment or reminder, time range or due time, countdown to departure, start or end, and location if known. | Full notes, changed location or departure when available, relevant edits and a jump to that time in Schedule. |
| Suggested or Paused | Selected activity, duration, a short reason or saved position. A verified gap adds a finish estimate and time to spare. | Steps, materials, supporting sources and available scheduling or resume actions. |

Newly eligible entries go above existing ones. On simultaneous arrival, show the commitment first. Refresh countdowns in place. Drop stale entries and give materially changed times a new identity. Reuse the same selection when asking Splash about an open detail.

The stack stays until the item expires or the user dismisses it. Swiping either way or using the close button hides the preview for that browser tab and local day. This leaves the calendar, activity, notes and draft untouched. Store only ordering and dismissal references. Resetting the demo clears those preferences. Keep approvals and short-lived undo controls in their existing flows.

## Still open

Under the brief stands a short list of what the person left for another time: something to do, decide or talk about some day, said in passing in any chat. It stands under “Nothing scheduled today” as well. The entries are the notes about the person of the kind `open` ([contract](../web/API.md#notes-about-the-person)), the newest first, each with the day it was told. Five show at first, the rest on request. A person ticks one off or starts a chat about it from there.

The list is no part of the brief. It never leads the brief, fills an empty row in it or changes “Nothing scheduled today”. Its entries have no time, so they are never counted as commitments, placed in Schedule or shown as notifications. When there is nothing open or the notes cannot be read, the page leaves the list out without a word.

## Calendar rules

[Calendar insights](../web/src/core/dayBrief.ts) use the same [timeline](../web/src/core/dayAgenda.ts) as Schedule. Use the day clock, not the browser’s current time. A reminder interrupts the interval and the following window starts one minute later. Travel begins at the recorded departure. Compare only intervals with a real ending. Omit a gap when the current budget is unknown or inconsistent. Never infer free time through midnight.

The default thresholds are 20 minutes for the featured planning window and 45 minutes for a transfer between distinct named locations without a known departure. These are presentation choices, not travel estimates. Skip a lone current countdown and avoid proposing a tight transfer as a work window. The time picker and server remain responsible for validating changes. Opening a brief detail, previewing a slot or jumping to Schedule does not save anything.

## Asking from an open detail

The bottom composer can start a normal chat about the item in the Island. Keep the question as written. Resolve its reference against the live view at send time, including when a message was queued. Use the selected event or reminder and its notes, the finding and its evidence, the activity and its steps, or the specific calendar comparison. For a gap, include the start, end and next commitment. If the evidence changed, ask the user to reopen the item before answering. A selection never grants permission to make a change.

Closing the Island or switching tabs leaves the draft intact. A foreground app supplies its own context. The separate question field inside a finding still serves its existing review workflow.
