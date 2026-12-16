# Skyhand for Chrome, Edge and Brave

The browser half of Skyhand: a command bar (Alt+K), a floating progress card, an on-page cursor, a side panel and a toolbar popup. Planning happens in the Skyhand brain on your computer; the extension shows what is going on and carries out the steps in your tab with `chrome.debugger`.

## Install

Pick whichever suits you. All three load the same extension, with the same fixed id.

**From the Skyhand app (easiest, stays up to date).** Settings → Browser → **Set up**. Skyhand puts the extension in
`~/.skyhand/extension` and opens that folder. In `chrome://extensions` (or `edge://extensions`, `brave://extensions`)
turn on **Developer mode**, click **Load unpacked** and choose it. Each app update refreshes that folder, so the
extension updates with the app (the browser loads the new files when it restarts).

**From a release.** Download `Skyhand-extension.zip` from the
[latest release](https://github.com/pumpscoutx/skyhand-app/releases/latest), unzip it, then **Load unpacked** as above.

**From source.** **Load unpacked** this `extension/` folder. Run `skyhand setup` once so the browser can find
Skyhand (the Windows app does this by itself).

The Chrome Web Store listing is on its way; [STORE.md](STORE.md) has the submission notes.

No helper? Run `skyhand serve`, then paste its pairing code under **Settings → Connection → Advanced**.

The extension id is fixed (`ldajdphlfghpmokgdjpckgljancdjpfm`) by the public `key` in `manifest.json`, so the helper can trust exactly this extension. The matching private key (for packing a `.crx`) is kept out of the repository, in `keys/`.

Change the shortcut at `chrome://extensions/shortcuts`.

## Files

| File | What it is |
| --- | --- |
| `manifest.json` | Manifest V3: `debugger`, `tabs`, `storage`, `sidePanel` |
| `background.js` | Link to the brain, DevTools relay, task state for every view |
| `content/overlay.js`, `overlay.css` | Command bar, progress card and cursor, in a closed shadow root |
| `ui/panel.html`, `popup.html`, `app.js`, `app.css` | Side panel and popup (one script, two layouts) |
| `ui/format.js` | Turns command lines into readable steps (`press #12` → Click “Search”) |
| `ui/models.js` | Settings → Model: sign in, keys, local models, test and switch |

`ui/format.js`, `ui/models.js` and `ui/app.css` are shared with the desktop app (`src/skyhand/desktop/web/`): copy changes across; a test checks they match.

## Brand

Colours, radii and fonts are custom properties at the top of `content/overlay.css` and `ui/app.css` (`--accent`, `--accent-2`, ...). Toolbar icons are not included yet: add `icons` to `manifest.json` when the brand artwork is ready.

## Debugging

In `chrome://extensions`, click **service worker** under Skyhand to open its console. `skyhand.snapshot()` shows the current state; `skyhand.startTask({text, tabId, live})` starts a task.
