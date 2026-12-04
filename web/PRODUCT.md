# Product

## Platform

web: an installable single-page app, served by the assistant's own backend on the Mac it
runs on. One person, one machine. Phone and voice come later and use the same screens.

## Users

- **The owner of the Mac** (the only user). They reach for it through the day for small
  things about their own life: what an email said, what is on the calendar, what is due,
  what a file says. Later: asking it to add, move or draft something.
- **A reviewer** (second audience). A hiring engineer who gives the project a few minutes.
  They must see at once that it is real, local and careful.

## Product Purpose

**Splash** is a private assistant that lives on your Mac. You talk to it, it looks things up in your own
mail, calendar, reminders and files, it acts only after you say yes, and it remembers you.

Success for the owner: they ask it instead of opening the mail client or the calendar.
Success for the reviewer: three minutes are enough to believe it.

## Positioning

**Local, and honest about itself.** Everything runs on the Mac. It says what it is doing
while it works, shows where an answer came from, and never claims an action that did not
happen. Nothing changes without a yes.

## Operating Context

- Open in a browser tab or as an installed app, for short exchanges through the day.
- The model is small and local. The first sign of a reply usually comes in under a second;
  the first message after start takes several seconds; the slowest turns take a minute or
  more. Waiting is therefore a designed state, never a spinner bolted on.
- Text written by other people (emails, web pages, documents) reaches the screen.

## Capabilities and Constraints

- **Built in steps, each one designed first:** talk, let it act, show its work, your day,
  files, memory and people, while you were away, voice. A screen exists only when the
  capability behind it is real.
- **It fits its window.** Full screen, half of a split screen, a small window, a phone:
  type and layout follow the room they have, with floors for reading. This holds for
  every screen of every step ([DESIGN.md](DESIGN.md), Responsive).
- **A chat is yours to delete.** Each chat shows whether what was said in it has been
  saved to memory. Deleting one that has not been saved warns first, and offers to save
  it to memory and then delete it.
- **A chat shows how full it is.** Its context size is one glance away.
- **It acts after a yes (step 2).** When the assistant wants to change something (a
  reminder, an event, a person, a draft, a file) it asks in the conversation: what will
  change, in plain words, with the action and No. Anything typed instead answers it, and
  a correction comes back as a new question that shows what changed. What happened stays
  as a one-line receipt, taken from the change itself, not from the model's words. The
  one thing it writes without asking is an email draft, which is never sent.
- **Three things the design cannot bend:** the speed above; a decision shows exactly what
  will happen; text from other people is shown inert (no raw HTML, no remote images, links
  show their real target).
- **Demo data is labelled as demo data.**
- **The page loads nothing from a third party.** Fonts are self-hosted in the build.
- Stack: React 19, TypeScript, Vite, Tailwind 4, shadcn/ui, TanStack Query, React Router,
  installable through `vite-plugin-pwa`; FastAPI serves the page and the calls.
- **Light and dark themes** from the first build, behind one switch, so a theme is never a
  later refactor. The dark theme is a soft, warm black with a warm white.

## Brand Commitments

- **Name:** **Splash.** It appears once, as the wordmark at the top of the chats panel, and
  in the message field ("Message Splash").
- **Voice:** first person, plain, short. It says what it did and what it could not do.
  "Draft saved", never "Sent". "Checking your calendar…", never "Processing".
- **Visual:** the Bone scheme of the Companion direction. Its home is
  [DESIGN.md](DESIGN.md).

## Product Principles

1. **The conversation is the product.** Everything around it recedes.
2. **Organized and clean.** One thing has one place. If it can be removed, it is removed.
3. **Honest about itself.** What it is doing, what it could not do, where the answer came
   from.
4. **Nothing changes without a yes.**
5. **Private, said once.** A quiet line, not a banner.
6. **Calm.** One accent, one motion.
7. **Start small, then expand.** The product leads; the backend reaches up to the screen.

## Accessibility & Inclusion

- **WCAG AA contrast** is the bar. Ink on bone is 15:1; muted ink is 5.7:1 on bone and
  6.4:1 on paper. Nothing lighter than muted ink carries text.
- **Targets are at least 2.75rem**, and at least 44px wherever a finger is the pointer,
  since the same screens run on a phone.
- **Sizes follow the reader.** Everything is in `rem`, so the browser's text size and
  zoom are respected.
- **Reduced motion is respected:** the working dot stops breathing; nothing else moves.
- **Real elements:** buttons are buttons, links are links, the message field has a label;
  focus is always visible.
