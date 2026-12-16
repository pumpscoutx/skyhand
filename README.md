<p align="center">
  <img src="brand/icon-256.png" width="112" height="112" alt="Skyhand">
</p>

<h1 align="center">Skyhand</h1>

<p align="center"><b>Say it. Skyhand does it.</b><br>
A voice and screen assistant that uses your computer for you, on Windows, macOS and in your browser.</p>

<p align="center">
  <a href="https://getskyhand.com"><b>Website</b></a> ·
  <a href="https://getskyhand.com/download"><b>Download</b></a> ·
  <a href="docs/guide.md"><b>Guide</b></a> ·
  <a href="SECURITY.md"><b>Security</b></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows&logoColor=white" alt="Windows 10 and 11">
  <img src="https://img.shields.io/badge/macOS-14%2B-111111?logo=apple&logoColor=white" alt="macOS 14 or later">
  <img src="https://img.shields.io/badge/Chrome%20%C2%B7%20Edge%20%C2%B7%20Brave-extension-4285F4?logo=googlechrome&logoColor=white" alt="Browser extension">
  <img src="https://img.shields.io/badge/version-0.2.0-fb6e1f" alt="Version 0.2.0">
</p>

---

Open Skyhand and say what you want: *"open Excalidraw and draw a cat"*, *"book a table for four on Friday at
7:30"*, *"what's 15% of 2,340"*. Skyhand watches the screen, clicks and types like a person, and tells you when it's
done. It starts working while you're still talking.

## Download

| | |
|---|---|
| **Windows 10 / 11** | [SkyhandSetup.exe](https://getskyhand.com/download): per-user install, no admin prompt |
| **macOS 14+** | [Skyhand.dmg](https://getskyhand.com/download): drag to Applications (Apple silicon) |
| **Chrome, Edge, Brave** | The Skyhand extension works in your own tabs and sign-ins (installs alongside the app) |

Open Skyhand, connect a model once (your Claude or ChatGPT plan works), and talk.

## Why Skyhand

- **Fast.** Commands run while the model is still writing. A spoken request starts before you finish the sentence,
  and apps open before the model is even asked.
- **Does what you said.** Every step works from a fresh screenshot, and "Done" is confirmed on screen by a second
  model: a result it can't see is never reported as done. On Windows, keys and clicks only go to the window Skyhand
  looked at.
- **Your plan, your model.** Use the Claude or ChatGPT plan you already pay for, sign in with OpenRouter, paste an API
  key, or run a model on your own computer.
- **Hands-free.** Speech is recognised on your device. On Windows, opening Skyhand starts listening and replies to
  spoken requests are spoken back.
- **You stay in charge.** Press Esc twice and Skyhand stops, any time. On Windows, touching the mouse or keyboard
  pauses it.
- **Everywhere you work.** The same Skyhand on Windows, Mac and in the browser, with one Settings screen.

## Measured speed

Real tasks on test pages. Skyhand's own release check (`evals/`) records what each page actually received.

| Task | Result | Time |
|---|---|---|
| "What's 15% of 2340" in Calculator | 351 | 6 s |
| Order a product, fill in name, email and shipping | correct order | 3.6 s |
| Book a table: name, guests, day, time, seat and notes | every field right | 4–12 s |
| Mark the right order as shipped in a table | correct row | 1.5 s |
| Draw a cat in Excalidraw | a recognisable cat | 14 s |

Planner: Gemini 3.1 Flash Lite on OpenRouter (fastest of seven models compared). On a Claude Pro plan the same checks
pass 3/3.

## Connect a model

| Choice | How |
|---|---|
| **Claude plan** (Pro, Max) | Connect: Skyhand opens Claude's official sign-in. Your sign-in stays with Claude's app. |
| **ChatGPT plan** (Plus, Pro) | Connect: Skyhand opens OpenAI's official Codex sign-in. Your sign-in stays with Codex. |
| **OpenRouter** | Sign in with your account: hundreds of models, pay as you go. |
| **OpenAI, Anthropic, Gemini** | Paste an API key. Gemini has a free tier. |
| **Ollama, LM Studio** | A model on your own computer: private, no key. |

Keys go to Windows Credential Manager or the macOS Keychain, never to files or logs. Gemini subscriptions can't be
used by other apps, so Gemini needs an API key. Details: [Connect a model](docs/guide.md#connect-a-model).

## How it works

```mermaid
flowchart LR
    V[Your voice<br/>recognised on device] --> D
    S[Your screen<br/>changed frames only] --> P
    D{Is the request complete?<br/>Is the step done?} --> P
    P[Planner model<br/>one command per line] -->|each line as it arrives| G
    G[Checks<br/>right window? allowed?] --> E[Mouse and keyboard]
    E --> C[Your computer]
    C -->|fresh screenshot| S
    U[You: mouse, keyboard,<br/>Esc twice] -.->|pause or stop| E
```

## Privacy and control

- **What leaves your computer:** screenshots and the words of your request, sent only to the model you connected.
  With the on-device speech the apps include, your voice itself stays on the computer.
- **No telemetry.** Timing logs stay on your computer.
- **No approval prompts by default**, so tasks run at full speed. Turn on Settings → Ask before risky steps to confirm
  sending, deleting and buying.
- **Limits that always hold:** destructive shell commands are refused, and Skyhand never goes to another site or app
  on its own to buy, book or send.
- **Plans stay yours:** Skyhand never sees, stores or forwards your Claude or ChatGPT sign-in.

More in [Safety](docs/guide.md#safety) and [SECURITY.md](SECURITY.md).

## For developers

```bash
git clone https://github.com/pumpscoutx/skyhand && cd skyhand
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev,voice]"
skyhand doctor                                    # what's missing, in plain words
skyhand run --text "open the calculator"          # dry run: plans, clicks nothing
pytest                                            # offline: no network, no real input
```

| Build | Command | Output |
|---|---|---|
| Windows installer | `powershell -File packaging\windows\build.ps1` | `dist\SkyhandSetup-<version>.exe` |
| Mac app and disk image | `app/scripts/bundle.sh` (on a Mac) | `app/build/Skyhand-<version>.dmg` |
| Both, signed | push a `v*` tag | draft release from [Release](.github/workflows/release.yml) |
| Release check | `python evals/run.py <model>` | pass/fail per task, with timings |

The [guide](docs/guide.md) covers the command line, browser mode, the MCP server for other agents, every model
option and the command grammar. Design rules are in [DESIGN.md](DESIGN.md); contribution rules in
[CONTRIBUTING.md](CONTRIBUTING.md).

## Roadmap

- Skyhand subscription: sign up at getskyhand.com and use it, with models included.
- Signed and notarized downloads for Windows and macOS.
- The extension on the Chrome Web Store.
- The listening widget and window checks on the Mac app.

<p align="center"><sub>Skyhand · <a href="https://getskyhand.com">getskyhand.com</a></sub></p>
