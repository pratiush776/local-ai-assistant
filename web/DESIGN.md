---
name: Splash — the simple chat
description: Companion direction, Bone scheme. Soft shapes, two inks on warm paper, one amber dot. Organized and clean. A light and a dark theme share one set of token names.
status: Step 1 (talk) only. The decision card, sources view, files and the rest get their sections when each is designed.
colors:
  bone: "#F0EEEA"
  paper: "#FBFAF8"
  tint: "#EFECE6"
  rule: "#DFDCD6"
  ink: "#1A1A1A"
  ink-muted: "#5F5C57"
  amber: "#D4861A"
colors-dark:
  bone: "#1C1B19"
  paper: "#262522"
  tint: "#302E2B"
  rule: "#3B3936"
  ink: "#EDE8DF"
  ink-muted: "#A9A49B"
  amber: "#E3A24C"
typography:
  display:
    fontFamily: "'Bricolage Grotesque', system-ui, sans-serif"
    fontSize: "44px"
    fontWeight: 700
    lineHeight: 1.05
    letterSpacing: "-0.03em"
  title:
    fontFamily: "'Bricolage Grotesque', system-ui, sans-serif"
    fontSize: "24px"
    fontWeight: 700
    letterSpacing: "-0.02em"
  panel-title:
    fontFamily: "'Bricolage Grotesque', system-ui, sans-serif"
    fontSize: "20px"
    fontWeight: 700
    letterSpacing: "-0.01em"
  body:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "16.5px"
    fontWeight: 400
    lineHeight: 1.6
  message:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 400
    lineHeight: 1.45
  status:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "15.5px"
    fontWeight: 500
  row:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 500
  chip:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "13.5px"
    fontWeight: 600
  label:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "12.5px"
    fontWeight: 600
  meta:
    fontFamily: "'Figtree', system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 400
rounded:
  panel: "24px"
  bubble: "20px"
  bubble-tail: "6px"
  row: "12px"
  pill: "999px"
spacing:
  gutter: "12px"
  panel-padding: "16px"
  turn-gap: "22px"
  column: "720px"
  measure: "640px"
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
    backgroundColor: "{colors.ink}"
    textColor: "{colors.paper}"
    rounded: "{rounded.bubble}"
  source-chip:
    backgroundColor: "{colors.paper}"
    borderColor: "{colors.rule}"
    rounded: "{rounded.pill}"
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
- One motion: the dot breathes.

## Colors

| Token | Hex | Role |
|---|---|---|
| `bone` | `#F0EEEA` | The page. |
| `paper` | `#FBFAF8` | Raised surfaces: the chats panel, the composer, a source chip. |
| `tint` | `#EFECE6` | On paper only: the selected chat, a quiet button, a disabled send. |
| `rule` | `#DFDCD6` | Hairlines: the composer's edge, a chip's edge, dividers. |
| `ink` | `#1A1A1A` | Text, your bubble, the one filled button. |
| `ink-muted` | `#5F5C57` | Secondary text. 5.7:1 on bone, 6.4:1 on paper. |
| `amber` | `#D4861A` | The working dot. Nothing else. |

### The dark theme

The same seven names, re-valued: a soft, warm black and a warm white, never pure black or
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

**The Token Rule.** A component names a token and never a hex value. Your bubble and the
one filled button are "`ink` with `bone` text", so in the dark theme they turn light by
themselves. This is what makes the theme a switch and not a second design.

**The theme switch.** The app follows the system's setting until the switch is used; the
choice is then remembered on that device. The page's own colour (the browser's theme
colour and the installed app's frame) follows the theme.

**The One Dot Rule.** Amber appears once per screen at most, as the 10px dot that says the
assistant is working. It never colours text, a button, a link or a border.

**The Two Surfaces Rule.** There are two tones of surface and no third. Separation comes
from the step between bone and paper, a hairline, or space.

## Typography

Two families, one role each. **Bricolage Grotesque** names things (the greeting, a chat's
title, "Chats"). **Figtree** says everything else. Hierarchy comes from size and weight;
there is no uppercase and no letter-spaced label.

- Answers are `body` (16.5px / 1.6) at a measure of at most 640px.
- Your message is `message` (16px / 1.45) in the bubble.
- Emphasis inside an answer is weight 600, never colour.
- Weights in use: 400, 500, 600 for Figtree; 700 for Bricolage Grotesque.

## Layout

- **Page:** a 12px gutter all round, on bone.
- **Chats panel:** a paper panel at the left, about 280px, the full height. On a phone it
  becomes a full-screen sheet opened from the top-left button.
- **Conversation:** one centred column, 720px at most. Your bubbles align right and take
  at most 78% of it (84% on a phone); answers align left at a 640px measure.
- **Rhythm:** 22px between turns; 12px between an answer and its source chip.
- **Composer:** the same 720px column, pinned to the bottom.
- **New chat:** the greeting, the composer and three suggestions sit together, centred
  vertically, so the first thing on the screen is where to type.
- **Density:** low in the conversation, compact in the list (44px rows, 48px on a phone:
  every target is at least 44px).

## Elevation & Depth

**Flat.** No shadows anywhere. Depth is the tone step from bone to paper, and nothing
else. The composer is separated by a hairline, which turns to ink while it holds focus.

## Shapes

Soft and consistent: panels 24px, bubbles 20px with one 6px corner pointing at the
speaker's side, list rows 12px, chips and the composer full pills, buttons full circles
(44 to 46px).

**The One Tail Rule.** The only asymmetric corner in the system is the bubble's 6px tail.

## Motion

One motion: the amber dot breathes (scale 1 to 1.5, 1.6s, ease-in-out, endless) while the
assistant works. Text arrives as it is written, with a thin ink caret that blinks (1.1s)
and no fade or slide. Under `prefers-reduced-motion` the dot and the caret are still.

## Components

### Wordmark
"Splash" in Bricolage Grotesque 700, 22px, `ink`. It sits at the top of the chats panel and
nowhere else. No logo, no colour.

### Chats panel
The wordmark and a quiet circular new-chat button. Chats grouped by time ("Today", "This
week") under `label` headings. A row is a title only; the selected row sits on `tint` at
weight 600. At the foot: a lock and "Private, on this Mac" on the left, the theme switch
on the right.

### Theme switch
A 44px ghost circle at the foot of the chats panel: a moon in the light theme ("Switch to
dark theme"), a sun in the dark theme ("Switch to light theme").

### Your message
An ink bubble with paper text, right-aligned.

### The answer
Plain `body` text on the page: paragraphs, lists and bold. No bubble, no avatar, no name.
A table sits in a hairline box that scrolls sideways. Code (a word or a block) sits on
`paper` inside a hairline: on the bone page `tint` can not be told apart in the light
theme. A link is underlined ink; an email address stays plain text.

### Source chip
A paper pill with a hairline edge, a small line icon and the source's name ("Mark's
email"). It follows the answer it supports.

### The working line
The amber dot and one plain sentence in `status`, muted ink, where the answer will appear.

### Composer
A paper pill: the message field ("Message Splash") and **one** filled circle whose icon
changes with the moment: send (disabled on `tint` while empty), or stop while a turn runs.
The field grows from one line to six. A microphone joins it when voice is real.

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
| Asked to change something | the text that arrived, then "I can't change things yet, only look them up." |
| The backend is not there | "Can't reach Splash on this Mac. Is it running?", at the top of the screen, until it answers again |

An ending line is `meta`-sized muted text; **Try again** is underlined ink at weight 600.

## Do's and Don'ts

### Do:
- **Do** remove before you add. If two things say the same, one goes.
- **Do** keep amber for the working dot alone.
- **Do** separate with the bone-to-paper step, a hairline, or space.
- **Do** write the waiting sentence in plain words that name the work.
- **Do** keep every target at 44px or more.

### Don't:
- **Don't** put the assistant's answer in a bubble or give it an avatar.
- **Don't** add a shadow, a gradient, or a third surface tone.
- **Don't** introduce a second accent, or colour text with amber.
- **Don't** add a second filled button to the composer.
- **Don't** use uppercase, letter-spaced labels, or a third typeface.
- **Don't** show a screen for a capability that is not real yet.
