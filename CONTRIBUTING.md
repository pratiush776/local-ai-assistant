# Working on Splash

Start in the `development` checkout for product work. The same instructions apply to people and coding assistants.

## Before editing

1. Confirm the current request. Run `git worktree list`, `git status -sb` and `git log -1 --oneline`. If another checkout owns `development`, open that directory. Preserve unrelated work and coordinate any overlapping edits.
2. Read the latest entry in [the local engineering handoff](roadmap/SPLASH.md). If the link is missing, use `roadmap/SPLASH.md` in the first checkout listed by `git worktree list`. In a fresh clone without private notes, use the tracked documentation and Git history.
3. Follow the [branch workflow](docs/branches.md). Commit reviewed changes on `development`. Keep `demo` on its rehearsed commit until the next promotion. Leave `main` at the accepted baseline. Get the owner's approval before publishing or advancing `main`.

## Set up and verify

Use a separate environment and web build in each checkout. From its root on macOS, run

```sh
uv sync --locked --extra voice
(cd web && npm ci)
```

The Python app lives in `src/assistant`, the web interface in `web` and the Mac launcher in `macos`. See [running Splash](README.md#run-it) and [Mac packaging](macos/README.md) for setup beyond the test environment.

Run tests for the changed behavior. For example, these check the demo profiles and the web interface.

```sh
.venv/bin/python -m pytest -q tests/test_demo_profiles.py
(cd web && npm test && npm run build)
```

Use disposable profiles and fictional data for manual checks. Keep credentials, personal data, conversations, model files and local notes out of Git.

## Hand off work

Update the same local engineering handoff after decisions, changes and verification, and before pausing or handing off. Include the branch and commit, what changed, what passed, outstanding work and limitations. Omit credentials, personal data and raw conversations.

Keep shared instructions in this file. `AGENTS.md` points here. For tools that read `CLAUDE.md`, use a local link with `ln -s CONTRIBUTING.md CLAUDE.md` in a new checkout if the file is absent. Preserve existing personal instructions. Use `git worktree list` to find checkouts instead of relying on a tool's private workspace.

## Tutoring

For tutoring, use the shared [teaching contract](roadmap/method.md), including session startup, handoff and peer review. Start at **Right now** in [ROADMAP.md](ROADMAP.md). All tutors use one syllabus and one progress record. For a standalone coding or review request, handle the requested work. Advance a lesson only when the user is working through it and has met the dossier's completion criteria.
