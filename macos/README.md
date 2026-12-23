# Splash for this Mac

## Daily use

Open **Splash.app** from Applications. On first use, Splash asks what to call you, what takes up your time, what your days look like and how you like to get help. Type or speak naturally, answer several questions at once, or say “skip” to pass on one. Closing and reopening Splash brings you back to the same question.

Today, other chats, apps and Settings become available once you finish. Splash remembers completion even if you clear your name or delete the chat. Later you can start a separate introduction from **Apps → Knowledge → About me → Get to know me**.

- Choose **Review and finish** to check the details you want Splash to use immediately. Correct a name in the chat by saying “Actually, call me Jo”. Until you finish, draft answers stay in this conversation and aren’t part of your profile.
- Choose **Now** to look for more details in the background, **Overnight** to start at 3 am local time or when the app is next open and idle, or **Skip review** to use only your selection. Keep using Splash while it works. You can cancel a pending review from this chat. This choice leaves automatic day preparation unchanged.
- Decide which suggestions to save in **Knowledge → About me**. The introduction stays in history outside automatic learning. Deleting it removes its drafts and pending suggestions. Approved facts remain until you forget them. A private chat bypasses this process.
- To pick something up another day, ask for it in an optional follow-up introduction, then open **Tomorrow · Review** and save the suggestion. It will appear in Today on that date. It does not book time or set a reminder.

- Change the name in **Settings → General**. Use **Settings → Today** to change preparation, Knowledge access and search permissions. On a fresh personal workspace, installed voice engines load while you get started. Tap the microphone to talk or hold it for one message. The microphone stays closed until you ask. Pictures start off.
- Chats, saved memories, plans, files and settings live in `~/Library/Application Support/Splash/Personal/data`. The desktop profile starts without data from the browser launcher or demo. Machine configuration and installed model weights remain shared. Calendar and Reminders use Splash’s local data.
- Open **Mail → Connect Gmail** or **Settings → Connections** for Gmail. If you previously set up Gmail on this Mac, choose Use saved setup to reuse only the OAuth client and sign in again. Otherwise follow Google’s personal setup link, create a Desktop app for an AI agent, then paste its client ID and secret or import its JSON in Splash. Choose Save and sign in. Google handles account consent in your default browser. Splash keeps the client and tokens in this profile’s macOS Keychain entry. Sign out to clear tokens and the local mail copy. The client stays available for the next sign-in.
- Regular chats can expire after 30 days of inactivity. Pin a chat to keep it. Saved memories can outlive chats and are managed in Knowledge. For a temporary session, choose **Private chat** in the sidebar.
- Closing the window keeps Splash running. Quitting stops the local assistant and its scheduled checks. Due preparation can run when you next open Splash. Quitting keeps your normal workspace.
- To begin again, open **Settings → General → Reset Splash…**. Choose **Cancel** to keep everything, or **Erase & Restart** to permanently remove this Mac’s personal Splash data, including chats, memories, Spaces, files kept in Splash, settings and local account connections. Splash reopens at the first introduction question. You’ll need to reconnect accounts. The reset leaves exported files, external accounts, shared model downloads and the demo alone.
- If a reset is interrupted, **Retry Reset…** asks for confirmation again before completing removal. Splash won’t load a partially erased workspace.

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

In Settings → Voice, enable Voice chat. Tap the microphone for hands-free conversation or hold it for a single message. Permission is requested on that first use. Finish ends the current utterance. Cancel discards it. Use Review before sending to check every transcript. A flagged name, number or negation can also prompt review. Correcting a transcript keeps it a voice message. Switching to the keyboard makes the next message a typed one. Your spoken reply setting controls playback independently. Spoken words go through the same tool approvals as typed words. Tap Splash while she’s speaking to interrupt. When the microphone supports echo cancellation, an unexpected sound can briefly pause playback. If it produces no clear words, playback resumes from the same point. Interrupting leaves completed actions intact. Closing or hiding the window stops voice.

Splash reads replies through the last sentence, including lists and table rows. Link labels are spoken. Raw URLs, citation markers and fenced code stay on screen. You can interrupt at any time.

The Libra voices can laugh, chuckle, gasp or sigh. Ask for a sound or tone directly, or leave Expressive voice on for occasional reactions. If Splash asks you to check a name during hands-free conversation, edit it and send to continue listening. Use Hear a chuckle to preview this, or disable Expressive voice. Alba is an optional English voice that runs on the CPU at a fixed pace. The preset uses [Alba MacKenna via Kyutai](https://huggingface.co/kyutai/tts-voices#alba-mackenna) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). It synthesizes new speech with voice cloning disabled. To prepare its three pinned files once, run `.venv/bin/python macos/prepare_voice.py` after installing voice dependencies. The desktop app only offers Alba when it finds those files locally.

Streaming recognition uses Silero and Parakeet v3 on this Mac. Temporary audio and partial transcripts stay in memory. Sent messages follow the current conversation's storage policy. To check the installed recognizer without using the microphone, run the synthetic replay with the local Parakeet cache available.

```sh
.venv/bin/python macos/check_voice.py --resources "$HOME/Applications/Splash.app/Contents/Resources"
```

For troubleshooting, quit Splash and launch its executable with any one of `SPLASH_ASR_BITS=16` for full-precision weights, `SPLASH_VAD=legacy` for the clip path, or `SPLASH_POCKET=off` to hide the optional voice. Restart normally to reset these overrides.

## Rebuild

Use the prepared Apple silicon checkout with macOS 14 or later, the Command Line Tools, uv, Python 3.13, Node and the cached production dependencies. The script expects an unused output path. The model's two files have to be on this Mac; [Run it](../README.md#run-it) says where they go. Quit Splash before building the sample or using `--check`: both use the model, and one Splash at a time can. The sample build starts from a new sample with no connected accounts.

```sh
uv sync --locked --extra voice
(cd web && npm ci && npm run build)
.venv/bin/python -IBu macos/build.py --personal --check "$HOME/Applications/Splash.app"
# Optional separate interview app
.venv/bin/python -IBu macos/build.py --check "$HOME/Applications/Splash Demo.app"
```

The model engine is [llama.cpp](https://github.com/ggml-org/llama.cpp)'s own release for Apple silicon, pinned in `macos/model_engine.py`. The build downloads it once into `engine/`, with the small embedding model Knowledge searches with (300 MB together, checked against their SHA-256), and packs both. A checkout without a build gets them from `.venv/bin/python macos/model_engine.py`.

The app starts the engine itself and stops it when it quits. The engine listens on a socket file in a private folder instead of a network port. The language model, its part that sees pictures included, stays outside the app, in `~/Library/Application Support/Splash/Models`, shared with the sample app and every checkout. If the files are missing, Splash says so and doesn't open. Voice, pictures, editing and video use the same installed engines, model cache and machine configuration as the product. Web searches require connectivity. This build is ad hoc signed for local use. It has no Developer ID signature or Apple notarization.

The personal build check uses a disposable directory, completes setup, quits, then reopens that directory to verify the saved profile. The sample check verifies Maya’s mailbox and Knowledge. The web app connects to a fresh loopback port. A private pipe keeps the server tied to the window process. The launch check waits for the app, expected sample and model, and verifies listener ownership. UI state is held by an ephemeral WebKit store. Approved documents can be opened and exported using native file dialogs. Only microphone requests from the app’s own page can request permission.


## Checking a personal build

Run `python3 macos/check_onboarding.py /path/to/Splash.app` from the project root on a Mac with the Swift toolchain, local models and a GUI session. This uses an invisible WebKit window and an isolated profile. It tests first launch, a direct chat link, reloading partway through, review, workspace access, cancellation of a reset, confirmed erasure, a fresh sign-in namespace and relaunch into the new introduction.
