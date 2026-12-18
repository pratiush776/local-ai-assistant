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
  as a one-line receipt taken from the change itself. Each new draft or revision
  needs a yes before Splash saves it. Only the person can send it.
- **Three things the design cannot bend:** the speed above; a decision shows exactly what
  will happen; text from other people is shown inert (no raw HTML, no remote images, links
  show their real target).
- **Demo data is labelled as demo data.**
- **The page loads nothing from a third party.** Fonts are self-hosted in the build.
- Stack: React 19, TypeScript, Vite, Tailwind 4, shadcn/ui, TanStack Query, React Router,
  installable through `vite-plugin-pwa`; FastAPI serves the page and the calls.
- **Light and dark themes** from the first build, behind one switch, so a theme is never a
  later refactor. The dark theme is a soft, warm black with a warm white.

## First launch on Mac

On a new Mac profile the message field is ready as soon as Splash says
hello. Start with an idea, ask a question or choose **Explore on my own**.
Either choice opens the regular app without a recurring setup step. Use
**Back to Today** to leave the introduction. Return to it from your chats,
or choose **Knowledge → About me → Get to know me** for a fresh conversation.
You can also send “Get to know me” as its own message in a regular chat.

**Review notes** below a reply opens the Island. Edit the wording, save
what matters and dismiss the rest. If you ask Splash to remember something
directly, the receipt lets you undo it. Unsaved notes disappear when you
quit. The conversation itself stays in history under the usual controls.
Splash skips general memory extraction for these chats. Private chats have
no introductory notes.

Find saved notes under **Knowledge → About me**. Edit them, forget them or
link one to an existing Space. Change or clear the name Splash uses here
or in **Settings → General**. Both places change the same greeting.

A suggestion for tomorrow has its own **Tomorrow · Review** link. Check
the wording and date before saving. It appears in Today on the agreed day
without creating an event or reminder. Preparing a day from recent ordinary
chats, Knowledge access and public searches each have their own controls
under **Settings → Today** and start off.

## Today and private conversations

The Schedule date has a **Plan** action for today and tomorrow. Previewing a
block leaves Calendar alone. A changed schedule can make an accepted plan
stale. Today then explains why its blocks are hidden and offers a review.

### Prepare my day

1. Open **Settings → Today** and switch on **Prepare my day**. Splash checks
   up to 48 of your most recent messages across ordinary conversations for
   unfinished projects. Private chats are excluded. **Use Knowledge** lets
   Splash look for supporting details in saved memories and current document
   uploads. Both choices start off in your personal profile. The demo starts
   with both on and adds fictional material to the same process.
2. Set **Daily check** or choose **Run now** after a new conversation.
   The default is 3 AM on the Mac. Keep Splash running for overnight checks.
   If the Mac sleeps or Splash is closed, it can catch up when available
   later that day. The demo follows its sample clock.
3. Open a progress check or suggested activity in the Island to inspect
   its sources. **Update progress** saves a next step for later days.
   **Mark project done** stops suggestions for that project. **Undo**
   restores the previous step from the Island notice or Settings → Today.
   Finishing one session leaves the project open. Project updates leave
   your calendar, reminders and chats alone.

**Public web searches** start off in both profiles. Enter up to three
public phrases, one per line, then choose **Approve searches**. Splash
can send those exact phrases to a search provider during daily checks and
open matching pages. Providers and websites may retain records. Keep
private details out of the phrases. Open a finding for its sources and
limits. **Stop searches** removes the approved phrases. Turning off
**Prepare my day** clears prepared results, project updates and search
permissions. Your chats and Knowledge stay.

### Private conversations

On Today, choose **Private chat** above Apps in the sidebar before typing,
uploading or recording. On a phone, open **Chats** first. Sample profiles
hide this option. A private
conversation starts with Knowledge off. **Use my Knowledge** permits lookups
for this session. Turning it off stops future lookups. End the conversation to
discard previously retrieved context. Search and reminder shortcuts prepare
editable drafts. Review the actual request before it leaves Splash or makes
a lasting change.

**End private chat** returns to Today after cleanup. Leaving the page also
requests cleanup. A session expires after 30 minutes without sending an action.
An unsent draft does not extend that timer. A failed cleanup is reported
separately. External services, approved reminders and downloads can retain
records. Temporary local render and audio files may exist until cleanup.

## Storage and versions

Ordinary chats save as the conversation progresses. After 30 days without
a new message, Splash can remove a chat and its media once it has finished
processing the chat for memory. **Pin chat** in Chat options protects the
whole conversation from this cleanup. Unpinning an older chat can make it
eligible immediately. Manual deletion still works while pinned.

**Settings → Storage** shows the space used by this profile and the local
media and speech models, along with free space on the Mac. The bar compares
videos, edits, generated pictures and uploads. Expand **Storage on this Mac** to
see Knowledge files, the database and logs, temporary files, local media and
voice models, and any files retained outside chats. Chat models managed by
Ollama are excluded. Below 10 GB free, Today offers a shortcut to review
storage through a summary in Splash Island. Low space alone never authorizes deletion.

Open a conversation in Storage to see its expiry or pin status and review
its files. To continue creating, open a picture within the chat or choose
**Versions** under a clip. Select a thumbnail to see its source and size.
Open the picture again to inspect it at full resolution. **Compare** places another picture alongside the selected version. Choosing
**Edit** or **Animate** on an earlier picture starts from that picture and
leaves later results intact.

- **Save** downloads a copy to the device. Splash cannot remove that copy.
- **Keep** retains the file in **Settings → Storage → Kept files**, even when
  the original chat expires or is deleted. Shared media counts once. In a
  demo, the entire profile, including kept files, lasts for the session.
- **Remove from chat** affects the selected file everywhere it appears in
  that chat. Undo is available for eight seconds or until you leave the
  review. **Remove now** commits immediately. Other edits, completed clips
  and messages remain. A kept file
  still takes up space until removed from **Kept files** too.

Deleting a conversation leaves previously saved memories in Knowledge.
**Delete without saving** skips any messages still awaiting memory processing.
Use **Knowledge → Memories** to erase an individual memory.

**Settings → Pictures** shows the capabilities installed on this Mac.
Generation defaults to Normal. Quick is available for drafts. A quality
specified in the message overrides that preference. Editing uses its own
schedule. From a conversation, pictures and video versions open in the Island.

Private chats have no **Keep** action and never appear in Storage. A file
explicitly downloaded from a private chat remains on the device.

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
