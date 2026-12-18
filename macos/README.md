# Splash for this Mac

The interview build opens Maya’s fictional workspace in a native macOS window. The app contains the web build, Python, its runtime dependencies, the local API, and a sample prepared with the installed model. A fresh session copies only a new sample database into temporary storage. No account setup is required. The working project and Terminal can stay closed. The ordinary profile still uses **Start Splash.command** and keeps its independent settings.

## Launch

Open **Splash.app** and allow time for the local engines to load. For the first launch after a build, do this before presenting. Close the window to keep the session alive. Reopen from the Dock. **Splash → Start Fresh** discards sample changes after confirmation and reloads the original morning. **Quit Splash** stops this session and deletes its temporary data. Use only sample information. Web tools can make real requests. Files explicitly exported outside the sample survive a reset.

- Open **Elm Clinic pilot** to see the customer's problem. A moved appointment appears twice. Check the import guide and pilot call in Today.
- Advance to 9:18 AM. The client moved the call up, leaving 14 minutes. The seven-minute laptop check now fits.
- On the import task save **Check that cancellation frees the 11 AM slot**. Advance one day. Ask a fresh chat “Check Today. What is my next step for Elm Clinic?”.
- For a repeatable session use **Start Fresh** before the next rehearsal. Display timing from the schedule and allow the assistant to consult Today when chatting.

## Rebuild

Use the prepared Apple silicon checkout with macOS 14 or later, the Command Line Tools, uv, Python 3.13, Node and the cached production dependencies. The script expects an unused output path. Ollama needs to be running for preparation with the chat and embedding models from [the demo guide](../docs/branches.md). The build starts from a new sample with no connected accounts.

```sh
uv sync --locked --extra voice
(cd web && npm ci && npm run build)
.venv/bin/python -IBu macos/build.py --check "$HOME/Applications/Splash.app"
```

The session reuses local Ollama, starting a loopback server if needed. It only stops a model server it started itself. Ollama and model weights remain on the Mac. Voice, pictures, editing and video use the same installed engines, model cache and machine configuration as the product. Web searches require connectivity. This build is ad hoc signed for local use. It has no Developer ID signature or Apple notarization.

The web app connects to a fresh loopback port. A private pipe keeps the server tied to the window process. The launch check waits for the app, expected sample and model, and verifies listener ownership. UI state is held by an ephemeral WebKit store. Approved documents can be opened and exported using native file dialogs. Only microphone requests from the app’s own page can request permission.
