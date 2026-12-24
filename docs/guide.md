# Skyhand guide

Everything beyond the [README](../README.md): each app in detail, models, the command line, and building releases.

- [The Windows app](#the-windows-app)
- [The macOS app](#the-macos-app)
- [The browser extension](#the-browser-extension)
- [Use the plan you already have](#use-the-plan-you-already-have)
- [Connect a model](#connect-a-model)
- [Use any model](#use-any-model)
- [Command line](#command-line)
- [Browser mode](#browser-mode)
- [Live mode (preview)](#live-mode-preview)
- [Use it from other agents (MCP)](#use-it-from-other-agents-mcp)
- [Command grammar](#command-grammar)
- [Why it feels fast](#why-it-feels-fast)
- [Safety](#safety)
- [FAQ](#faq)
- [Building the Windows app](#building-the-windows-app)
- [Building the Mac app](#building-the-mac-app)
- [Release check](#release-check)
- [Third-party](#third-party)

## The Windows app

Install with `SkyhandSetup-<version>.exe` (per user, no admin prompt), or from source:

```powershell
pip install -e ".[voice]" # in a virtual environment; Python 3.12+ (voice: the microphone and on-device speech)
skyhand setup             # Start menu entry, start with Windows, browser extension link
```

Open **Skyhand** from the Start menu. It lives in the tray:

- **Ctrl+Shift+Space** anywhere opens the Skyhand window. Type what you want and press Enter. Change the shortcut in Settings by pressing the new keys.
- **Ctrl+Alt+Space** anywhere starts listening: just say what you want. Skyhand transcribes as you talk and **starts the task as soon as the words so far are a complete request**, without waiting for you to finish. Whatever you say after that reaches the running task. Say "open Notepad and write a thank-you note to Ada for the flowers" and Notepad is already opening while you finish the sentence (in our test it started 5 s before the end of a 7 s sentence); the note is then typed with all the details. A task that started early never finishes before you do: it waits for your last words and carries on if they ask for more. The same utterance never runs twice. Press the shortcut again or **Done** to stop listening. The microphone button in the window does the same.
- **Skyhand's cursor**: an orange pointer glides to each place Skyhand acts, says what it is doing ("Click", "Type “…”"), ripples on a click and bobs while it thinks. In Preview it shows exactly where Skyhand would act. Clicks pass through it; turn it off in Settings.
- The window hides while Skyhand works, so it never covers what Skyhand is looking at. A **progress card** in the corner shows each step and a timer, has **Stop**, and asks before risky steps (**Allow** / **Skip**) when you turn that on in Settings. Skyhand's own screenshots never include the card or its cursor.
- **Take over any time:** move your mouse or type and Skyhand pauses until you stop. **Esc** twice stops it.
- **History** keeps every task with its steps. **Run again** repeats one.
- Right-click the tray icon for Stop, Settings, Start with Windows and Quit.
- **Opens listening.** Opening Skyhand (Start menu, shortcut, or opening it again) shows a small widget at the top of the screen: the Skyhand logo glowing while it listens, and one line underneath with your words, what it's doing, then the result, plus a stop button. Speak right away: what you say while the speech model loads is kept. It keeps listening, one request after another, and stops after a minute of quiet or when you press stop. Click the logo to stop or start listening, click the line (or right-click the logo) for the full window. Settings → Listen when Skyhand opens turns this off. (Windows; the Mac app comes next.)
- **No approval stops.** What you ask for just runs: no "Allow?" prompts and no per-step risk check holding up each click. Settings → Ask before risky steps turns them back on. Typing destructive shell commands (`rm -rf`, `sudo` and the like) is still refused, so text on a web page can't trick Skyhand into them. `wait` lines end as soon as the screen settles, not after the full time. Forms are filled by keyboard (Tab between fields, the first letters of a dropdown option, Space for a checkbox), which is fast and never misses a dropdown. "Done" is checked against the screen by a judge model, and a result the screen doesn't show is reported as not confirmed, never as Done.
- **Keys and clicks only go where Skyhand looked.** Every screenshot records which app was in front. If a different app is in front when a click or keystroke is about to happen (an app closed, a pop-up appeared, you switched windows) and Skyhand's own action didn't bring it there, the action is refused and Skyhand looks again. Opening an app with launch waits until that app's window is actually in front. (Windows; the Mac app comes next.)
- **Fast starts.** Plain spoken commands ("open Spotify", "go to github.com and…", "scroll down") start the moment you say them, without waiting for a model. A request that begins with an installed app ("Open Notepad and…") opens it right away (`launch "Notepad"`, through the Start menu on Windows or `open -a` on macOS), so the model starts from a screen where the app is already open.

`skyhand setup --remove` undoes everything setup did; the installer's uninstaller does the same for an installed app.

## The macOS app

Skyhand for Mac is a menu-bar app in `app/` (Swift, macOS 14 or later). It captures the screen, streams it with your voice to the Skyhand brain, and runs the brain's commands. The release disk image has the brain inside, so nothing else needs installing. To build from source you need only the Command Line Tools, not Xcode.

```bash
make app                             # .venv brain + app/build/Skyhand.app, ad-hoc signed
make app-debug                       # same with a faster debug build
```

When nothing answers at the brain URL (`ws://127.0.0.1:8765/v1/session` by default), the app starts its brain: the one inside the app, else this folder's `.venv` (or `uv run`) using the model you picked, and stops it when you quit. The key you paste in onboarding or Settings is stored in your login Keychain and handed only to that brain process, as its environment: never over the network, never to files or logs. Saving a key or picking another model restarts that brain, so a pasted key works right away. If something is missing, the popover says what to run. The brain's log is `~/Library/Logs/Skyhand/brain.log`.

To run the brain yourself (another port, a remote machine, your own keys from the environment), start it first and the app uses it as is, or turn off "Start the brain automatically" in Settings. Keys saved in the app are not sent to a brain you started; export them before `skyhand serve`:

```bash
skyhand serve --provider openrouter:anthropic/claude-haiku-5.5 --decider openai:gpt-6-luna
```

Hold ⌃Space to talk, or type in the popover.

**Permissions.** Onboarding walks you through each one and opens the right System Settings page.

| Permission | Why |
|---|---|
| Screen Recording | frames for the model |
| Accessibility | pressing buttons, focusing fields and inserting text; posting input; noticing when you touch the mouse or keyboard |
| Microphone | push to talk, open only while ⌃Space is held |
| Input Monitoring | only if macOS refuses the listen-only input tap without it |

**Three modes.** Pick one in the popover.

| Mode | What it does | Your pointer | When you touch the mouse or keyboard |
|---|---|---|---|
| Dry-run | Plans the input and shows the companion at the target. Posts nothing. | untouched | the current command stops |
| Background (app default) | Acts inside the target app through Accessibility (press, focus, insert text), else sends input to that app only. Another app can stay in front. | never moves | nothing: keep working in other apps |
| Drive | Uses the real mouse and keyboard, like a person. Needs "Allow Drive mode" in Settings. | moves | you take over: the command stops and held keys and buttons are released |

In every mode, **Esc twice** within one second stops everything. Actions that need your confirmation show a countdown pill with Cancel and Now:

The companion shows what Skyhand is doing at a glance:

Background mode is tested end to end against `FixtureApp`, a small test app in the package: Skyhand typed into its search field and pressed Search, the result label read back "Results for Jev" through Accessibility, and the frontmost app stayed the same.

For scripts and CI there is a headless client with the same stack and no UI:

```bash
app/build/skyhand-client doctor           # permissions, displays, keyboard layout
app/build/skyhand-client connect --brain ws://127.0.0.1:8765 --mode background --target-app FixtureApp
```

Swift tests run offline (no capture, no microphone, no posted input; one test starts the brain from `.venv` on a free local port when it exists):

```bash
cd app && ./scripts/test.sh                # use this rather than plain `swift test` with only the Command Line Tools
```

## The browser extension

The extension brings Skyhand into the browser you already use, with your own tabs and sign-ins.

- **Command bar.** Press **Alt+K** on any page, type what you want, Enter. Tab switches between **Act** and **Preview** (plans every step, clicks nothing); arrow keys bring back recent requests.
- **Progress card.** A small floating card shows the current step, the time and a Stop button. Expand it for every step as it happens. Drag it anywhere; it settles into the nearest corner and moves out of the agent's way.
- **On-page cursor.** Skyhand's cursor flies to each target, rings the element it acts on and shows what it is typing.
- **Approvals (optional).** With Settings → Ask before risky steps on, sending, deleting and buying wait for your **Allow** in the card.
- **Stop.** Press **Esc** twice on the page, or Stop.
- **Voice.** The microphone button in the panel and popup listens through this computer's microphone (the Skyhand app does the listening, so install `.[voice]`). As on Windows, the task starts on the current tab as soon as what you have said is a complete request, and the rest of the sentence reaches the running task.
- **Side panel.** A quiet conversation with Skyhand next to the page (it opens straight to the message box): ask in words or by voice, attach images or text files (button, drag and drop, or paste), follow each step live, copy a reply or run it again. Follow-ups know what you asked before; the pencil starts a new conversation. Replies to spoken requests are read aloud (Settings → Read replies aloud).
- **Popup.** A quick box for one task, plus history and settings (pairing, default mode, cursor, card position, theme).

Set it up once:

1. Install Skyhand and run `skyhand setup` (see [The Windows app](#the-windows-app)). This lets the extension find Skyhand by itself.
2. Open `chrome://extensions` (or `edge://extensions`), turn on **Developer mode**, click **Load unpacked** and pick the `extension/` folder.
3. That's it: the extension starts Skyhand when needed and pairs with it, with no code to copy. If no model is connected yet, Settings opens on **Model**.

Without `skyhand setup`, run `skyhand serve` and paste the pairing code it prints under **Settings → Connection → Advanced**. The same place takes the address of Skyhand running on another computer (use `wss://` across a network).

While Skyhand works in a tab, Chrome shows "Skyhand started debugging this browser"; that bar is how Chrome tells you an extension is controlling a tab, and closing it stops the task. Only the extension can reach the brain's `/v1/extension` endpoint (websites cannot), and only with the pairing code from `~/.skyhand/extension-token`. The helper that hands the code over (`ai.skyhand.brain`) answers only the Skyhand extension's fixed id.

## Use the plan you already have

Skyhand can run on the Claude or ChatGPT plan you already pay for, with no API key: Settings → Model → **Claude
plan** or **ChatGPT plan** → Connect. Skyhand installs the maker's official app if it's missing (`claude` from
Anthropic, `codex` from OpenAI) and opens that app's own sign-in in your browser. The sign-in stays with the official
app; Skyhand never sees, stores or forwards it. Each task turn is the same Skyhand prompt and screenshot any other
model gets, so tasks run the same way (the release check, `python evals/run.py claude-plan:haiku`, passes the same
pages). Plans are personal: use them on your own computer only. Google doesn't allow other apps to use Gemini
subscriptions, so Gemini needs an API key (AI Studio has a free tier). From a terminal: `skyhand plan status` and
`skyhand plan connect claude-plan`.

## Connect a model

Every Skyhand surface (the Windows app, the extension, `skyhand connect`) offers the same choices under **Settings → Model**:

| Choice | How you connect |
|---|---|
| **OpenRouter** (recommended) | **Sign in** with your OpenRouter account. Skyhand gets its own key on your account (revoke it there any time), and you can use hundreds of models with your credit. |
| **OpenAI**, **Anthropic**, **Google Gemini** | Paste an API key. Gemini keys from Google AI Studio have a free tier. |
| **Ollama**, **LM Studio** | A model running on your own computer: private, free, no key. Skyhand sees whether it is running and lists your installed models. |
| **Other server** | Any OpenAI-compatible endpoint (Groq, Cerebras, Together, vLLM, your own server): address plus optional key. |
| **Demo** | A scripted model for a first look. It never clicks. |

**Test** checks the connection, shows how fast the provider answered, lists the models the account offers (models that can see images first) and, for OpenRouter, the credit left. Problems come back as plain sentences with a next step ("Your OpenAI account has no credit left…"). A model is saved only after it passes the test.

Keys go to the operating system's credential store: **Windows Credential Manager** or the **macOS Keychain** (the same items the Mac app uses). They never go to config files, logs or the command line. The UI only ever shows a key's last four characters. A key in an environment variable still wins over a stored one.

From a terminal: `skyhand connect` shows what is connected, `skyhand connect openrouter` signs in, `skyhand connect anthropic` asks for a key, `skyhand connect ollama --model qwen2.5vl:7b` uses a local model.

**Voice** turns speech into text **on this computer**, streaming: no key, and your voice never leaves the PC. The first time you talk, Skyhand downloads a 57 MB speech model (once). Words appear about 0.7 s after you say them, and the end of a sentence is ready about half a second after you stop. The "can it start yet?" check goes to Claude Haiku on OpenRouter, or to your connected model (about 0.8 s, and only the words, never audio). Without a connected model, Skyhand still hears you, but waits for the end of the sentence before it starts. If the microphone delivers only silence, Skyhand says so (usually a mute key). Without the voice extra, speech goes to your connected account instead (Voxtral on OpenRouter, OpenAI's transcription model, or Gemini).

**Subscriptions:** Claude Pro/Max and ChatGPT Plus/Pro plans connect through their makers' official apps (see [Use the plan you already have](#use-the-plan-you-already-have)). Gemini subscriptions can't be used by other apps: use a Gemini API key.

## Use any model

| Provider string | Uses |
|---|---|
| `openai:<model>` | OpenAI Responses API, streamed |
| `openai-realtime:<model>` | OpenAI Realtime over WebSocket |
| `anthropic:<model>` | Anthropic Messages API, streamed |
| `gemini:<model>` | Google Gemini, streamed |
| `gemini-live:<model>` | Gemini Live API (audio and frames in) |
| `gemini-computer-use:<model>` | Gemini Computer Use, actions converted to commands |
| `openrouter:<model id>` | any model on OpenRouter, e.g. `openrouter:anthropic/claude-haiku-5.5` |
| `ollama:<model>`, `lmstudio:<model>`, `vllm:<model>`, `openai-compatible:<model>` | local or self-hosted servers |

Decision models (`--decider`): `openai:gpt-6-luna` (OpenAI Decisions API), `structured:<provider string>` (JSON answers from any provider above), `jev` (TypeSafe), `jev:openrouter:typesafe/jev-1.14` (Jev through OpenRouter's Decisions API, same OpenRouter key as the planner), `local` (offline heuristics, used when no key is set).

Keys are read at call time from environment variables (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, ...), or, when the variable is not set, from the OS credential store under the same name ([Connect a model](#connect-a-model)). Use another variable name with `--key-env anthropic=MY_CLAUDE_KEY`. See `.env.example`.

Pointer lane (optional): with `SKYHAND_POINTER=dexter` and `SKYHAND_DEXTER_URL=ws://host:port/ws` pointing at a running Dexter-1 server, the planner can write `point "Click the \"Apply\" button"` and a small pointer model finds the target. The clicks, scrolls and drags it returns go through the same safety gate and modes. It only sees frames of the one app the client targets. On an M1 Pro (MLX) a step takes about 0.95 s; a 4090-class GPU is built for about 0.13 s. `skyhand doctor` checks the connection. The instruction text and the app's frames go to that server: for a remote one use `wss://` or an SSH tunnel and set `DEXTER_SERVER_KEY` (server) and `SKYHAND_DEXTER_KEY` (Skyhand); `ws://` to another host is refused unless `SKYHAND_DEXTER_ALLOW_CLEARTEXT=1`.

## Command line

`make app` (or `make brain-only` to skip the app) puts the `skyhand` command in `.venv`. To install by hand instead:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"            # add ,voice for the microphone: ".[dev,voice]"
```

Grant Screen Recording, Accessibility and Input Monitoring to the terminal you run it from, then check your setup. `doctor` shows permissions, which API keys it can see (names only, never values), the selected model and whether its key is available (here, and in the app), and which models answer, then lists what to fix in plain words, with the exact System Settings page to open:

```bash
skyhand doctor
```

Dry run on your real screen. It prints the commands and the OS events they would cause, and injects nothing:

```bash
export OPENROUTER_API_KEY=...       # and OPENAI_API_KEY for the decision model
skyhand run --dry-run --text "search for Jev in the browser" \
  --provider openrouter:anthropic/claude-haiku-5.5 --decider openai:gpt-6-luna
```

When the dry run looks right, go live. Skyhand asks you to confirm first. Press **Esc twice** within one second to stop everything; touching the mouse or keyboard pauses the agent.

```bash
skyhand run --live --text "search for Jev in the browser" \
  --provider openrouter:anthropic/claude-haiku-5.5 --decider openai:gpt-6-luna
```

Talk instead of typing:

```bash
skyhand run --voice --provider gemini:gemini-3.1-flash-lite           # microphone
skyhand run --voice-file hello.wav --provider gemini:gemini-3.1-flash-lite
skyhand replay runs/                                                  # timing table of the last run
```

## Browser mode

Drive one browser tab instead of the whole screen. It is faster and more accurate than screen control: the model sees only the page, gets a numbered list of the page's buttons, links and fields, and acts on them by number (`press #4`, `type #2 "shoes"`). Input goes into the page, so your mouse and keyboard stay yours and the window can sit behind others.

```bash
skyhand run --browser --url github.com --text "find the most starred Python repo this week"          # dry run
skyhand run --browser --live --url github.com --text "find the most starred Python repo this week"   # acts
```

Skyhand starts Chrome, Edge, Brave or Chromium with its own profile in `~/.skyhand/browser-profile` (Chrome does not allow remote control of your everyday profile, and this keeps your normal browsing out of the agent's reach). Sign in to sites there once; it is remembered, and the browser stays open between runs. To use a browser you started yourself, start it with `--remote-debugging-port=9222` and Skyhand attaches to it. The model navigates with `goto "url"` (plain words search the web; `goto back`, `goto reload`), and pages that open in a new tab are followed.

## Live mode (preview)

Live mode keeps one realtime multimodal model connected: it hears you continuously, sees the screen as it changes (about one frame per second while you talk, fewer when idle) and acts through tool calls while you are still speaking. It is separate from the `--live` flag, which only turns off dry-run.

- **Tools.** `act` runs command lines, `find` resolves a described target from the target app's accessibility tree first and falls back to a grounding model, `check` asks the decision model whether something is done, `say` shows text in the speech bubble, and `task` hands longer multi-step work to the regular planner.
- **Same safety.** Every action goes through the same gate as the rest of Skyhand: risk check, confirmation for sends and deletes, dry-run, Background and Drive modes, and Esc twice. Raw coordinates are only accepted near something `find` returned.
- **Privacy.** With a target app set, only that app is captured and read: accessibility lookups read the target app only, password field values are never read, and anything outside the target app's windows is masked out of the frames.
- **Providers.** `live_provider` in `skyhand.toml`: `gemini-live:<model>` (default) or `openai-realtime:<model>`. `qwen:<model>` (Qwen Omni realtime) is experimental and untested: the CLI can use it, the app never offers it. `fake:fixture` runs offline for tests.

Turn it on with **Live** in the app's popover, or headless with `app/build/skyhand-client connect --target-app FixtureApp --mode background --live`. `skyhand bench live` compares Live mode with the planner loop on `FixtureApp`.

Live mode is a preview. Results with real models are still being measured, and the OpenAI Realtime backend has not been run against the live API yet.

## Use it from other agents (MCP)

`skyhand mcp` serves MCP over stdio. For HTTP, set `SKYHAND_MCP_TOKEN` to a random secret generated with `openssl rand -hex 32`, start `skyhand mcp --http 127.0.0.1:8766`, and send `Authorization: Bearer <token>` on every request to `http://127.0.0.1:8766/mcp`. Put your provider keys in the environment the server starts in. If a client cannot find `skyhand`, use the full path from `command -v skyhand`.

Claude Code:

```bash
claude mcp add skyhand -- skyhand mcp
```

Codex (`~/.codex/config.toml`):

```toml
[mcp_servers.skyhand]
command = "skyhand"
args = ["mcp"]
```

Cursor (`.cursor/mcp.json`):

```json
{ "mcpServers": { "skyhand": { "command": "skyhand", "args": ["mcp"] } } }
```

Tools:

| Tool | What it does |
|---|---|
| `skyhand_observe` | Latest screen frame plus label, mode and tasks |
| `skyhand_run_task` | Start a task (`text`, `mode`, optional `provider` and `decider`); returns a task id |
| `skyhand_task_status`, `skyhand_tasks` | Follow one task or list them |
| `skyhand_act` | Send command lines, validated and passed through the safety gate |
| `skyhand_decide` | Ask the decision model typed questions about the current frame |
| `skyhand_point` | Hand one mouse step (`Click the "Apply" button`) to the optional pointer lane |
| `skyhand_stop` | Stop the planner and cancel pending commands |
| `skyhand_set_mode` | Switch between `dry-run`, `background` and `drive` while idle |

Run `skyhand serve` with the app connected and the MCP server drives the app through the same brain. With no app connected, it captures the screen itself and runs in dry-run only.

## Command grammar

```
move X Y            click X Y [left|right|middle] [xN]     double X Y
drag X1 Y1 X2 Y2    scroll X Y DX DY                        type "text"
press KEY[+KEY]     hold KEY | release KEY                  wait MS
hold mouse [left|right|middle] | release mouse
inspect X Y W H     say "short spoken reply"                done "summary"
task add "..." | task activate ID | task done ID | note "..."
point "Click the \"Apply\" button"   (pointer lane, when configured)
press #N            type #N "text"      focus #N             (accessibility element N)
```

Coordinates are screenshot pixels; the executor maps them to screen points. When the app limits itself to one target app, each turn also lists that app's accessibility elements as `#N`, and the model can act on an element by its number instead of guessing pixels. The app checks the element again right before acting and refuses if it changed.

## Why it feels fast

- **Continuous screen, not screenshot turns.** Frames stream in as the screen changes, so the planner always sees a recent picture without waiting for a capture step.
- **Commands dispatched line by line.** The first click runs while the model is still writing the second line.
- **Quick judgments on a decision model.** Yes/no and pick-one questions go to a model built for them instead of the planner. On one screenshot, five typed judgments took 736 ms on the OpenAI Decisions API versus 2,619 ms to first text on the Responses API (single run, not a benchmark).
- **Risk checks overlap with streaming.** Each command is assessed as soon as its line arrives, so safety does not wait for the whole reply.

## Safety

Skyhand can see your screen and, in live mode, use your mouse and keyboard. It is built so you stay in charge:

- **Dry-run is the CLI default.** Nothing is injected unless you pass `--live`. In the Mac app you pick the mode, and Drive mode needs its own opt-in in Settings.
- **Esc twice stops everything.** Press it twice within one second; held keys are released. `--live` refuses to start if it cannot listen for this.
- **Your input wins.** In the CLI and in the app's Drive and Dry-run modes, moving the mouse or typing stops the agent. In Background mode you keep working in other apps while it acts, and Esc twice still stops it.
- **No approval prompts by default, with limits that always hold.** Tasks run without stopping to ask, for speed. Settings → Ask before risky steps brings back confirmation for sending, deleting and buying. Typing destructive shell commands (`rm -rf`, `sudo` and similar) is always refused, keys and clicks only go to the window Skyhand looked at, and Skyhand never goes to another site or app on its own to buy, book or send.
- **No telemetry.** Timing logs stay on your machine under `runs/`. Screenshots go only to the model providers you choose; use a local model if that is not acceptable.
- **MCP stays local.** HTTP binds to `127.0.0.1` and requires a bearer token. Anyone with the token can use the same brain and see screen images. Share it only with trusted clients.

Report vulnerabilities privately; see [SECURITY.md](../SECURITY.md).

## FAQ

**Do I need an API key?** Not with a Claude or ChatGPT plan, OpenRouter, or a local model through Ollama. A Gemini key is the fastest way: a live model then watches the screen. The Demo model runs offline for a first look.

**Where do my keys go?** The app keeps them in your login Keychain and passes the ones the brain needs (your model's key, the Live model's key, and OpenAI's for voice) to the brain it starts, as environment variables of that one process. A brain you start yourself, and the command line, read your environment instead. Keys are never written to files or logs, and provider errors that echo a key back are scrubbed before they are shown or logged.

**What leaves my Mac?** Screen frames, and your voice while you hold ⌃Space, go to the model provider you picked and nowhere else. There is no telemetry. Pick a local model if nothing should leave the machine.

**Will it take over my mouse?** Only in Drive mode, which you have to allow in Settings. Dry-run posts nothing, and Background acts inside the target app while your pointer stays put. Esc twice stops everything in every mode.

**Do I need Xcode?** No. The Command Line Tools build and test everything.

**The app says it cannot find its brain.** Reinstall Skyhand from the disk image. From source, run `make app` in the Skyhand folder, then click Retry; `make doctor` explains anything else that is missing.

**Windows or Linux?** Windows 10 and 11 have their own tray app, installed with `SkyhandSetup-<version>.exe`, plus the command line and the browser extension. Linux works in browser mode and with the extension; `skyhand app` there opens the web app in your browser.

## Building the Windows app

`powershell -File packaging\windows\build.ps1` builds `build\windows\dist\Skyhand\` (Skyhand.exe, the tray app, and
skyhand-native-host.exe, the browser helper) with Python 3.13 and PyInstaller, and, when Inno Setup 6 is installed,
the per-user installer `dist\SkyhandSetup-<version>.exe` (Start menu shortcut, optional start at sign-in, uninstaller
that removes everything Skyhand registered). The installed app registers its browser helper itself on first start.
`Skyhand.exe --selftest out.json` checks screen capture, the microphone, the speech engine and the Start menu app list in
that build.

## Building the Mac app

On a Mac with Python 3.13 and the Xcode command line tools: `app/scripts/bundle.sh` builds `app/build/Skyhand.app`,
with the brain inside (no Python needed by users), and `app/build/Skyhand-<version>.dmg`. Set `SKYHAND_SIGN_ID` to sign
with a Developer ID and `SKYHAND_NOTARY_PROFILE` to notarize. The Release workflow (`.github/workflows/release.yml`)
builds the Mac disk image and the Windows installer on every version tag and drafts a release with both.

## Release check

`python evals/run.py google/gemini-3.1-flash-lite` runs Skyhand's prompt against small task pages (a shop, a booking
form, an orders table) in headless Edge and checks what each page actually recorded. Run it after changing the prompt or
the model; any model on OpenRouter can be compared (`model-a,model-b`).

## Third-party

The optional pointer lane talks to [Dexter-1 0.8B](https://huggingface.co/SteelmanLabs/Dexter-1-0.8B) by Steelman Labs, whose model and [server code](https://github.com/Steelman-Labs/dexter) are licensed under Apache 2.0. Neither is bundled; you run the server yourself.
