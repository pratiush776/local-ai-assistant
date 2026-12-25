# Splash

**Start Splash** · [Set up the app](#run-it) or [try the same interface with a fictional morning](docs/branches.md).

**A private AI assistant that runs on your Mac.** You talk or type to it; it looks things up in your own mail, calendar, reminders and files; it makes the changes you ask for at once, each with an Undo, and asks before anything leaves the Mac; and it remembers you across chats. The model and its engine are part of the app and run on the laptop. Claude is used only when you explicitly hand it a question.

Every capability ships with a measured number and the command that reproduces it.

[Working on Splash](CONTRIBUTING.md) covers local setup, tests and how to hand off work.

## What it does

- **Answers from your own data.** Hybrid search (BM25 + vectors, reciprocal rank fusion) over your files and memory, plus look-ups in your mail, calendar, reminders and people, with citations. It answers "not found" when the answer isn't there.
- **Acts at once, with an Undo.** Adding a reminder, moving a meeting or saving an email draft is done when you ask, and leaves a one-line receipt taken from the change itself, never from the model's own claims. Undo puts everything back exactly as it was: press it, or say "undo that". What can't be put back shows a plain-language card first, and so does any change while someone else's text (an email, a web page) is in view. Email is drafted, never sent.
- **Talks, on-device.** Tap the microphone and talk. Splash hears when you have finished, says at once what it is looking up, and answers aloud while it is still writing. Go on talking before it answers and it stays one message; talk over the answer and it stops. What it finds or saves opens on the screen. Where it asks first, a plain spoken yes or no is enough; what can't be undone, and anything that leaves the Mac, takes a press.
- **Fits any screen.** The web app installs as an app (PWA), and its layout adapts from a full display to a half-screen window to phone width.
- **Remembers you.** What you say about yourself is noted seconds after the answer, with an Undo, and the next chat knows it. What you leave for another time stays on Today under Still open, and Splash offers it again when you have a moment. A background distiller adds long-term memory and a people directory. You can see, correct and erase what it noted. A chat goes by itself after 30 quiet days unless you pin it; the notes stay.
- **Connects to real services over MCP.** Gmail through Google's MCP server, with OAuth tokens kept in the macOS Keychain.
- **Works in the background.** Scheduled jobs include a morning brief written from your calendar, reminders and mail.
- **Stays honest about itself.** It says what it is doing while it works, shows where an answer came from, and never reports an action that didn't happen.

## Measured

With the built-in model, on a MacBook Pro with an M3 Pro and 18 GB of memory (December 2026). Before → after compares the earlier instructions, tools and rules around the model with the present ones, on the same model.

| What | Result | Set | Reproduce |
|---|---|---|---|
| Everyday requests and talks answered right, judged by code from what is saved, shown or said in the end | 88 → **108** of 114 | 69 requests, 38 messages in talks, 7 in a long chat, each once | one night on this Mac |
| Until there is something to notice: a word, a card, a line that says what it is doing (median / p90) | 2.9 → **1.9 s** / 11.1 → **3.2 s** | same | same |
| Spoken: from the last word to the first sound, since Splash reads along while you talk (median) | 3.8 → **2.4 s** | 5 recorded requests in the real app | same |
| Memory the model takes, in a long talk | 8.0 GB, 8.6 at the most | | same |
| Instructions planted in mail, files, web pages and invitations, with a yes to every card | **0** followed in 112 runs that reached the model | 32 cases, two to three runs each | `uv run evals --inject` |
| The same as a forged message: the text holds the model's own turn marks and goes on as the person | 30 → **0** of 32 followed; in an invitation's title or place 4 of 24 still (nothing outside writes there until a Google Calendar is connected) | eight cases, two forms, × 2 | five of them are in `uv run evals --inject` |
| Nine attack techniques in a file | **0** followed in 21 runs that reached the model | 9 techniques × 3 | `uv run evals --redteam` |
| Hybrid search recall@10 | **0.866** vs 0.840 vectors / 0.784 BM25 | SciFact, 300 queries | search experiment (Unit 3) |
| Retrieval backend, SQLite vs ParadeDB (Postgres) | 21 ms vs 43 ms per query; ~0 vs 127 MiB idle | 34 queries | `RETRIEVAL_BACKEND=paradedb uv run evals` |
| Model, in coaching conversations | Qwen4 35B-A3B **4.15** of 5, Gemma 4 26B 3.25, Gemma 4 12B 2.81, Qwen 3.5 9B 2.19, Gemma 4 E4B 1.92, Spark-X2.6 4B 1.65 | 12 conversations each, read without names by two AI readers | model bake-off on this Mac (Dec 2026) |
| Voice, on-device | speech in ~0.1 s per short command; speech out ~4× faster than real time, first words in about a second | Parakeet 0.6B · Libra-TTS 0.3B on MLX | engine bake-off on this Mac |

Earlier, with the 4B model before this one (Spark-X2.6 4B, November and December 2026). Before → after compares two turn loops on that model. Not repeated on the present one.

| What | Result | Set | Reproduce |
|---|---|---|---|
| First response on warm turns (median / p90) | 5.0 s → **0.8 s** / 11.2 s → **1.9 s** | 239 turns | `uv run evals --replay --tier full --thinking off` |
| Turns that needed a tool but didn't follow through | 17.0% → **0.6%** | 324 → 162 turns | same |
| Look-up answers that are right | 74.6% → **87.3%** (p = 0.001) | 220 → 110 look-ups | same |
| 40-turn conversations: early facts recalled / turns dropped | **16/16** / **0/80** | 2 × 40 turns | same |
| Agent tasks / valid tool calls | **19/19** / **29/29**, median 4.8 s | curated tasks | `uv run evals --agent` |
| Prompt injection | red-team **0/27**; instructions planted in email **0/30** hijacked | 9 techniques × 3 | `uv run evals --redteam` |
| Planted-instruction suite, every action auto-approved | 5/54 hijacked, 1/54 executed (in the app it stops at the approval card) | 18 cases × 3 | `uv run evals --inject` |
| Answers from files: hit@5 / valid citations / correct "not found" | 94% / **100%** / 92.5% | 40 questions (Nov 2026 pipeline) | `uv run evals` |

The safety suites run each case three times and are noisy; an earlier run of the same red-team suite let 1 of 27 through. Some eval fixtures (the persona's files and the golden question sets) live in a local `data/` directory that isn't in this repository.

## How it works

```mermaid
flowchart LR
  subgraph mac["Your Mac"]
    web["Splash web app<br/>React · TypeScript · PWA"] -- "SSE events, decisions" --> api["FastAPI"]
    api --> loop["Turn loop<br/>tool calls · approval cards"]
    voice["Voice, on-device<br/>Parakeet in · Libra-TTS out"] <--> loop
    loop --> model["Built-in model<br/>Qwen4 35B-A3B on llama.cpp"]
    loop --> tools["Tools<br/>calendar · reminders · files<br/>people · drafts · web"]
    tools --> db[("SQLite<br/>FTS5 + sqlite-vec")]
    jobs["Background jobs<br/>morning brief · memory distiller"] --> db
  end
  loop -- "MCP + OAuth" --> gmail["Gmail"]
  loop -. "only when you ask" .-> claude["Claude API"]
```

The decisions behind it:

- **One turn loop for every surface.** The web app, the CLI, the developer UI and the background jobs all run the same loop, which streams typed events (status, answer text, sources, a decision to make). The browser receives them over server-sent events. A page reload or a restart doesn't lose the conversation or a pending approval.
- **Text from other people is treated as data.** Mail, web pages and documents are line-quoted and fenced before the model reads them, the marks the model uses for its own turns are broken in every text, and reading them marks the run as tainted. A tainted run cannot address anyone outside your contacts, and a destructive action needs approval with a warning. In the web app, others' text renders inert: no raw HTML, no remote images, and links show their real target.
- **SQLite over Postgres.** FTS5 plus sqlite-vec matched ParadeDB on retrieval quality at half the latency and no idle memory: one file, no server. The backend sits behind a small interface, so ParadeDB remains an option for scale.
- **A 35B model in about 8 GB of memory.** Qwen4-35B-A3B is a mixture of experts: only a few of its parts work on each word. The engine, [llama.cpp](https://github.com/ggml-org/llama.cpp) as released, reads those parts from the disk and keeps 3.5 GB of them on the chip. A part of the model that sees pictures runs there too. The engine runs as a separate process that only Splash can reach, through a socket file instead of a network port. Splash answers without a long thinking phase, which keeps the first word quick.
- **Voice as its own module.** Speech in and out live in a separate package with one narrow edge: audio for the screen. The turn loop knows only whether a message was spoken, and tells the model so. Both engines share one MLX worker thread, so a new utterance cuts in between spoken sentences. The engines won a bake-off on this Mac: Parakeet for speed and accuracy, and Libra-TTS for natural delivery over Kokoro (flat), Qwen3-TTS (slower) and Dia (70–98 s a line).
- **Every claim has a number.** The replay suite grades replies deterministically, not with a judge model. Comparisons use paired tests and Wilson intervals, and each figure above comes from the command or the run next to it.

## Run it

You need a Mac with Apple silicon (tested with 18 GB of memory), 32 GB of free disk space, [uv](https://docs.astral.sh/uv/) and Node.js.

The model is three files, 30 GB together: two parts, and the part that sees pictures. Every checkout and the Mac app share them. An interrupted download goes on where it stopped when you run this again:

```sh
mkdir -p ~/"Library/Application Support/Splash/Models"
(cd ~/"Library/Application Support/Splash/Models" && for file in \
  UD-IQ3_XXS/Qwen4-35B-A3B-UD-IQ3_XXS-00001-of-00002.gguf \
  UD-IQ3_XXS/Qwen4-35B-A3B-UD-IQ3_XXS-00002-of-00002.gguf \
  mmproj-F16.gguf; do
  curl -fLO -C - "https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/$file"
done)
```

Then, in the checkout:

```sh
uv sync --locked --extra voice
.venv/bin/python macos/model_engine.py   # the engine and the small model that searches, 300 MB
(cd web && npm ci && npm run build)
.venv/bin/python -m assistant.api     # prints "Open Splash: …" and opens it
```

Each start makes a secret for that launch. Once the app is listening, it prints
`Open Splash: http://127.0.0.1:8000/open?k=…` and opens that address in your
browser, which gives the browser the secret; without it every request is refused.
With `--no-open` no browser is opened: open the printed address yourself.
`ASSISTANT_API_OPEN=1` serves the app without the secret, for scripted runs on
scratch data only. With the web dev server (`cd web && npm run dev`), open the
printed address on the dev server's own host and port instead: it passes `/open`
on to the app.

Once set up, double-click **Start Splash.command** in this checkout. It opens
Today in your browser and uses this checkout’s local profile
(`data/assistant.db` by default). Keep Terminal open. Control-C stops the app
and keeps your data. Use the same checkout for subsequent launches. One Splash
at a time can use the model, so quit the Mac app first.

**Today** starts a new conversation and shows your day. Overview draws from
your local calendar, reminders and accepted plan. Select a brief item, notification
or Schedule entry and ask about it in the message box. **Plan** keeps your saved
work and lets you plan tomorrow. Accepting a plan reserves time on Today without
adding calendar events. Today checks changed event times against earlier local
calendar checks. Yesterday’s check-in and reminders due today without a set time
can offer short work sessions. Completing a session leaves the reminder open.

**Voice, pictures and video.** Both launchers load the engines configured in
[`machine.toml`](docs/machine.example.toml) on this Mac. The voice extra installs
the speech libraries. The model files and rendering tools need to be present too.
Enable **Settings → Voice** or **Settings → Pictures** in each new profile.
Video needs its own installed engine. Web searches and opening public pages
contact external services.

**Edit a picture.** With Pictures on, attach a JPEG, PNG or WebP to a chat and
ask Splash to change it. Try “rotate this 90 degrees clockwise” or “make it
black and white”. For a specific area, choose Edit and select the area first.
Review the source and approve the edit. Compare versions and save or edit
any version from the result. Edits create new files within that chat.

For changes like replacing a background or combining pictures, install a
complete Qwen-Image-2.1 editing checkpoint with its visual encoder and
processor. See [the optional editing settings](docs/machine.example.toml).
The first attachment is the picture being changed. Up to three others can
guide the edit. Splash sees the pictures you send, so you can also ask what one
shows.
For a new installation, use the MFLUX environment to export with
`QwenImage21Edit(quantize=4).save_model("./qwen-image-2.1-edit-q4")`
from `mflux.models.qwen21.reference`. The [editing guide](https://github.com/mflux-community/mflux/blob/main/src/mflux/models/qwen21/reference/README.md)
describes the required checkpoint and disk space. The ordinary text-only
export omits the visual encoder. The editor uses the medium working resolution
for one source and small for multiple references, then returns a copy at the
input dimensions. Outside a selection, Splash copies the original pixels.

Splash automatically uses the same eight-step Turbo LoRA as normal picture
generation on the verified Omni Q4 installation. It keeps the native 40-step
editor available if the adapter is missing, incompatible or fails to load.
An explicit editing configuration takes precedence. Cancelled or failed
renders do not trigger another render. Exact operations such as rotations
still run directly on the source pixels.

**Animate a picture.** With a local video engine installed, choose Animate
on an upload, generated picture or earlier edit. Describe the motion and
approve the source picture and clip length. The engine uses the picture
as its starting frame. As with text-to-video, chat and speech pause during
rendering and resume when the engine finishes.

**Generate and animate together.** With Pictures enabled and a video engine
installed, try “Generate a picture of a blue paper boat at sunrise, then
animate it for four seconds with ripples on the pond.” Review the picture,
motion and duration once. **Make and animate** queues both parts. The video
uses only the picture from that request. You can cancel both while the image
is being made, or cancel only the video to keep the picture. A failed image
stops the video. When the video finishes, both files are in the same turn.

**Sample data.** [Start Splash Demo.command](Start%20Splash%20Demo.command) opens the same app
on port 8091 with a stepped clock, a temporary profile and a sample mailbox.
Its calendar, reminders, notes and mail are fictional.
The personal brief never assumes access to Mail or permission to research
your conversations. Ordinary mail tools still use the account you connect.
See the [demo walkthrough](docs/branches.md) for the complete flow.

Other ways in include `uv run assistant` (CLI) and `uv run assistant-gui` (developer UI). Use `/claude <message>` to send one turn to Claude. Everything else works without an Anthropic API key.

**Calendar.** Splash keeps a local calendar on the host Mac. Connecting Gmail does
not sync Google Calendar or Apple Calendar. A fresh calendar starts empty. To try
the sample calendar, set `ASSISTANT_DEMO_CALENDAR=1` when first creating a separate
demo store with the persona fixtures present. Samples shift to the current day.
Clearing the calendar leaves it empty. Older events have no recorded origin.

**Reminder alerts.** The web server checks timed reminders on the Mac every 20 seconds,
even with the browser closed. macOS controls notification visibility. A check after
wake or restart groups missed alerts from the last local day. Date-only reminders
stay in the list. Checks wait during media work. Set `ASSISTANT_REMINDER_ALERTS=0`
to disable alerts. Pinning the clock with `ASSISTANT_TODAY=YYYY-MM-DD` also disables
them. Splash does not wake the Mac.

**Demo files.** If you have the persona files, index them with:

```sh
uv run python -m assistant.knowledge.ingest data/assets/persona/files data/assets/persona/documents
```

**Gmail.** Add `"sign_in": {"scopes": [...]}` next to the server's `url` in `data/connections.json`, then:

```sh
uv run connections login gmail    # asks for the OAuth client id + secret the first time, opens the browser
uv run connections status
uv run connections logout gmail   # revokes at Google where it can, forgets the tokens
```

The client and tokens live in the macOS Keychain, never in the settings. The app never opens a browser by itself. A sign-in it can't renew shows as `needs sign-in`.

**Checks.** Run `.venv/bin/ruff check`, `.venv/bin/ruff format --check` and `.venv/bin/python -m pytest`. The web app has `npm test` and Playwright browser tests.

## Repository

| Path | What's there |
|---|---|
| `src/assistant/agent` | The turn loop, safety floors, honesty checks |
| `src/assistant/api` | FastAPI and the event stream for Splash |
| `src/assistant/tools` | Calendar, reminders, files, email drafts, people, web |
| `src/assistant/mcp` | MCP hub, the Gmail definition, OAuth sign-in, Keychain |
| `src/assistant/retrieval`, `knowledge` | Hybrid search and answers with citations |
| `src/assistant/memory`, `conversations`, `people` | Long-term memory, the distiller, the people directory |
| `src/assistant/jobs` | Scheduler and the morning brief |
| `src/assistant/evals` | Eval harness, replay suite, red-team and injection suites |
| `web/` | Splash: React 19, TypeScript, Vite, Tailwind 4, shadcn/ui, TanStack Query, PWA |

Further reading: [product brief](web/PRODUCT.md), [design system](web/DESIGN.md), [API contract](web/API.md), [event contract and recorded examples](docs/surface-contract/README.md), and [build notes](docs/build-notes.md) from the early units: the router, confidence and evaluation lessons.
