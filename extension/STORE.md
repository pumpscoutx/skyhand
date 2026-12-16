# Chrome Web Store submission notes

What to paste into the developer dashboard for each release. Keep it in step with
`manifest.json`: the store rejects a listing whose justifications don't match it.

## Single purpose

Skyhand carries out tasks you ask for in your browser (by typing or by voice):
it reads the page, then clicks, types and scrolls for you while you watch.

## Permission justifications

| Permission | Why Skyhand needs it |
|---|---|
| `debugger` | To click, type and scroll inside the tab exactly like a person, with real input events (Chrome DevTools Protocol). Only on the tab running your task, only while it runs; Chrome shows its "is debugging this browser" bar meanwhile. |
| `tabs` | To know which tab you're looking at, open a new tab when a task asks for one, and follow the task across tabs. |
| `scripting` | To put Skyhand's pill and progress card back on a tab that was open before the extension started or was updated (content scripts only reach pages loaded afterwards). |
| `contextMenus` | Right-click on the toolbar icon: "Open Skyhand panel" and "Command bar". The first click on the icon is the listening pill, so the panel needs another way in. |
| `storage` | Your settings and your recent tasks, kept in the browser on your computer. |
| `sidePanel` | The Skyhand panel: chat, task progress, history and settings. |
| `nativeMessaging` | To connect to the Skyhand app on your computer (`ai.skyhand.brain`), which runs the AI model calls and on-device speech. |
| Host permission `<all_urls>` | You can ask Skyhand to act on any site, so it needs to read and act on whatever page you're on. It does nothing on a page until you give it a task. |
| Content scripts on `http(s)://*/*` | The pill, command bar and progress card, drawn in a closed shadow root. `keyguard.js` runs early only so typing in Skyhand's own boxes isn't swallowed by the page's keyboard shortcuts. |

## Remote code

None. All code ships in the package. The extension talks only to the Skyhand app
on the same computer (`127.0.0.1`, through native messaging).

## Data use (the "Privacy practices" form)

While you run a task, Skyhand sends the following **to the AI model provider you
chose in the app** (for example Anthropic, OpenAI or OpenRouter, or a local model):

- screenshots of the tab it is working in;
- the text visible on that page (up to 2,000 characters a turn) and a list of its
  buttons, links and fields;
- the words of your request.

Tick: **Website content**, **User activity** (the clicks and keys Skyhand makes for
your task). Skyhand does not collect personal data for itself, has no account, no
analytics and no ads, does not sell or transfer data, and uses it only to do the
task you asked. Password field values are never read into the element list.

Certify: not sold to third parties; not used for unrelated purposes; not used for
creditworthiness or lending.

## Privacy policy

The store requires a public privacy policy URL. It must say the above in plain
words: what is sent, to whom (the provider the user chose), when (only during a
task), and that nothing is kept by Skyhand's makers. Publish it before submitting.

## Before each upload

- `version` in `manifest.json` bumped (the store refuses a version it has seen);
  no `version_name` test labels.
- Remove the `"key"` field from the uploaded copy only if the store asks for it;
  it pins the extension id the native host allows (`allowed_origins`).
- Zip the `extension/` folder contents (not the folder itself).
