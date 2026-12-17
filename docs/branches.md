# Splash branches and demo

| Local branch | Purpose | How it changes |
| --- | --- | --- |
| `main` | Published baseline | An accepted release can advance it. Preparing a demo leaves it alone. |
| `development` | Working product | Make changes and commits here. Review pending files before staging. |
| `demo` | Last rehearsed version | Advance to an exact, tested development commit by fast-forward. Make fixes on development. |

These are local conventions. No server rule enforces them. Keep development and demo local until the owner authorizes publication. Leave the older worktrees in place. Use `git worktree list` to locate each checkout. Each has its own dependencies and built web app.

## Show the demo on a Mac

From the prepared demo checkout, start Ollama and double-click **Start Splash Demo.command**. It prepares a new fictional morning using the local model and opens [Today](http://127.0.0.1:8091/today) once the suggestions are ready. Leave Terminal open. Control-C stops this instance and discards its temporary data. The next launch starts at the beginning.

1. Open **Felt stars** and expand **Why I checked**. Compare the conversation with the progress check and diary evidence.
2. Advance the demo clock to 9:18 AM. An earlier delivery changes which activity fits. The schedule remains under the person's control.
3. In **New chat**, ask “What can I do now?” and “Why this?” to see the same suggestion and its evidence.

The history, calendar, notes and clock are fictional. The local model reads approved turns and matches evidence during preparation. This preview runs without connected accounts, notifications or live web research. Avoid entering personal information.

## Set up or refresh a checkout

Use Python 3.13 with uv, a current Node.js and npm, and Ollama. On a fresh checkout, install the demo dependencies and build the page from the repository root.

```sh
uv sync --locked
(cd web && npm ci && npm run build)
ollama list
```

The default model is `maternion/spark-x2.6:4b`. To use another installed Ollama model, run `./Start\ Splash\ Demo.command --model NAME`. Only Spark has been rehearsed. Pass `--no-open` to serve without opening a browser. A launch that cannot prepare the expected morning stops and reports the issue. If port 8091 is in use, check the existing demo before starting another.

## Promote a candidate

1. Commit the reviewed development changes. Record the full candidate SHA with `git rev-parse development`. Make sure both `git merge-base --is-ancestor main "$candidate"` and `git merge-base --is-ancestor demo "$candidate"` succeed. Stop if a branch has diverged.
2. Test the exact candidate in a clean checkout or disposable export with its own dependencies. Run the focused checks below, then rehearse the three steps above. Record the tested SHA, results and any limitations in the local handoff. Keep the previous demo available until this passes.
3. Stop the demo. In the clean **demo** checkout verify `git branch --show-current` reports `demo` and `git status --porcelain` is empty. Run `git merge --ff-only "$candidate"` with the recorded SHA. Refresh dependencies, rebuild the page and rehearse again. If a fix is needed, make it on development. Keep the previous good commit available for a separate checkout.
4. Promoting to main is a separate release decision. Review the changes, run the agreed release checks, and obtain authorization before publishing or advancing main. Bring accepted main history back into development before the next promotion.

### Focused checks

Run from a clean candidate after installing dependencies. Include extra checks for the specific changes.

```sh
.venv/bin/python -m pytest -q tests/test_demo_launcher.py tests/test_ren_profile.py tests/test_conversation_intents.py tests/test_conversation_plan.py tests/test_initiative_chat.py tests/test_morning_api.py
(cd web && npm run test -- tests/dayIsland.test.tsx tests/findingChat.test.tsx tests/morning.test.tsx && npm run build)
```

Check the live page as well. Ren starts at 8:48 AM with 97 minutes free, the 24-minute suggestion selected, a seven-minute alternative and no nudge. At 9:18 AM only 14 minutes remain and the seven-minute suggestion is selected.
