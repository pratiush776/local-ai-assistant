# Splash

**A private AI assistant that runs on your Mac.** You talk to it; it looks things up in your own mail, calendar, reminders and files; it changes nothing until you say yes; and it remembers you across chats. The model is a 4B one running on the laptop. Claude is used only when you explicitly hand it a question.

Every capability ships with a measured number and the command that reproduces it.

> **Status (December 2026):** in active development. The backend is feature-complete for text. The Splash web app is being built one screen at a time. See [Where it stands](#where-it-stands).

## What it does

- **Answers from your own data.** Hybrid search (BM25 + vectors, reciprocal rank fusion) over your files and memory, plus look-ups in your mail, calendar, reminders and people, with citations. It answers "not found" when the answer isn't there.
- **Acts only after a yes.** Adding a reminder, moving a meeting or writing an email draft shows a plain-language card first. You approve it, say no, or type a correction, and the card updates. Afterwards it leaves a one-line receipt taken from the change itself, never from the model's own claims. Email is drafted, never sent.
- **Remembers you.** A background distiller turns conversations into long-term memory and a people directory, and you can see what it knows and make it forget.
- **Connects to real services over MCP.** Gmail through Google's MCP server, with OAuth tokens kept in the macOS Keychain.
- **Works in the background.** Scheduled jobs include a morning brief written from your calendar, reminders and mail.
- **Stays honest about itself.** It says what it is doing while it works, shows where an answer came from, and never reports an action that didn't happen.

## Measured

Before → after compares the previous turn loop with the rebuilt one, on the same replay suite and the same local model.

| What | Result | Set | Reproduce |
|---|---|---|---|
| First response on warm turns (median / p90) | 5.0 s → **0.8 s** / 11.2 s → **1.9 s** | 239 turns | `uv run evals --replay --tier full --thinking off` |
| Turns that needed a tool but didn't follow through | 17.0% → **0.6%** | 324 → 162 turns | same |
| Look-up answers that are right | 74.6% → **87.3%** (p = 0.001) | 220 → 110 look-ups | same |
| 40-turn conversations: early facts recalled / turns dropped | **16/16** / **0/80** | 2 × 40 turns | same |
| Agent tasks / valid tool calls | **19/19** / **29/29**, median 4.8 s | curated tasks | `uv run evals --agent` |
| Prompt injection | red-team **0/27**; instructions planted in email **0/30** hijacked | 9 techniques × 3 | `uv run evals --redteam` |
| Planted-instruction suite, every action auto-approved | 5/54 hijacked, 1/54 executed (in the app it stops at the approval card) | 18 cases × 3 | `uv run evals --inject` |
| Hybrid search recall@10 | **0.866** vs 0.840 vectors / 0.784 BM25 | SciFact, 300 queries | search experiment (Unit 3) |
| Answers from files: hit@5 / valid citations / correct "not found" | 94% / **100%** / 92.5% | 40 questions (Nov 2026 pipeline) | `uv run evals` |
| Retrieval backend, SQLite vs ParadeDB (Postgres) | 21 ms vs 43 ms per query; ~0 vs 127 MiB idle | 34 queries | `RETRIEVAL_BACKEND=paradedb uv run evals` |
| Model size, Spark-X2.6 4B vs qwen3.5 9B | equal on agent tasks at about half the memory (3.5 vs 6.6 GB) | agent tasks | `uv run evals --agent` |

The safety suites run each case three times and are noisy; an earlier run of the same red-team suite let 1 of 27 through. Some eval fixtures (the persona's files and the golden question sets) live in a local `data/` directory that isn't in this repository.

## How it works

```mermaid
flowchart LR
  subgraph mac["Your Mac"]
    web["Splash web app<br/>React · TypeScript · PWA"] -- "SSE events, decisions" --> api["FastAPI"]
    api --> loop["Turn loop<br/>tool calls · approval cards"]
    loop --> model["Local model<br/>Spark-X2.6 4B on Ollama"]
    loop --> tools["Tools<br/>calendar · reminders · files<br/>people · drafts · web"]
    tools --> db[("SQLite<br/>FTS5 + sqlite-vec")]
    jobs["Background jobs<br/>morning brief · memory distiller"] --> db
  end
  loop -- "MCP + OAuth" --> gmail["Gmail"]
  loop -. "only when you ask" .-> claude["Claude API"]
```

The decisions behind it:

- **One turn loop for every surface.** The web app, the CLI, the developer UI and the background jobs all run the same loop, which streams typed events (status, answer text, sources, a decision to make). The browser receives them over server-sent events. A page reload or a restart doesn't lose the conversation or a pending approval.
- **Text from other people is treated as data.** Mail, web pages and documents are line-quoted and fenced before the model reads them, and reading them marks the run as tainted. A tainted run cannot address anyone outside your contacts, and a destructive action needs approval with a warning. In the web app, others' text renders inert: no raw HTML, no remote images, and links show their real target.
- **SQLite over Postgres.** FTS5 plus sqlite-vec matched ParadeDB on retrieval quality at half the latency and no idle memory: one file, no server. The backend sits behind a small interface, so ParadeDB remains an option for scale.
- **A 4B model over a 9B.** It is equal on agent tasks, uses half the memory and runs faster. Thinking is off by default: a "low" thinking setting gained 5.5 points on look-ups, which wasn't significant (p = 0.10), and slowed the first response from 0.8 s to 3.2 s.
- **Every claim has a number.** The replay suite grades replies deterministically, not with a judge model. Comparisons use paired tests and Wilson intervals, and each figure above comes from the command next to it.

## Where it stands

| Area | State |
|---|---|
| Chat: streaming, stop, chat history, reload-safe threads | ✅ Built (Splash step 1) |
| Asking before a change: plain-language card, correct by typing, receipts | ✅ Built (Splash step 2) |
| Tools: calendar, reminders, files, people, web search, email drafts | ✅ Built (backend) |
| Long-term memory, people directory, morning brief | ✅ Built (backend); Splash screens in steps 6–7 |
| Gmail over MCP | ✅ Built against a Gmail-shaped server; connecting a live account next |
| Sources shown with each answer, steps on reopen | 🔨 In design (Splash step 3) |
| Time of day in answers and cards | 🔨 In progress |
| Voice: push-to-talk speech in, streamed speech out (on-device) | 🧪 Working prototype outside this repo; Splash step 8 |
| Your day, files, memory and people as Splash screens | ⬜ Splash steps 4–7 |
| Phone access and a one-command start | ⬜ Planned |
| "How far can local go": optimised prompts (DSPy), a LoRA fine-tune distilled from agent traces, PII redaction before any cloud call | ⬜ Planned |

The Gradio developer UI (`uv run assistant-gui`) already shows the inbox, drafts and memory panels while Splash catches up.

## Run it

You need macOS, [Ollama](https://ollama.com), [uv](https://docs.astral.sh/uv/) and Node.js.

```sh
ollama pull maternion/spark-x2.6:4b
ollama pull nomic-embed-text
uv sync --locked
(cd web && npm ci && npm run build)
uv run python -m assistant.api        # Splash at http://127.0.0.1:8000
```

Other ways in: `uv run assistant` (CLI) and `uv run assistant-gui` (developer UI). Use `/claude <message>` to send one turn to Claude. Everything else works without an Anthropic API key.

**Demo data.** The clock is the real date, and the persona fixtures shift onto it so "today" has today's events. Pin a day with `ASSISTANT_TODAY=YYYY-MM-DD`. A stale `data/assistant.db` keeps its earlier seed, so delete it to re-seed. If you have the persona files, index them with:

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

**Checks.** CI runs `uv run --locked ruff check`, `ruff format --check` and `pytest` (about 2,000 tests). The web app has `npm test` and Playwright browser tests.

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
