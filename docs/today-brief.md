# Today brief

The brief answers “What changed, what needs a decision, and where is my day constrained?” A reader should be able to act on the main fact without opening the Island. The Island supplies the proof, the calculation, or a concrete next step.

## Choosing a surface

1. Start with the current local morning and permitted sources. Keep the latest version of each finding. Drop expired, withdrawn or superseded evidence. Routine entries live in Schedule. The next commitment and the selected activity already have cards.
2. Lead with verified changes. Preserve the producer’s choice of one optional decision through `initiative.surface`. Retain urgent updates even on quiet days. The model must not promote a background project or choose an alternative when the selected activity disappears.
3. When the day is ready, fewer than two findings lead and the user has not asked for quiet, derive up to two calendar observations. Show a conflict first. Otherwise, show a short change of location and a useful gap in time order. Never fill a quota with a calendar recap.
4. Keep progress notes in Related items, with the topic and source name on the page. On quiet or incomplete days use neutral topics. Verbatim text, personal materials and old versions belong in the Island. State missed or partial checks. An unavailable source cannot support a claim about what it contains.
5. Make a fact without additional evidence or an action plain text. Reserve the arrow, hover state and keyboard focus for rows that open something useful. A generic follow-up button alone does not qualify.

## What a producer supplies

Use [Finding](../src/assistant/today/findings.py) for evidence and [Morning](../web/src/core/day.ts) for the day snapshot. The client derives calendar calculations from that snapshot. Keep time, duration and eligibility in typed fields. No parsing of model prose for a clock change, calendar ID or action.

| Field | Contract |
| --- | --- |
| `id`, `version`, `expires_at` | Stable topic ID, version covering the facts and evidence, and a local expiry. Revalidate on refresh and before any write. |
| `kind`, `summary` | One concrete fact and its consequence or deadline, in ordinary language. Avoid duplicating an event description. A saved answer can include evidence after the topic separator. The page uses only its topic. |
| `initiative` | The server decides `brief` or `context`, explains relevance in `reason`, and supplies a specific question if a reply is needed. Do not print internal ranking explanations or raw source material as a headline. |
| `sources` | Original evidence with a recognisable label, text and any known date or safe link. Preserve provenance and conflicting information. Do not invent a second source. |
| `schedule_change` | For a verified move, supply title, previous start, new start and end, and received time from the same calendar notice. Use ISO local wall times on the displayed day. Omit when unavailable. |
| `logistics`, `research`, `comparison`, `practice` | Supply the applicable structured reason, uncertainty, supporting observations, question or next step. Use existing actions only. |

## What a tap adds

| Situation | On the page | In the Island |
| --- | --- | --- |
| Time change | “Workshop moved 20 min earlier, to 10 AM.” | Previous start, new range, receipt time, time to start, sources and a jump to the changed hour. |
| Conflict or short transfer | Commitments in conflict, or the time between named venues. | Both entries with actual times and places, the constraint and a jump to Schedule. A gap never proves a trip is feasible. |
| Planning window | Length and endpoints of the longest remaining bounded gap. | Compare the alternatives and see which commitment, departure or reminder ends each one. Jump to the highlighted window. |
| Decision or research | The decision, blocker or deadline. | Relevant source, reasoning, limitations, and an applicable reply or action. |
| Saved progress | Topic and source name. | Dated note, correction if any, and why Splash checked. |

## Calendar rules

[Calendar insights](../web/src/core/dayBrief.ts) use the same [timeline](../web/src/core/dayAgenda.ts) as Schedule. Use the day clock, not the browser’s current time. A reminder interrupts the interval and the following window starts one minute later. Travel begins at the recorded departure. Compare only intervals with a real ending. Omit a gap when the current budget is unknown or inconsistent. Never infer free time through midnight.

The default thresholds are 20 minutes for the featured planning window and 45 minutes for a transfer between distinct named locations without a known departure. These are presentation choices, not travel estimates. Skip a lone current countdown and avoid proposing a tight transfer as a work window. The time picker and server remain responsible for validating changes. Opening a brief detail, previewing a slot or jumping to Schedule does not save anything.

## Asking from an open detail

The bottom composer can start a normal chat about the item in the Island. Keep the question as written. Resolve its reference against the live view at send time, including when a message was queued. Use the selected event or reminder and its notes, the finding and its evidence, the activity and its steps, or the specific calendar comparison. For a gap, include the start, end and next commitment. If the evidence changed, ask the user to reopen the item before answering. A selection never grants permission to make a change.

Closing the Island or switching tabs leaves the draft intact. A foreground app supplies its own context. The separate question field inside a finding still serves its existing review workflow.
