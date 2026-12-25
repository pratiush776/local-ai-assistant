---
name: Splash — the simple chat
description: Companion direction, Bone scheme. Soft shapes, two inks on warm paper, one amber dot. Organized and clean. A light and a dark theme share one set of token names.
status: Step 2 (let it act) added the question card, the changes made at once and their receipts. The responsive rules bind every screen of every later step. The sources view, files and the rest get their sections when each is designed.
colors:
  bone: "#F0EEEA"
  paper: "#FBFAF8"
  tint: "#EFECE6"
  rule: "#DFDCD6"
  ink: "#1A1A1A"
  ink-muted: "#5F5C57"
  amber: "#D4861A"
  now-line: "#000000"
  bubble: "#1A1A1A"
  on-bubble: "#FBFAF8"
  danger: "#B3261E"
  on-danger: "#FBFAF8"
colors-dark:
  bone: "#1C1B19"
  paper: "#262522"
  tint: "#302E2B"
  rule: "#3B3936"
  ink: "#EDE8DF"
  ink-muted: "#A9A49B"
  amber: "#E3A24C"
  now-line: "#EDE8DF"
  bubble: "#33312D"
  on-bubble: "#EDE8DF"
  danger: "#F2857B"
  on-danger: "#1C1B19"
typography:
  display:
    fontFamily: "'Bricolage Grotesque', system-ui, sans-serif"
    fontSize: "clamp(2rem, 1.5rem + 2vw * var(--ui-scale), 2.75rem)"
    fontWeight: 700
    lineHeight: 1.05
    letterSpacing: "-0.03em"
  clock:
    fontFamily: "'Bricolage Grotesque', system-ui, sans-serif"
    fontSize: "clamp(2.75rem, 1.75rem + 6cqi, 4rem)"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "-0.03em"
  title:
    fontFamily: "'Bricolage Grotesque', system-ui, sans-serif"
    fontSize: "1.125rem"
    fontWeight: 700
    letterSpacing: "-0.01em"
  panel-title:
    fontFamily: "'Bricolage Grotesque', system-ui, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 700
    letterSpacing: "-0.01em"
  body:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "1.03125rem"
    fontWeight: 400
    lineHeight: 1.6
  message:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.45
  status:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "0.96875rem"
    fontWeight: 500
  row:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 500
  chip:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "max(0.875rem, var(--text-mark))"
    fontWeight: 600
  label:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "max(0.84375rem, var(--text-mark))"
    fontWeight: 600
  meta:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "var(--text-label)"
    fontWeight: 400
  mark:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "clamp(0.75rem / var(--ui-scale), 0.9231rem / var(--ui-scale) - 0.1922vw, 0.828rem / var(--ui-scale))"
    fontWeight: 600
  passage:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "0.96875rem"
    fontWeight: 400
    lineHeight: 1.55
rounded:
  panel: "1.5rem"
  bubble: "1.25rem"
  card: "1.25rem"
  bubble-tail: "0.375rem"
  row: "0.75rem"
  pill: "999px"
spacing:
  gutter: "0.75rem"
  panel-padding: "1rem"
  turn-gap: "2rem"
  column: "45rem"
  measure: "40rem"
  source-panel: "22.5rem"
components:
  page:
    backgroundColor: "{colors.bone}"
    textColor: "{colors.ink}"
  chats-panel:
    backgroundColor: "{colors.paper}"
    rounded: "{rounded.panel}"
  chat-row-selected:
    backgroundColor: "{colors.tint}"
    rounded: "{rounded.row}"
  bubble-user:
    backgroundColor: "{colors.bubble}"
    textColor: "{colors.on-bubble}"
    rounded: "{rounded.bubble}"
  source-tag:
    backgroundColor: "{colors.paper}"
    borderColor: "{colors.rule}"
    rounded: "{rounded.pill}"
  source-panel:
    backgroundColor: "{colors.paper}"
    rounded: "{rounded.panel}"
  question-card:
    backgroundColor: "{colors.paper}"
    borderColor: "{colors.rule}"
    rounded: "{rounded.card}"
  composer:
    backgroundColor: "{colors.paper}"
    borderColor: "{colors.rule}"
    rounded: "{rounded.pill}"
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
  button-quiet:
    backgroundColor: "{colors.tint}"
    textColor: "{colors.ink}"
---

# Design System: Splash's simple chat

## Overview

**Creative North Star: "The Clear Desk"**

_(A name for what was asked for: organized and clean. Rename it if another word fits.)_

A desk with one sheet of paper on it. The conversation is that sheet; the list of chats is
a tray at its side; the composer is the pen. Nothing else is on the desk. The system reads
as calm through **subtraction**: every element that could be removed was removed, and what
stayed has one place and one job.

**Chosen along the way (2026-12-03):** the Companion direction over an editorial page and
a dark console, because it felt the most organized and clean; then the Bone scheme over a
cool grey with a blue accent and a dark version.

**Confirmed rejections:** a coloured ground (the first draft's periwinkle, indigo and
marigold); an avatar beside each answer; a bubble around the assistant's answers; preview
lines under chat titles; a shadow under the composer; a second filled button in the
composer.

**Key characteristics:**
- Two inks on warm paper: `ink` on `bone`, with `paper` for the few raised surfaces.
- One amber dot, spent in exactly one place: the assistant is working.
- Only your words sit in a bubble. The assistant's answer is plain text on the page.
- Soft geometry: pills, circles and generous radii. No hard corners, no shadows.
- Small, fast motion with a reason (see Motion). Nothing moves for decoration.

## Colors

| Token | Hex | Role |
|---|---|---|
| `bone` | `#F0EEEA` | The page. |
| `paper` | `#FBFAF8` | Raised surfaces: the chats panel, the composer, a source's tag and its panel. |
| `tint` | `#EFECE6` | On paper only: the selected chat, a quiet button, a disabled send, a question card's warning. |
| `rule` | `#DFDCD6` | Hairlines: the composer's edge, a chip's edge, dividers. |
| `ink` | `#1A1A1A` | Text, your bubble, the one filled button. |
| `ink-muted` | `#5F5C57` | Secondary text. 5.7:1 on bone, 6.4:1 on paper. |
| `amber` | `#D4861A` | The working dot. Nothing else. |
| `now-line` | `#000000` | The dotted line over Schedule. |
| `bubble` | `#1A1A1A` | Your message's bubble. |
| `on-bubble` | `#FBFAF8` | The text in it. |
| `danger` | `#B3261E` | Deleting: the word "Delete" in a chat's menu, and the fill of a Delete (or Erase) asked to confirm in the island (see A delete asked in place). |
| `on-danger` | `#FBFAF8` | The word on a `danger` fill. 6.3:1. |

### The dark theme

The same names, re-valued: a soft, warm black and a warm white, never pure black or
pure white.

| Token | Light | Dark | Note for dark |
|---|---|---|---|
| `bone` | `#F0EEEA` | `#1C1B19` | The page: a warm, softened black. |
| `paper` | `#FBFAF8` | `#262522` | Raised surfaces are one step lighter than the page. |
| `tint` | `#EFECE6` | `#302E2B` | |
| `rule` | `#DFDCD6` | `#3B3936` | |
| `ink` | `#1A1A1A` | `#EDE8DF` | A warm white. 14:1 on the page. |
| `ink-muted` | `#5F5C57` | `#A9A49B` | 6.7:1 on the page, 6:1 on paper. |
| `amber` | `#D4861A` | `#E3A24C` | A little lighter, to hold on the dark page. |
| `now-line` | `#000000` | `#EDE8DF` | Matches the light ink on dark cards. |
| `bubble` | `#1A1A1A` | `#33312D` | A quiet raised tone: the bubble is not the brightest thing on a dark page. |
| `on-bubble` | `#FBFAF8` | `#EDE8DF` | 11:1 on the bubble. |
| `danger` | `#B3261E` | `#F2857B` | Lighter, to read on dark paper. |
| `on-danger` | `#FBFAF8` | `#1C1B19` | Dark on the lighter red: 6.9:1. |

**In the island** (its own soft charcoal in both themes) `danger` and `on-danger` take the
island's values: a light red fill, `#F2857B` (`#F7A196` in the dark theme), with `#1A1A1A`
on it. The fill stands off the island at 5.1:1 (3.3:1 in the dark theme) and its word reads
at 7:1 (8.7:1); a test reads them in `tokens.css`.

**The Token Rule.** A component names a token and never a hex value. The one filled button
is "`ink` with `bone` text", so in the dark theme it turns light by itself. Your bubble
has its own pair (`bubble`, `on-bubble`): ink in the light theme, a quiet raised tone in
the dark one. This is what makes the theme a switch and not a second design.

**The theme switch.** The app follows the system's setting until the switch is used; the
choice is then remembered on that device. The page's own colour (the browser's theme
colour and the installed app's frame) follows the theme.

**The One Dot Rule.** Amber appears once per screen at most, as the 0.625rem dot that says the
assistant is working. It never colours text, a button, a link or a border.

**The Two Surfaces Rule.** There are two tones of surface and no third (your bubble is a
message, not a surface). Separation comes
from the step between bone and paper, a hairline, or space.

## Typography

Two families, one role each. **Bricolage Grotesque** names things (the greeting, a chat's
title, "Chats"). **Figtree** says everything else. Hierarchy comes from size and weight;
there is no uppercase and no letter-spaced label.

- Answers are `body` (1.03rem / 1.6) at a measure of at most 40rem.
- Your message is `message` (1rem / 1.45) in the bubble.
- A chat's title at the top of its conversation is `panel-title` (Bricolage Grotesque
  700, 1.25rem, `ink`): a size above the chat's text, so the two never compete. It is
  left-aligned in the bar, one side-padding away from whatever is at its left: the docked
  panel's edge, or the corner's buttons when the panel is closed. Chat details sit at the
  bar's right edge and balance it.
- Every size follows the fluid root (see Responsive). A source's number, `mark`, sets
  the reading floor for labels, metadata and chips at 12px at the default browser size.
- The passage Splash read, in a source's panel, is `passage` (0.97rem / 1.55).
- Emphasis inside an answer is weight 600, never colour.
- Weights in use: 400, 500, 600 for Figtree; 700 for Bricolage Grotesque.

## Layout

- **Page:** a 0.75rem gutter all round, on bone.
- **Chats panel:** a paper panel at the left, `clamp(15rem, 24vw * var(--ui-scale), 17.5rem)` wide, the full
  height. It can be closed and opened again (see Chats panel). In a narrow window it is a
  full-screen sheet opened from the top-left button.
- **Conversation:** one centred column, 54rem at most. Your bubbles align right and take
  at most 78% of it (84% in a narrow window); answers align left at a 40rem measure.
- **Rhythm:** 2rem between turns; 0.875rem between an answer and its source tags.
- **Composer:** the same 54rem column, pinned to the bottom of Today and each conversation. With a detail open, the placeholder identifies what Splash can answer about. Sending uses the item visible at that moment. Closing it keeps the draft and clears the reference.
- **Today** opens at launch. The greeting and local date sit on the left, opposite a single lightly tinted pill for Overview and Schedule. The selected segment slides across the pill as the panel enters from the corresponding side. Swipe left for Schedule or right for Overview with one finger or a horizontal trackpad gesture. Vertical scrolling, drag placement and open Islands take priority. Reduced motion skips the slide. On small screens the date shortens and the tabs keep their labels. The compact header spans a wider row with extra space before the section heading. The [brief](../docs/today-brief.md) leads with changes and decisions, then highlights conflicts, tight transfers or useful gaps. Only rows with more to show open the Island. Progress checks show the saved question and its source on full-width rows. The Island keeps the dated answer and supporting material. Their padded hover and the brief rows use the same faint paper tint. The information button explains missing overnight Mail coverage. Failed checks remain in the brief. The [notification stack](../docs/today-brief.md#overview-notifications) sits slightly inside the composer edges. New arrivals appear first. Opening a preview shows its live entry in the Island. A horizontal swipe on the notification or its close button dismisses only that preview. Sending the first message opens a conversation.
- **Still open** stands on Today under the brief, and under "Nothing scheduled today" as well: what the person left for another time, the newest first. The brief and the list scroll together; the notification stack keeps its place. It is there on a live day with at least one thing in it, and says nothing about notes it could not read. The heading is the brief's. A row holds the reminders' round tick, its ring in line with the heading's left edge, the words in the size of the brief's rows, the day it was told under them (`meta`, `ink-muted`: "Today", "Yesterday", "Monday" within the week, then "December 12"), and **Talk** (semibold) at its end. A `rule` hairline stands between two rows. Long words wrap beside the button. Five rows at most; **All 8** under them shows the rest in place and goes, the focus on the first row it brought.
  - **Ticked**, a row stays where it is, struck through, with **Undo** in Talk's place, until Overview is left. Undo, or the circle again, brings it back. A change that failed is drawn back with one line under the row: "Couldn’t tick that off. Try again.", "Couldn’t bring that back. Try again." or "That can’t be brought back any more."
  - **Talk** begins a chat with "Let's talk about this: Redo the CV." as the person's first message. Where Splash can listen the message is a spoken one: its answer is read aloud and the microphone stays open in the chat. Otherwise it is a typed one and the cursor stands in the chat's message box. An app or an item open on Today does not go along. When the chat could not be made, the row says "Couldn’t start a chat. Try again."
- **Schedule** opens at the current time or the hour selected from a brief detail. The timeline starts directly below the tabs, with an accessible summary of the current opening or commitment. Hide the scrollbar and keep wheel, touch and keyboard scrolling. Small dots at 35% opacity, spaced 0.4rem apart, mark the current minute above cards. The dots are centered and the line extends 0.6rem past each end of the hour lines, or 0.4rem on narrow layouts. The time stays in the day header. When the line leaves the pane, Now sits in the time gutter at the edge nearest that line and returns focus to the hours. Events and reminders share a card style. Open the Island to read their notes. The grid retains a linear time scale for drag placement and labels gaps where space allows. Proposed activities show current fit or a later candidate time. Two options fit without a carousel, with scroll controls reserved for overflow.
- **Splash** has a 2.52rem face shared with the closed Island. It stays at the top centre, follows the message field and shows when a turn is running. The island takes this same position for day details, questions and apps. An outside click or tap closes it. Typing in the composer keeps it open. The Island measures its content before expanding. Switching between day details keeps the shell open. Reversing a close restores the content immediately.
- **Density:** low in the conversation, compact in the list (2.75rem rows, 3rem in a
  narrow window).

## Responsive

**This section binds every screen, every component and every later step.** The app is
used full screen, in half of a split screen, in a small window and on a phone, and it has
to read well in each without anyone thinking about it.

**The Rem Rule.** Every size is written in `rem`: type, spacing, radii, control sizes,
widths. `em` is for a thing that should follow its own text (the padding of inline code).
`px` is for a hairline (1px) and the focus ring (2px), and nothing else. A test fails on
any other `px` in `src/`. Sizes written in `rem` follow the reader's own browser text
size and zoom.

**The fluid root.** Today, Chat and Apps share a 90% scale. The greeting, chats panel
and side padding apply the same scale to the viewport part of their sizing rules.

```css
html {
  --ui-scale: 0.9;
  --root-min: 0.90625rem;
  font-size: calc(var(--ui-scale) * clamp(var(--root-min), 0.8125rem + 0.2083vw, 1.0625rem));
}
```

| Window width | 1rem is | Answers (`body`) are |
|---|---|---|
| 720px and narrower (half of a split screen) | 13.05px | 13.46px |
| 1440px (full screen) | 14.4px | 14.85px |
| 1920px and wider | 15.3px | 15.78px |

In between it moves smoothly. **Touch** (`pointer: coarse`) starts at `--root-min: 1rem`
before scaling, giving a 14.4px root at the default browser size. Buttons with the
standard target size (`--spacing-11`) keep at least 44px of room. Field text stays
at least 16px to avoid zooming the page when the field takes focus.

**Two layouts, switched by the window's width** (written in `em`, so zoom moves it too):

| Window | Chats panel | Top bar |
|---|---|---|
| under 56rem (a phone, half of a split screen, a small window) | a full-screen sheet | Chats button, Splash, chat details and a Today shortcut from other screens. The chat title sits below. |
| 56rem and wider | docked at the left; can be closed | chat title on the left, Splash in the centre, chat details at right. When the panel is closed, Chats and Today are in reach. |

- The conversation column is fluid up to 45rem, with side padding `clamp(1rem, 4vw * var(--ui-scale), 2rem)`.
- Today uses a 1.375rem semibold greeting, or 1.125rem in a column narrower than 34rem. The larger display scale remains available to standalone views.
- **Nothing scrolls sideways** at any width from 320px up. Long words and addresses wrap;
  a table or a code block scrolls inside its own box.
- **Hover is an extra, never the only way.** What shows on hover (the copy button, a
  row's delete button) is always visible where the device can not hover
  (`@media (hover: hover)` guards the hiding).
- A dialog is `min(26rem, 100% - 2rem)` wide; a small panel `min(18rem, 100% - 1.5rem)`.

**The widths every screen is checked at before it is called done:** 320, 390, 720, 864,
1024, 1440 and 1920px, in both themes; and 1440px at 200% zoom.

## Elevation & Depth

**Flat.** No shadows anywhere. Depth is the tone step from bone to paper, and nothing
else. The composer is separated by a hairline, which turns to `ink-muted` while it holds
focus (ink was too loud: on a computer the field holds focus all the time). The
conversation's top bar is opaque bone with no line under it. The conversation leaves
beneath it through a short fade (1rem, a mask on the scrolling box): the one soft edge
in the system, and it paints no colour.

## Shapes

Soft and consistent: panels 1.5rem, bubbles 1.25rem with one 0.375rem corner pointing at
the speaker's side, list rows 0.75rem, chips and the composer full pills, buttons full
circles (2.75rem).

**The One Tail Rule.** The only asymmetric corner in the system is the bubble's tail.

## Motion

Motion is small, fast and has a reason: it confirms a press, shows where something came
from, or says work is under way. Nothing moves for decoration, and text being written
never animates. All of it is CSS (transitions, `@starting-style`, the open and closed
states the component kit exposes); there is no motion library.

**Tokens** (in `index.css`): `--ease-out: cubic-bezier(0.23, 1, 0.32, 1)`; durations
`--motion-press: 100ms`, `--motion-fast: 140ms`, `--motion-base: 200ms`. Only `transform`
and `opacity` move, and colours on hover.

| Where | Motion |
|---|---|
| Any button, a chat row, a suggestion | Hover: the background or text colour eases in `fast`. Press: `scale(0.97)` in `press`. |
| The chat menu, chat details | Opens from its button: opacity 0 to 1 and `scale(0.96)` to 1, `fast`, `ease-out`, with the transform origin at the button. Closes in `press`, opacity only. |
| The delete dialog | The dialog: opacity and `scale(0.96)` to 1 in `base`. The dimmed page: opacity in `base`. Closing: `fast`. |
| The chats panel, docked | Closing and opening: the panel slides and fades over `base` while the conversation takes or gives the room. |
| The chats panel, as a sheet | Slides in from the left over `base`; out in `fast`. |
| Your message, when sent | Appears with opacity 0 to 1 and a rise of 0.5rem, `base`. Recorded messages on opening a chat do not animate. |
| Copy to tick, send to stop | The two glyphs cross-fade with a slight scale, `fast`. |
| A chat's written name arriving | The old title fades out and the new one in, `base`. |
| A question card, when asked | Appears as your message does: opacity 0 to 1 and a rise of 0.5rem, `base`. A card read back with the chat does not animate. |
| A receipt taking a card's place | The card fades out and the receipt in, `fast`; its tick is drawn in from the left. |
| The receipt of a change made at once, arriving | As your message does: opacity 0 to 1 and a rise of 0.5rem, `base`; its tick is drawn in from the left. Read back with the chat, and when it is undone, nothing moves. |
| What was noted, arriving | Opacity 0 to 1, `base`. What is being read stays where it is. A row read back with the chat does not animate. |
| The first meeting's hello, leaving | Fades out and draws in to `scale(0.96)`, over the page already under it. |
| Its paper, docked | Slides in as the chats panel does, over `base`; the panel that takes its place fades in, `base`. |
| A line of the paper | Written in: a clip opens from left to right (680ms). Gone: it fades and moves 1rem to the left (400ms). |
| The paper after the goodbye, in a narrow window | Rises 2rem and fades in (400ms). |
| The working dot | Breathes (scale 1 to 1.5, 1.6s, ease-in-out, endless). |
| A chat being saved or deleted | Its row pulses (opacity 1 to 0.45, 1.8s, ease-in-out). |
| The caret after the words being written | Blinks (1.1s). |

**Never animated:** the answer's text as it arrives, scrolling, the theme switch, anything
done from the keyboard many times a day.

**Under `prefers-reduced-motion`** nothing moves: transitions are instant, the dot and the
caret are still, a busy row is simply muted.

## Components

### Wordmark
"Splash" in Bricolage Grotesque 700, 1.375rem, `ink`. It sits at the top of the chats panel and
nowhere else. No logo, no colour.

### Chats panel
Top to bottom, each part with room around it:

1. **The head:** the wordmark, and at its right one ghost circle that closes the panel
   (the sheet: its close button). Nothing else.
2. **Today** stays at the top while the conversations scroll. The entire row, including the trailing plus, opens the combined day and new conversation. The row has no border or selected fill. Reopening it returns to Overview and keeps the composer draft. Its threads stay visible just below it. Conversations have the same small indent under every heading.
3. **Yesterday, This week, Last week and Earlier** appear when they have conversations. The last message determines the local date, with weeks starting Monday and Yesterday shown separately. Each heading toggles its own chats in place. Groups start expanded and remember their own settings on this device.
4. The bottom rows open **Apps** and **Settings**. Apps opens the same drawer as pressing Splash. On Today, the regular profile also has **Private chat** above Apps. Sample profiles omit that action.

Closing the dock leaves Chats at the top left to reopen it and a shortcut to Today on the right. On a narrow screen Chats opens the full sheet.

### A chat's row
A title and, at its right end, one ghost circle with three dots: the chat's menu (name
"Chat options"). Where the device can hover it shows on hover of the row and on keyboard
focus; where it can not, always. The row carries no other mark.

**While a chat is being saved to memory or deleted** its row pulses slowly (the second
motion, see Motion), can not be opened, and its menu is off. If that chat is the one on
screen it stays, with the message field off and the line "Saving this chat to memory…"
until the save ends.

**The menu** is minimal: a small `paper` panel with a hairline edge (0.75rem corners,
about 11rem wide, rows 2.5rem high where a mouse is the pointer and 2.75rem on touch), two
rows and **no line between them**. It opens right beside the row's button, to its right
and level with the row, so it reads as belonging to that row (in the sheet, where there
is no room beside, it opens under the button).

| Row | When | What it does |
|---|---|---|
| "Save to memory" | not saved yet (off while the chat is answering) | Saves the chat to memory now. The chat stays. |
| "Saving…" (off) | being saved | |
| a tick and "Saved to memory" (off) | saved | |
| "Nothing to save" (off) | nothing said in it | |
| "Delete" in `danger` | always (off, with the reason as its title, while the chat is answering or being saved) | Opens the delete dialog below. |

Delete sits last, in `danger`, so it is never pressed by accident. If a save fails, one line says so at the top of the screen for a few
seconds: "Couldn't save that chat to memory."

### Deleting a chat
A dialog on `paper` (1.5rem corners, a hairline, no shadow) over the page dimmed with
`bone`. What it says depends on the chat's mark:

| The chat is | Title | Body | Buttons |
|---|---|---|---|
| saved, or empty | Delete this chat? | "The conversation is removed. What Splash learned from it stays in memory." (an empty chat: only the first sentence) | Cancel · **Delete** |
| not saved yet | This chat isn't in memory yet | "Splash hasn't saved anything from this chat to memory. If you delete it now, nothing from it will be remembered." | Cancel · Delete without saving · **Save to memory, then delete** |

The bold button is the one filled button (`ink`); the others are quiet (`tint`) or plain
text (Cancel). In a narrow window the buttons stack, the filled one first. Escape and
Cancel change nothing. After "Save to memory, then delete" the dialog closes, the row
stays, pulsing slowly, and goes when the saving is done. If the saving
fails the row comes back as it was and one line says so at the top of the screen:
"Couldn't save that chat to memory, so it was kept."

### Chat details
At the right edge of a conversation's top bar, opposite the title: a small ring that fills as the chat's
context fills, with the share beside it in `meta` ("32%"; the ring alone in a narrow
window). The ring's track is `rule` and its arc `ink-muted`, turning `ink` from 80%. It
opens a small `paper` panel with a hairline:

| Line | Example |
|---|---|
| Context | "5,240 of 20,480 tokens", a thin bar, and in `meta`: "How much of this chat Splash reads for each answer. When it fills up, older messages are folded into a summary." |
| Summarised | "2 times" (only when it has happened) |
| Your messages | "12" |
| Memory | "Saved" · "Not yet" · "Saving…" |
| Started | "Dec 2, 2:05 PM" |

Before the chat's first answer the ring is empty and Context reads "Nothing yet".

### Theme switch
A 2.75rem ghost circle at the foot of the chats panel: a moon in the light theme ("Switch to
dark theme"), a sun in the dark theme ("Switch to light theme").

### Settings: Today
One thing, always open, with no switch: **Topics to look up** (`row`, weight 500), at its
right `Off` or "2 approved" (`meta`, `ink-muted`), one muted line on what is sent and kept,
and the field, one phrase per line. **Approve searches** and **Cancel** stand under a field
that was changed, **Stop searches** under one that was not.
While a topic is approved, a `rule` hairline and under it **Daily check** with its hour, one
muted line, the state ("No check yet.", "Looking them up…", "Up to date.", "Some searches
failed. Splash will try again.", "The searches failed. Splash will try again.") with the time
of the last check, and **Run now**. A change of the hour never sends what is typed in the field.

### Settings: a switch row
One row for a feature switched on and off: its name (`row`, weight 500), one muted line
under it (`meta`, `ink-muted`), and the switch at the row's end, named by the row's name.
In a narrow window the name and the line wrap; the switch never shrinks.

- **The switch:** a track 2.6rem by 1.5rem, fully rounded: `rule` when off, `ink` when on.
  Its thumb is a `paper` circle of 1.1rem, 0.2rem inside the track, that moves across in
  150ms `ease-out`; under reduced motion it moves without animating. What takes a press
  reaches 2.75rem each way around the track, as every target does. Focus shows the
  page's 2px ring. Disabled (the feature is not set up on this Mac): 45% opacity, and it
  does not move.
- **Saving:** a switch moves at once and takes the backend's answer as the truth. Refused
  while Splash answers, it moves back and a line under the row says "Splash is answering.
  Try again in a moment."; any other failure moves it back with "Couldn't save that." The
  line goes at the next change that is taken.
- **Voice** (first in its section): "Splash listens and speaks, on this Mac." Off, only the
  switch row shows. Loading, the line is the working dot, breathing, and "Loading…"; away,
  "Away during a video": the rows of the spoken answers show under it at 45% opacity, out
  of reach. Ready, the voice's rows show as they are. Failed, a line says "Voice couldn't
  start. Switch it off and on to try again." and no rows show. Not set up: disabled, off,
  "Not set up on this Mac.", no rows.
- **Pictures** has its own section, after Voice: "Pictures Splash draws for you.", one row
  "Pictures" / "Splash draws a picture when you ask for one, on this Mac."; not set up,
  disabled with "Not set up on this Mac."
- **About** names each: Voice On, Off, Loading, Away or Not set up; Pictures On, Off or
  Not set up.

### Your message
A bubble (`bubble`, with `on-bubble` text), right-aligned.

### The answer
Plain `body` text on the page: paragraphs, lists and bold. No bubble, no avatar, no name.
A table sits in a hairline box that scrolls sideways. Code (a word or a block) sits on
`paper` inside a hairline: on the bone page `tint` can not be told apart in the light
theme. A link is underlined ink; an email address stays plain text.

**Copy.** Under a finished answer with text: one small ghost button with a copy glyph in
`ink-muted`. It copies the answer's text. For a moment the glyph becomes a tick and the
button says "Copied". Where the device can hover, it shows on hover or focus of that turn,
and always under the last answer; where it can not, always. Never while the answer is
still being written.

**What was noted.** Under the answer, above Copy: one row in `meta`, `ink-muted`, then
**Undo** (the control of a receipt, below). "Noted: Wants to move into design ·
Scared of starting over"; with " · an older note taken out" or " · 2 older notes taken out"
after them, never the words that went; "Taken out of your notes" when nothing was added.
What was left for another time comes after the notes: "Still open: Redo the CV · Decide
about the car". What is settled is counted last: "one thing no longer open", "2 things no
longer open", with a capital where the row begins with it. A long row wraps, Undo in the
middle beside it. It comes about as long after the answer as the notes take, for each message
that changed one, and stays with its turn. A screen reader is told it once, politely; it is
never spoken. Beside the first meeting's paper there is no row: the paper shows the notes and
tells the screen reader. Undo takes the row away at once; not undone, it comes back with "Couldn’t undo
that. Try again." under it.

### Sources
Everything the turn read for an answer: what the answer cites is numbered 1, 2, … in the order its text first cites it; what it read and
did not cite follows, unnumbered. In the text, a cited source's marker is its number in a
small paper pill (1.25rem) with a hairline, `mark` size (12px), muted ink, raised 0.125rem
(not a superscript's half line) after the sentence's punctuation ("trailhead.¹": the model
writes its tag before the period, the page draws the number after it), 0.25rem from it,
adding no height to the line. It is a target inside a sentence, at the pill's own size: a
larger one would cover the next marker and the lines above and below; the tag is the full
2.75rem target. A marker that names nothing cited is not drawn.
Under the finished answer, 0.875rem below it, one row: a muted label in `meta` in front,
"Sources" when the answer cites anything, "Read" when it cites nothing, then one tag per
source, all of one shape: a small paper chip with a hairline edge, 1.75rem tall, holding
the number (`mark`, muted, cited ones only), the kind's line icon (0.875rem, muted) and the
source's name in `meta`, semibold. A tag read and not cited has no number and its name in
muted ink: the same chip, quieter. The chip is small, its target is not: an unseen area
reaches 0.5rem above and below it, a whole 2.75rem on every pointer, inside the row's own
room so it covers no other target. Folded, the row keeps to one line at every width and
never wraps: at most three tags show from the `wide` switch up and two under it, then a
last tag of the same quiet shape, "+N" (read out "N more sources"), a button
(`aria-expanded`) that opens the rest in place, where they may wrap onto more lines (with
1rem between them, so their targets touch and never overlap), and becomes "Fewer". The
cited come first, so they are never folded away before the rest. When room is short a name
is cut with an ellipsis, and no tag is wider than 12rem, so one long name cannot take the
row; its whole name is still read out and shows in its panel. While the answer is written
no marker shows and there are no tags; a turn that read nothing has none, and no label or
empty row.

**The source's panel.** Every marker and every tag, cited or not, is a button that opens
its source's panel; while it is open, that source's marker and tag are drawn pressed
(`aria-pressed`, a muted-ink edge, the marker's number in ink). One panel at a time:
another source takes its place, and a press on the pressed tag closes it. In the wide
layout the panel is the page's third column, beside the chat: paper, the panel radius,
22.5rem wide, the full height, a labelled region ("Source 1: Mark's email", "Read:
trails.example.org"). Under the `wide` switch it is a sheet: a dialog at the bottom of the
window, 0.75rem from its edges, with a hairline edge, over a veil of `bone` at 72%; it
rises in on `motion-base`. Where motion is reduced neither moves. In it, in order: the
kind's icon (muted) and the source's name in `title` (display), with Close; its detail,
in strong ink (`message`, semibold) for an email (its subject and day) or a web page (its
title), in muted `meta` for any other; "What Splash read" (`label`, muted) and the passage
read in a hairline box (`row` radius) in `passage` size, as plain text: never HTML, no
address made a link, its line breaks kept; then Open for its kind on a soft `tint` pill: an
email "Open in Mail", a memory, a person or a file "Open in Knowledge" (an arrow after it;
it closes the panel and opens the item in the chat's island, the focus coming back to the
tag or marker when the island closes), a web page "Open page" (an arrow out; a new tab)
with its host beside it in muted `meta`; a source with neither (a past chat, an item gone)
has no Open. A turn recorded without its passages shows the name, the detail and Open, and
no "What Splash read". Opening the panel, or another source in it, puts the focus on its
Close; Close, Escape and (the sheet) a press on the veil close it and give the focus back
to the tag or marker that opened it. A press in the panel keeps the chat's island open.

### The first meeting

Two who have just met, once, on a personal Mac: a hello, a talk, a paper that shows what is
noted as it comes, and a goodbye. Nothing is locked while it is open: every address opens as
always. Its words are labels only: no sentence explains it.

- **The hello** (`Hello`) stands in place of Today while the meeting is `new`, over the whole
  window: no chats panel, no top bar, no island. Splash's face (7rem), "Hi, I'm Splash." in
  `display`, "What should I call you?", **Talk** (ink, with the microphone) and **Type** (tint),
  and "Look around on my own" at the foot of the window. Where Splash can not listen there is
  only Type, and it is ink. Decided, it fades out and draws in a little over the page under it.
- **Talk** asks for the microphone first; then the chat begins, hands-free. Its first line is
  drawn at once and read aloud. While voice still loads the face hops and says "Loading…".
  Refused, the chat goes on by typing. **Type** puts the cursor in the field.
- **The talk** is the ordinary chat screen. Splash's first line stands above the first message.
  No chats panel is docked beside it, so its way out is the round Today button, or the
  Chats sheet in a narrow window.
- **The paper, "About you"** (`AboutYou`) holds the notes about the person from this chat, saved
  as in any other. It takes the chats panel's place once it has a line, and slides in as that
  panel docks. The name leads, in `title`, without a heading; then "On your mind", "Your days",
  "How to talk to you", "Also", "Still open" (`label`, muted), each only once it has a line
  (`row`). A new or reworded line writes itself in from left to right; one no longer true fades
  out to the left. A screen reader is told a new line once, and the focus stays where it is.
- **Each line can be typed right**, the name above all, since a microphone gets names wrong:
  under the pointer the words stand on `tint`; pressed, they are a field in the same place, all
  of it selected. Enter or leaving it keeps what was typed, Escape or nothing typed what stood
  there. No button and no hint.
- **Each line has a ×**, the name too, that takes the note out of what Splash knows. The line
  goes at once. A change that could not be kept comes back, and the page says that Splash can't
  be reached; a line that changed meanwhile comes back as it is.
- **In a narrow window** the paper is a chip at the top right, "About you · 4", in place of
  Chat details and Today; it ticks as its number changes. Pressed, it opens the paper as the
  sheet a source has.
- **The paper's foot** holds one button over its whole width, **See your day**: it closes what
  opened by itself, silences Splash, turns the microphone off and shows Today. No question, no
  receipt. It is there as long as the paper is: the talk has no length of its own, and they
  leave when they like. While they talk it is quiet (`tint`).
- **The end** is their goodbye, once Splash has answered it: then the button is filled (`ink`).
  The talk may go on after it, and lines go on coming.
- In a hands-free talk the microphone goes off by itself once the goodbye has been spoken to its
  end, or, where answers are not spoken, once it is there. In a narrow window the paper comes up
  over the message box at that moment, spoken or typed: no veil, the focus where it is, **Close**
  at its top. Closed, or once a message is sent, it is the chip again and stays that. Neither
  happens when the person speaks over the goodbye or first: the microphone is theirs from then
  on. The paper does not come up over the open sheet. A goodbye taken back takes the end back.
- **The paper stands** while the talk is open, and after the goodbye until the chat is left. On a
  later visit the finished meeting is a chat like any other, with the chats panel and the rows
  of what was noted. A talk left halfway is in the list of chats; its paper is there again.
- Knowledge → About me has "Get to know me" for somebody who skipped it, with the same Talk and
  Type.

### The working line
The amber dot and one plain sentence in `status`, muted ink, where the answer will appear.

### The question card (asking before a change)
What Splash keeps on this Mac it changes as it is asked to, and says so in a receipt with
Undo (below). For anything else (an email in Gmail, a picture, a video), for every change in
a chat with someone else's text in view (an email, a web page), and in a private chat, the
turn ends with a question where the answer goes: what will change, in plain words, and two
buttons. The words come from the backend (web/API.md, "Changes: made at once, or asked about
first"); the screen never writes its own.

- **Surface:** `paper` with a hairline `rule`, `rounded.card` corners, padding 1.125rem
  1.25rem 1.25rem, at most 30rem wide (the full column below that), left-aligned where the
  answer goes. No shadow.
- **Head:** a 1.125rem line icon for its `kind` in `ink-muted` (a bell for a reminder, a
  calendar for an event, a person, an envelope for a draft, a page for a file, a dot in a
  circle for anything else), then the question in `title`.
- **Rows:** 1rem under the head, a grid of label and value: the label in `meta`,
  `ink-muted`, in a 5rem column; the value in `message`, `ink`, wrapping and keeping its
  line breaks, never cut (a value longer than eight lines scrolls inside its own box). A
  value that changed is at weight 600, with "Was …" under it in `meta`, `ink-muted`. The
  one exception is the prompt of a picture or a video card (`kind` `picture` or `video`,
  its first row): two lines with an ellipsis, and under them "Show full prompt" (underlined
  ink, `meta` at weight 600, a 2.75rem target) opens it whole, as any value is shown;
  "Show less" closes it. The button is there only while the prompt is longer than two
  lines, so the whole prompt is always one press away before the yes. A video card's icon
  is a film camera.
- **Note:** one `meta` line in `ink-muted`, 0.75rem under the rows.
- **Warning:** 1rem under the rows or note: a `tint` box (0.75rem corners, padding 0.75rem
  0.875rem) with a shield icon and the sentence in `chip` size, weight 400, `ink`.
- **Buttons:** 1.25rem under the rest, side by side, wrapping when they must: the action
  ("Add reminder") as the card's one filled button (`ink`, `paper` text) and **No**
  (quiet, `tint`). Pills, at least 2.75rem high (44px on touch), padding 0 1.25rem,
  `row` size at weight 600. "Delete" is drawn like any action: `danger` is for a delete
  done by hand.
- **After a yes:** the buttons go, and the working line takes their place ("Adding the
  reminder…", from the event) until the receipt comes. After a no, both buttons are off
  until the receipt comes.
- **It never takes the focus**, and no shortcut answers it. Its buttons are reached
  like any others (Tab, a click, a tap). A screen reader hears the question when it comes
  (a polite live region) and the card is a group named by its question.
- **It stays in full view.** An app open in the island ends above the card while it waits,
  its list scrolling inside, and takes its own height again after the answer.

**Answering it in words.** A plain yes or no does what its button does, said to a microphone
that is on or typed into the message field. Fixed rules decide (`core/cardAnswer.ts`), on all
of the words together:

| What was said | What happens |
|---|---|
| Only a yes: "yes", "sure", "go ahead", "add it", the button's own words | As its button. What follows is spoken when the yes was |
| Only a no: "no", "leave it", "never mind" | As **No** |
| "Um", "hold on", "let me think" | Nothing; the card waits on |
| Anything else: "yes, but make it ten" | A message, sent at once: a correction brings the card back changed |
| Not surely an answer: "mm-hmm", "right", "yes. No, wait.", or a "yeah" that may have been a cough | "Didn't catch that.", and the question aloud once more; a second time, nothing |

- **When it needs a press** (it deletes for good, sends, happens at an outside service or
  carries a warning), a yes in words changes nothing: "Press the button on the card for this one." A no
  in words is enough.
- Words begun before the card came, or in its first half second, were not said to it.
- A spoken answer ends after 1.25 seconds of quiet, longer than a message, so that "yes …
  but" is heard to its end. The microphone stays on.

**Correcting it is saying it.** While a card waits, the message field's placeholder is
"Or say what to change". A message sent then answers the card: it becomes "Not added: you
sent a message instead.", and when Splash asks again with the change, "Not added: you
changed it." The new card shows each changed value at weight 600 with "Was …" under it.

### A receipt
What stays of a change: at its place in the reply for one made at once, in the card's place
once a card is answered (the words are web/API.md's Outcome table):

| Outcome | Drawn as |
|---|---|
| done | A tick in `ink`, then the `done` words at weight 600 and " · " plus the values in `ink-muted`, in `status` size; **Undo** at its end |
| declined, left, replaced | One `meta` line in `ink-muted`, like an ending line |
| failed, uncertain | A circled "!" in `ink`, then the sentence in `status` size, `ink` |

- **Two lines at most**, then an ellipsis; they keep one beat to what stands above and
  under them. The tick and Undo are centred on the words, and Undo follows them directly:
  after a long text it stands at the right end.
- **Undo** is weight 500, `ink`, its own 2.75rem control as wide as "Undone", there while
  the change can be taken back. "Undo that", said or typed, does the same.
- **Undone**, the line stays where it is, as high as it was: all of it `ink-muted` at
  weight 400, an undo arrow in the tick's place, and "Undone" as words where Undo was. So
  it is drawn at the press, before the backend has answered, and in every earlier turn when
  it is asked for in words.
- **Not undone**, it is drawn back, with one `meta` line in `ink-muted` under it until the
  chat is left: why it stays as it is ("… was changed since, so I left it as it is."), with
  Undo gone; or "Splash is busy. Try again in a moment.", or "Couldn't undo that just now.",
  with Undo there again.
- The focus stays at its place, on "Undone". A screen reader is told the line of a change
  made at once when it comes, politely.

The text Splash writes after it follows as an answer does. A chat read back draws each
answered question as its receipt and a waiting one as its card. A picture or a video
started on a yes (`done`) has the job's line in its card's place, as its receipt. Its
other outcomes keep their lines.

### A picture or a video being made
The turn reads in the order things happened: what Splash wrote as it asked, then for each
job, at the place of its card, one compact line, what it made directly under that line,
and what Splash said once it ended under that. Each line is at most 24rem wide, in
`status`: what became of it at weight 600, then " · " and, in `ink-muted`, what its card
named besides the prompt ("Medium · Normal" for a picture, "15 seconds" for a video), or,
for a job cancelled or no longer known, why it was not made. A failed job's line says
only "Picture not drawn" or "Video not made": Splash's sentence under it says why.

| Kind | Waiting or being made | Done (after a tick) | Not made (after a circled "!") |
|---|---|---|---|
| Picture | Drawing a picture | Picture ready | Picture not drawn |
| Video | Making a video | Video ready | Video not made |

The line is a 2.75rem button with a chevron that opens the prompt (`meta`, `ink-muted`,
never cut, scrolling past eight lines); the prompt is never shown unasked. While the job
waits or is made, **Cancel** (underlined ink, weight 600) sits beside the line, and under
it, in `meta`, `ink-muted`, where it is ("Your picture is next" or how many are ahead,
"Step 5 of 9"; a video's stage, "Waiting", "Reading the prompt", "Drawing", "Sharpening",
"Adding sound", "Joining the pieces", and while it works "· piece 2 of 4 · step 3 of 11"),
then a 0.25rem `rule` line that fills in `ink-muted` by the steps finished, by its scale
alone. No time is foretold. Done, the picture is drawn under its line as the answer's
pictures are (a square thumbnail that opens larger), and the video plays under its line:
a player in a 16:10 frame at the line's width, on `tint` with a hairline and `bubble`
corners (its box is there before it loads). A picture arriving pushes down only what is
under it. Chats recorded while a turn ended on a holding sentence ("I'm on it.", "Your
picture is in line behind another one.") no longer draw it once the turn's jobs have
ended.

### The Clock
The time is the hero, centred under the island's title with 0.5rem of room above it: first one
`message` line in `ink-muted`, the weekday and the date, then the time in `clock`
(Bricolage Grotesque 700, following the island's width from 2.75rem to 4rem), figures of
one width, on one line at every width, its AM or PM at 0.4em in `ink-muted`; no seconds,
so nothing moves within a minute. Nothing else. The island is as high as this, with no floor (the Clock is no list), and it is not read out
as it turns.

### The app drawer
Splash and the sidebar Apps button open the same grid under an Apps title that shares the other apps’ header. Five small icons form one row when space permits, with three over two on narrow screens. All are launch actions, so the drawer has no selected item. Hover inverts just the icon tile. The Today heading and switch stay visible on either side of the drawer or move below it when space is tight. Arrows move between tiles, Enter opens an app, and Escape restores the previous view.

An open app’s title offers a compact menu directly beneath it. The current app has a checkmark here. Switching follows the same draft safeguards as opening another app from the sidebar. Dismissing the menu leaves the app in place.

### The island's state is the page's
Which app is open in a chat's island, its tab or search words, the email open, and each
chat's last look are the page's alone, kept in memory: leaving a chat keeps its look, and
coming back draws it as it was, with no motion. The first message on Today takes its open app into the conversation. A reload loses all of
it (every island is closed), as it loses messages waiting for a video. Opening an app
shows the rows the page kept at once, then reads them again in place.

### The turn's line (what Splash did)
One quiet `meta` line in `ink-muted` at the top of a reply, once its turn has ended: a
summary code writes from the steps, what was shown first ("Showed 6 emails", "Showed 2
events and 1 reminder", "Opened an email", "Opened Calendar"), else the line of the last
step done, then " · 3 steps" when there is more than one. With more than one step the summary is a button (2.75rem, a `tint`
pill on hover, a chevron) that opens the list of steps, each with a tick or a cross. When
the turn showed a list or an item, **Open** (weight 500, `ink`, its own 2.75rem control at
the row's end) opens the last one shown in the chat's island; a list drawn in the island
as it came has it all the same. While the turn runs, its steps are listed as they end,
and close into this line. Receipts of changes are not part of it. Never a card, never a
preview of the rows.

### The quiet line (a change made by hand)
A change made by hand in the island (a reminder ticked) writes one line into the chat on
the screen, as the last part of its latest turn: `meta`, `ink-muted`, no bubble, no icon
("You marked "Call the bank" done."). It comes at once. A tick refused says why in the
island's one failure line, in a plain sentence: "Splash is asking about this one. Answer
its question first.", "Splash is busy. Try again in a moment.", "Splash is away making a
video. Try again once it's done."

### A delete asked in place
A delete done by hand in the island asks once more, in the place of what was pressed, and
nothing else on the screen moves: no question is drawn, and the group is named by the whole
question ("Delete this reminder?") for a screen reader.

- **A row** (Reminders, Calendar): the bin swaps the row's two controls for the filled bin
  at every width (a `danger` 2rem circle holding the bin in `on-danger`, in a 2.75rem
  target, named "Delete") and, where the bin was, a quiet round cross on `tint` ("Keep
  it"). The controls' column keeps one width in every row and every state (5.5rem, the two
  icons' own), so no row, column or text moves.
- **A foot** (a draft's Delete, a row's form's Delete; Knowledge's pages ask in words, see
  "Knowledge's pages"): the button itself
  turns into the `danger` pill with the same word; its neighbour becomes a quiet **Cancel**
  in its own width (the two words share one cell); the foot's other buttons are off. A
  draft's Send still asks its question, naming the recipient.
- The focus goes to the Delete, so a second, separate press deletes; a double click's second
  press and a held key's repeat are not taken. Cancel, the cross, Escape or a press elsewhere
  keeps it, the focus back on what opened it. The swap is instant.

### A row a question waits on
Wherever an item a waiting question is about shows (in any app, in any chat's island),
its row is locked: the row on `tint`, its controls off (`aria-disabled`, still in the
focus order, no press motion), and a `meta` line in `ink-muted` under its text: "Splash is
asking about this one", then, when the question waits in another chat, **Go to the chat**
(underlined ink, weight 600, a 2.75rem target), which opens that chat. The other rows, the
tabs, the search and the app switcher stay as they are: only that row waits. No second
amber dot: the working dot stays the only amber.

### Knowledge's pages
Every Knowledge item opened (a space, a memory, a person, a file) is one page shape, in
four parts:

1. **Trail**: the way you came, `Knowledge › <the tab> › <each item come through> ›
   <here>`; each step goes back (Knowledge is the All tab; a search's step is its words).
   One line: when it does not fit, the middle folds into "…". Where the island is narrow
   it is "‹ <parent>" alone. A `nav` with an ordered list, `aria-current` on the last.
2. **Header**: the name, in the display font, and one quiet line only when no card says it.
3. **Cards**: the thing itself, then what it connects to, then its spaces. A card's
   heading may carry " · n" and holds its one action (a space's **Add**; a thing's
   Spaces: **Change**, or **Add** while it is in none; a file's **Read all**). Rows open
   what they name, with a chevron; past five, **Show all n**. A file opens with "In the
   file", its first lines.
4. **Foot**: actions on the whole item, Delete (or Erase) apart at the end. It asks
   before Delete or Erase in its own place: the question in words, **Cancel**, and the
   button filled in `danger`; a second, separate press removes. Narrow: icons alone, named.

Four rules:

- An action sits next to what it changes.
- Three text sizes: name, card heading, row.
- The bin is only for deleting.
- Choosing happens on its own screen (Add knowledge, Spaces, New space, Edit, Text): the
  screen takes the page's place, its name ends the trail, Escape or Cancel goes back one
  step, and nothing changes until its main button.

**About me** lists the notes about the person, the newest first: the kind (`meta`, semibold)
with the day it was told at its end, as a row of Knowledge writes a day ("Today",
"Yesterday", "Dec 9"), then the note and its actions. The kinds are the headings of the
first meeting's paper, in its order; the last is **Still open**, for what the person wants to
do, decide or talk about some other time.

In Knowledge the island may grow to 80% of the window (`min(80dvh, 100dvh - 9rem)`); the
trail and the foot stay, the rest scrolls.

A space is an area of the person's life ("Health", "Moving house"): a name, what it is
for, and what they filed into it by hand (memories, people, files). It holds links only:
what is filed stays where it is kept, and is drawn as Knowledge draws it everywhere else.

- **The Spaces tab** sits after All. Its rows are Knowledge's rows (a layers icon, the
  name on one line, one muted line, the day it last changed): the line says `Archived`
  first for an archived space, then how many things are filed, then what it is for, on
  one line. The active spaces come first, the archived ones after them. The search box
  reads "Search spaces" and searches them alone, the tab staying chosen. **New space**
  takes "Add a file"'s place on the row (its icon alone where the island is narrow).
- **Making a space** opens the New space screen in the list's place, under the trail
  `Knowledge › Spaces › New space`: Name, then What it's for, each labelled, then
  **Create** (ink) and **Cancel**. Enter creates; Escape, Cancel or the Spaces step goes
  back to the list, the island staying open, the focus back on New space. A refusal
  about a field is said under it, the field taking the focus ("There's already a space
  with that name.", "A space needs a name."); any other under the buttons. Made, the new
  space opens, and the chat gets its quiet line.
- **A space's page**: "What it's for", then "In this space · n", one list (people, then
  memories, then files), each row with **Remove** at its end ("Remove this memory from
  Health"); it leaves "Removed from Health" and **Undo** in its place. The foot: **Edit**,
  **Archive** (or **Bring back**), **Delete** ("Delete Health? Its 5 things stay in
  Knowledge."). **Add** opens Add knowledge: a search, the chips All, Memories, People,
  Files, rows with a round tick (what is in it already ticked, dimmed, "In this space"),
  **Add n**.
- **A thing's Spaces screen**: every active space as a tick row, then **New space…**,
  which opens New space over it; made, it is ticked there, nothing yet saved. **Save**
  is off until something differs.
- Every change writes its quiet line into the chat ("You added a memory to Health.",
  "You took Dr. Amara Okoye out of Health."); a memory is never named by its words.
- Where the island is narrowest (a 320px phone) the tabs sit closer (no gap, 0.625rem
  inside each), so the five fit on one line with no sideways scroll. That is measured at
  the desktop root size; with a touch screen's larger root the tabs may still scroll
  sideways, as any app's tabs may.

### Composer
A paper pill: the message field ("Message Splash") and **one** filled circle whose icon
changes with the moment: send (disabled on `tint` while empty), or stop while a turn runs.
The field grows from one line to six. A microphone joins it when voice is real. While a
question card waits in the chat, the placeholder is "Or say what to change".

**While a video is made** Splash takes no message. The placeholder is "Message Splash: it
waits for the video", and a message sent then waits in a stack above the message box: a
`paper` box with a `rule` hairline and `card` corners, a `meta` heading in `ink-muted`
("Sent when the video is done", or "3 messages, sent when the video is done"), and one row
per message, its text on one line with an ellipsis and an × (2.75rem, "Remove: …") that
takes it out. The stack scrolls independently just above the box. When the video is done, failed or is cancelled, the messages are sent in order,
each once the answer before it has ended. The page alone keeps them: a reload loses them.

### The moments of a turn (the words are part of the design)

| Moment | What is shown |
|---|---|
| Waking up | dot + "Waking up. The first message takes a few seconds." |
| Working | dot + "Checking your calendar…" (the sentence names the work) |
| Answering | the text so far, with a caret |
| Stopped by you | the text that arrived, then "You stopped this answer." and **Try again** |
| Cut short | the text that arrived, then "This answer was cut off before it finished." and **Try again** |
| No answer | "I couldn't answer just now. Your Mac may be busy." and **Try again** |
| Still working | "Still working on your last message. Stop it to send another." |
| A change made at once | the text that arrived, then its receipt with Undo (see A receipt), then the text that follows |
| Asking before a change | the text that arrived, then the question card (see above) |
| Making the change | dot + "Adding the reminder…" in the card, where its buttons were |
| After the answer | the receipt in the card's place, then the text that follows |
| The backend is not there | "Can't reach Splash on this Mac. Is it running?", at the top of the screen, until it answers again |
| A chat could not be saved before deleting | "Couldn't save that chat to memory, so it was kept.", at the top of the screen, for a few seconds |

An ending line is `meta`-sized muted text; **Try again** is underlined ink at weight 600.

## Do's and Don'ts

### Do:
- **Do** remove before you add. If two things say the same, one goes.
- **Do** keep amber for the working dot alone.
- **Do** separate with the bone-to-paper step, a hairline, or space.
- **Do** write the waiting sentence in plain words that name the work.
- **Do** keep every target at 2.75rem or more (44px wherever a finger is the pointer).
- **Do** size everything in `rem`; the only `px` are hairlines and the focus ring.
- **Do** check every screen at every width of the Responsive section before it is done.

### Don't:
- **Don't** put the assistant's answer in a bubble or give it an avatar.
- **Don't** add a shadow, a gradient, or a third surface tone.
- **Don't** introduce a second accent, or colour text with amber.
- **Don't** add a second filled button to the composer.
- **Don't** use uppercase, letter-spaced labels, or a third typeface.
- **Don't** show a screen for a capability that is not real yet.
- **Don't** write a size in `px`, or hide something behind a hover on a device that has
  none.
- **Don't** let anything answer a question card but its own buttons and a plain yes or no in
  words: no focus moved to it, no shortcut, no Enter from an empty message field.
