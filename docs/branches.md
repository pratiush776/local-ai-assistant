# Splash branches and demo

| Local branch | Purpose | How it changes |
| --- | --- | --- |
| `main` | Published baseline | An accepted release can advance it. Preparing a demo leaves it alone. |
| `development` | Working product | Make changes and commits here. Review pending files before staging. |
| `demo` | Full product for presentations | Include main and the rehearsed development features. Advance by fast-forward to the exact tested commit. Make fixes on development. |

These are local conventions. No server rule enforces them. Keep development and demo local until the owner authorizes publication. Leave the older worktrees in place. Use `git worktree list` to locate each checkout. Each has its own dependencies and built web app.

## Use Splash on your Mac

**Splash.app** keeps a separate personal workspace across restarts. Use the [Mac packaging instructions](../macos/README.md) with `--personal` for a normal daily installation. Personal data stays outside the app bundle and the project.

## Show the demo on a Mac

For an interview on a Mac with the personal app installed, open **Splash Demo.app** in your Applications folder. It starts an isolated sample without Terminal. Closing the window keeps the session open. **Splash → Start Fresh** resets the sample after confirmation. Quitting discards the session. See [Mac packaging](../macos/README.md).

For the browser version, quit Splash and double-click **Start Splash Demo.command**. It prepares a new fictional morning using the built-in model and opens [Today](http://127.0.0.1:8091/today) once the suggestions are ready. Leave Terminal open. Control-C stops this instance and discards its temporary data. The next launch starts at the beginning.

1. From **Today**, send an ordinary greeting in the message box below the cards. Try a creative question or ask Splash what it knows about your day. The app uses its regular assistant and its built-in model.
2. Choose **Today** in the sidebar. The conversation appears just below it. Open the longest gap and ask how much time it gives you. In Schedule, select the reminder to leave and ask what to bring. Check that the answer uses the note. Return to Today. Under **Progress checks**, open the appointment import check and expand **Why I checked**. The source conversation is **Elm Clinic pilot**. Nina reported a duplicate booking when she moved an appointment from 9 AM to 11 AM. Use the message box to ask what fits before the next commitment, then ask why. The assistant can consult the same live Today data.
3. Return to **Today** and advance the demo clock to 9:18 AM. The pilot call moves up to 9:32 AM. The seven-minute laptop check fits in the new opening. Ask again in chat. Open the app drawer from Splash or **Apps** and compare with Calendar. Use the Calendar title to switch directly to Reminders.
4. Try adding a reminder ten minutes from now. Check its time and confirm it. Both Reminders and Today should reflect the change. Explore the sample inbox and search the approved notes in Knowledge. A draft always needs confirmation.
5. In **Schedule**, open **Plan** beside the date. Preview and accept a work block, return to Today and check its effect on free time in Schedule and chat. A plan never books Calendar by itself.
6. In **Settings**, switch on **Voice** and check **Pictures**. Try a voice preview and a public web search. Only approve a rendering job when ready for local GPU work. A video temporarily puts chat and speech away.
7. Open **Settings → Storage**. The fictional demo includes the preview artwork in Paper boat, Blue hour and Alpine lake, with small, playable local files. New demo sessions enable Pictures when installed. Open Paper boat and compare an edit with its source. Remove Edit 2, check that the clip will remain, then choose Undo before leaving the review. Pin and unpin the conversation. Open a version, keep one result and remove an intermediate edit. Check that completed descendants still open. After deleting the sample conversation, verify the kept file is still available in Storage. Remove the kept link when finished. Only unpinned, successfully processed chats expire after 30 idle days. Saved memories remain.
8. Write a new first-person commitment in a regular chat. In **Settings → Today**, choose **Run now**, then open its progress check. Save a next step and advance the sample clock to tomorrow. Confirm the step remains in Today and ask a new conversation what fits. Mark the project done and undo it in Settings. The sample starts with local preparation and Knowledge enabled. In a regular profile, enable them explicitly. Both use the same reader and scheduler. Public research starts off in both. Only approve generic public phrases, then verify **Stop searches** removes their findings.

Both launchers load the Mac’s installed speech, picture and video engines. The demo uses sample records, a stepped clock, the built-in model, a local test mailbox and a fresh temporary profile. It keeps personal accounts, external mail delivery and Mac reminder notifications out of the rehearsal. Mail access for the prepared brief is a separate permission and begins off. Web search sends terms to the search provider. Reading a page contacts that website. Use fictional content only.

Keep scoped research handlers in the individual experiments. A working demo must be able to leave Today, hold an unrelated conversation, and come back to the same data. A successful morning preparation alone does not qualify a build for presentation.

## Set up or refresh a checkout

Use Python 3.13 with uv, and a current Node.js and npm. On a fresh checkout, install the demo dependencies, fetch the model engine and build the page from the repository root.

```sh
uv sync --locked --extra voice
.venv/bin/python macos/model_engine.py
(cd web && npm ci && npm run build)
```

The language model's two files are kept once for the whole Mac; [Run it](../README.md#run-it) says where they go. One Splash at a time can use them, so quit the Mac app and other checkouts before presenting. The rehearsals so far were on the earlier model: rehearse again before the next presentation. Document uploads use the locally cached Docling assets and tokenizer. Pass `--no-open` to serve without opening a browser. Startup checks the morning and waits for the general model to be ready. If port 8091 is in use, check the existing demo before starting another.

For an optional installed-engine check, run `.venv/bin/python -IBu experiments/splash_demo.py --port 8094 --no-open` in a separate Terminal. Run `.venv/bin/python -Iu experiments/product_check.py` in the same checkout. This uses a temporary profile and public web requests. The default check declines media jobs. Add `--render` to generate a draft and short video. Stop the temporary instance afterward.

To verify picture editing in the isolated 8094 demo, run
`.venv/bin/python -Iu experiments/product_check.py --checks edit --render`.
It creates two synthetic test pictures, confirms the selected area and source
order, runs a real edit, then checks a follow-up rotation, the unchanged pixels
outside the selection and the original file. Omit `--render` to decline at preview.
The check needs an installed editing checkpoint and restores the Pictures switch.
Run the same command with `--checks animate --render` to decline a video from
an upload, then approve a flipped copy and a four-second video. The check
decodes the first frame to confirm that the video uses the flipped version.
Use `--checks sequence --render` for one approval that makes a new picture
and animates it. This checks both results on reload and compares the decoded
first frame with the generated still. Without `--render` it declines both.

## Promote a candidate

1. Commit the reviewed development changes. Record the full candidate SHA with `git rev-parse development`. Make sure both `git merge-base --is-ancestor main "$candidate"` and `git merge-base --is-ancestor demo "$candidate"` succeed. Stop if a branch has diverged.
2. Test the exact candidate in a clean checkout or disposable export with its own dependencies. Run the focused checks below, then rehearse the steps above. Record the tested SHA, results and any limitations in the local handoff. Keep the previous demo available until this passes.
3. Stop the demo. In the clean **demo** checkout verify `git branch --show-current` reports `demo` and `git status --porcelain` is empty. Run `git merge --ff-only "$candidate"` with the recorded SHA. Refresh dependencies, rebuild the page and rehearse again. If a fix is needed, make it on development. Keep the previous good commit available for a separate checkout.
4. Promoting to main is a separate release decision. Review the changes, run the agreed release checks, and obtain authorization before publishing or advancing main. Bring accepted main history back into development before the next promotion.

### Focused checks

Run from a clean candidate after installing dependencies. Include extra checks for the specific changes.

```sh
.venv/bin/python -m pytest -q tests/test_demo_launcher.py tests/test_maya_profile.py tests/test_demo_mail.py tests/test_product_knowledge.py tests/test_today_chat_context.py tests/test_api_app.py tests/test_ren_profile.py tests/test_conversation_intents.py tests/test_conversation_plan.py tests/test_initiative_chat.py tests/test_morning_api.py tests/test_today_api.py tests/test_product_day.py tests/test_storage_management.py tests/test_delete_leaves_nothing.py tests/test_private_chat.py tests/test_today_preparation.py tests/test_daily_projects.py tests/test_project_reader.py tests/test_project_research.py
(cd web && npm run test -- tests/dayIsland.test.tsx tests/findingChat.test.tsx tests/morning.test.tsx tests/practicalToday.test.tsx tests/newChat.test.tsx tests/apps.test.tsx && npm run build)
```

Check the live page as well. Maya starts at 8:48 AM with 97 minutes free, the 24-minute suggestion selected, a seven-minute alternative and no nudge. At 9:18 AM only 14 minutes remain and the seven-minute suggestion is selected.

The demo hides the private chat entry. To rehearse it, use a disposable regular
profile with fictional content. From Today choose **Private chat** in the sidebar,
enable and disable Knowledge, send a distinctive sample phrase and
check the URL and sidebar. Decline a web search before it contacts a provider.
End the chat and confirm the sample phrase is absent from history and the
profile. Repeat with a small attachment and refresh to check cleanup.
Run `tests/test_private_chat.py` plus the Chromium private and storage specs.
