# Splash for this Mac

## Daily use

Open **Splash.app** from Applications. Type a question or introduce yourself on Today. **Explore on my own** skips the introduction. To start another one later, open **Apps → Knowledge → About me → Get to know me** or type “Get to know me” in a regular chat. There are no sample conversations, reminders, media or connected accounts.

- Review suggested notes under the reply. You can edit, save or dismiss them. Unsaved proposals disappear on quit. Direct requests such as “Call me Jo” can save immediately with Undo. You can change or forget saved notes in **About me** and link them to an existing Space.
- The introductory chat stays in history and skips automatic learning. Deleting it removes its unsaved notes and dated suggestions. Approved facts stay in Knowledge until you forget them. A private chat bypasses this process.
- To pick something up another day, ask for it in the introduction, then open **Tomorrow · Review** and save the suggestion. It will appear in Today on that date. It does not book time or set a reminder. Preparation from other chats is optional and starts off.

- Change the name in **Settings → General**. Use **Settings → Today** to change preparation, Knowledge access and search permissions. On a fresh personal workspace, installed voice engines load while you get started. Tap the microphone to talk or hold it for one message. The microphone stays closed until you ask. Pictures start off.
- Chats, saved memories, plans, files and settings live in `~/Library/Application Support/Splash/Personal/data`. Nothing is imported from the browser launcher or the demo. Machine configuration and installed model weights remain shared. Calendar and Reminders use Splash’s local data. Gmail requires a separately configured connection.
- Regular chats can expire after 30 days of inactivity. Pin a chat to keep it. Saved memories can outlive chats and are managed in Knowledge. For a temporary session, choose **Private chat** in the sidebar.
- Closing the window keeps Splash running. Quitting stops the local assistant and its scheduled checks. Due preparation can run when you next open Splash. Quitting keeps your normal workspace. The personal app has no sample reset command.

The bundled API listens on a new loopback port with a per-launch HttpOnly cookie passed through a private pipe. Only theme and sidebar choices are mirrored to macOS preferences. A lock prevents two running copies from sharing the same workspace. The independent **Start Splash.command** browser launcher still uses the checkout’s own storage.

## Interview build

The interview build opens Maya’s fictional workspace in a native macOS window. The app contains the web build, Python, its runtime dependencies, the local API, and a sample prepared with the installed model. A fresh session copies only a new sample database into temporary storage. No account setup is required. The working project and Terminal can stay closed. The sample and personal apps have separate bundle identifiers.

### Sample session

Open **Splash Demo.app** and allow time for the local engines to load. For the first launch after a build, do this before presenting. Close the window to keep the session alive. Reopen from the Dock. **Splash → Start Fresh** discards sample changes after confirmation and reloads the original morning. **Quit Splash** stops this session and deletes its temporary data. Use only sample information. Web tools can make real requests. Files explicitly exported outside the sample survive a reset.

- Open **Elm Clinic pilot** to see the customer's problem. A moved appointment appears twice. Check the import guide and pilot call in Today.
- Advance to 9:18 AM. The client moved the call up, leaving 14 minutes. The seven-minute laptop check now fits.
- On the import task save **Check that cancellation frees the 11 AM slot**. Advance one day. Ask a fresh chat “Check Today. What is my next step for Elm Clinic?”.
- For a repeatable session use **Start Fresh** before the next rehearsal. Display timing from the schedule and allow the assistant to consult Today when chatting.

## Voice

In Settings → Voice, enable Voice chat. Tap the microphone for hands-free conversation or hold it for a single message. Permission is requested on that first use. Finish ends the current utterance. Cancel discards it. Use Review before sending to check every transcript. A flagged name, number or negation can also prompt review. Spoken words go through the same tool approvals as typed words. Tap Splash while she’s speaking to interrupt. When the microphone supports echo cancellation, an unexpected sound can briefly pause playback. If it produces no clear words, playback resumes from the same point. Interrupting leaves completed actions intact. Closing or hiding the window stops voice.

Splash reads replies through the last sentence, including lists and table rows. Link labels are spoken. Raw URLs, citation markers and fenced code stay on screen. You can interrupt at any time.

Nina can vary her tone, chuckle and laugh. Use Hear a chuckle to preview this, or disable Expressive voice. Alba is an optional English voice that runs on the CPU at a fixed pace. The preset uses [Alba MacKenna via Kyutai](https://huggingface.co/kyutai/tts-voices#alba-mackenna) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). It synthesizes new speech with voice cloning disabled. To prepare its three pinned files once, run `.venv/bin/python macos/prepare_voice.py` after installing voice dependencies. The desktop app only offers Alba when it finds those files locally.

Streaming recognition uses Silero and Parakeet v3 on this Mac. Temporary audio and partial transcripts stay in memory. Sent messages follow the current conversation's storage policy. To check the installed recognizer without using the microphone, run the synthetic replay with the local Parakeet cache available.

```sh
.venv/bin/python macos/check_voice.py --resources "$HOME/Applications/Splash.app/Contents/Resources"
```

For troubleshooting, quit Splash and launch its executable with any one of `SPLASH_ASR_BITS=16` for full-precision weights, `SPLASH_VAD=legacy` for the clip path, or `SPLASH_POCKET=off` to hide the optional voice. Restart normally to reset these overrides.

## Rebuild

Use the prepared Apple silicon checkout with macOS 14 or later, the Command Line Tools, uv, Python 3.13, Node and the cached production dependencies. The script expects an unused output path. For the sample build, Ollama needs to be running for preparation with the chat and embedding models from [the demo guide](../docs/branches.md). The build starts from a new sample with no connected accounts.

```sh
uv sync --locked --extra voice
(cd web && npm ci && npm run build)
.venv/bin/python -IBu macos/build.py --personal --check "$HOME/Applications/Splash.app"
# Optional separate interview app
.venv/bin/python -IBu macos/build.py --check "$HOME/Applications/Splash Demo.app"
```

The session reuses local Ollama, starting a loopback server if needed. It only stops a model server it started itself. Ollama and model weights remain on the Mac. Voice, pictures, editing and video use the same installed engines, model cache and machine configuration as the product. Web searches require connectivity. This build is ad hoc signed for local use. It has no Developer ID signature or Apple notarization.

The personal build check uses a disposable directory, completes setup, quits, then reopens that directory to verify the saved profile. The sample check verifies Maya’s mailbox and Knowledge. The web app connects to a fresh loopback port. A private pipe keeps the server tied to the window process. The launch check waits for the app, expected sample and model, and verifies listener ownership. UI state is held by an ephemeral WebKit store. Approved documents can be opened and exported using native file dialogs. Only microphone requests from the app’s own page can request permission.
