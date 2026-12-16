<p align="center">
  <a href="https://pumpscoutx.github.io/skyhand-app/"><img src="docs/media/banner.png" width="100%" alt="Skyhand: say it, Skyhand does it"></a>
</p>

<p align="center">
  <a href="https://github.com/pumpscoutx/skyhand-app/releases/latest/download/SkyhandSetup.exe"><img alt="Download for Windows" src="https://img.shields.io/badge/download-0.2.1-fb6e1f?style=for-the-badge"></a>
  <img alt="Windows 10 and 11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?style=for-the-badge&logo=windows&logoColor=white">
  <img alt="macOS 14 or later" src="https://img.shields.io/badge/macOS-14%2B-111111?style=for-the-badge&logo=apple&logoColor=white">
  <img alt="Chrome, Edge and Brave" src="https://img.shields.io/badge/Chrome%20%C2%B7%20Edge%20%C2%B7%20Brave-extension-4285F4?style=for-the-badge&logo=googlechrome&logoColor=white">
</p>

<p align="center">
  <a href="docs/languages/es.md">Español</a> ·
  <a href="docs/languages/fr.md">Français</a> ·
  <a href="docs/languages/de.md">Deutsch</a> ·
  <a href="docs/languages/pt-BR.md">Português</a> ·
  <a href="docs/languages/it.md">Italiano</a> ·
  <a href="docs/languages/ru.md">Русский</a> ·
  <a href="docs/languages/tr.md">Türkçe</a> ·
  <a href="docs/languages/ar.md">العربية</a> ·
  <a href="docs/languages/hi.md">हिन्दी</a> ·
  <a href="docs/languages/zh-CN.md">简体中文</a> ·
  <a href="docs/languages/ja.md">日本語</a> ·
  <a href="docs/languages/ko.md">한국어</a> ·
  <a href="docs/languages/README.md"><b>All 20 languages →</b></a>
</p>

<p align="center">
  <a href="#see-it-work"><b>Demo</b></a> ·
  <a href="#download"><b>Download</b></a> ·
  <a href="#use-the-plan-you-already-pay-for"><b>Use your plan</b></a> ·
  <a href="#how-fast-is-it"><b>Speed</b></a> ·
  <a href="#how-it-works"><b>How it works</b></a> ·
  <a href="#privacy-and-control"><b>Privacy</b></a> ·
  <a href="docs/guide.md"><b>Guide</b></a> ·
  <a href="#for-developers"><b>Build</b></a>
</p>

# Your computer, by voice or text

**Skyhand watches your screen, clicks and types like a person, and finishes the job while you get on with yours.**
Just say **"Hey Sky"** and what you want, the way you would ask a colleague: *"Hey Sky, book a table for four on
Friday at 7:30"*, *"Hey Sky, buy the cheapest headphones with express delivery"*, *"Hey Sky, draw a house in
Excalidraw"*. Skyhand starts while you are still talking, checks every step against the screen, and tells you when
it's really done.

## See it work

<p align="center">
  <img src="docs/media/demo.gif" width="100%" alt="Skyhand checking out in a shop, booking a table and drawing a house in Excalidraw, in real time">
</p>
<p align="center"><sub>Real recordings on Windows, in real time and cut to the action. The orange pointer is Skyhand's.
<a href="docs/media/demo.mp4">Download the MP4</a></sub></p>

## Download

| Platform | Get it | First launch |
|---|---|---|
| **Windows 10 / 11** (x64) | [**SkyhandSetup.exe**](https://github.com/pumpscoutx/skyhand-app/releases/latest/download/SkyhandSetup.exe) | Per-user install, no admin prompt. Puts Skyhand on your desktop and starts listening for "Hey Sky". |
| **macOS 14+** (Apple silicon) | Coming soon | Drag to Applications, then allow Screen Recording and Accessibility. |
| **Chrome · Edge · Brave** | Installs with the app | Press <kbd>Alt</kbd>+<kbd>K</kbd> on any page. |

> [!TIP]
> No API key needed. Connect the **Claude** or **ChatGPT** plan you already pay for, in one click.

## What makes it different

<table>
<tr>
<td width="50%" valign="top">

**Just say "Hey Sky"**<br>
Skyhand listens for its name on your computer: nothing you say before "Hey Sky" is sent anywhere or shown. It
starts as soon as your request is clear, while you're still talking.

</td>
<td width="50%" valign="top">

**Acts while the model is still writing**<br>
The model writes one command per line, and each line runs the moment it's complete. The first click happens while
the second is still being written.

</td>
</tr>
<tr>
<td valign="top">

**Checks its own work**<br>
"Done" is confirmed against a fresh screenshot by a second model. A result the screen doesn't show is reported as
not confirmed, never as done.

</td>
<td valign="top">

**Fills forms like a power user**<br>
Tab between fields, type the first letters of a dropdown option, Space for checkboxes: fast, and it never misses a
dropdown.

</td>
</tr>
<tr>
<td valign="top">

**Keys only go where it looked**<br>
On Windows, every screenshot records which window was in front. If something else jumps in front, the keystroke is
refused and Skyhand looks again.

</td>
<td valign="top">

**Survives a bad connection**<br>
A reply that drops before its first word is asked for again; one that drops part way keeps the commands already
written and carries on from the screen.

</td>
</tr>
</table>

<table>
<tr>
<td width="50%"><img src="docs/media/widget.png" alt="The listening widget: listening, hearing your words, working, done"></td>
<td width="50%"><img src="docs/media/cursor-card.png" alt="Skyhand's pointer clicking, with the progress card and Stop button"></td>
</tr>
<tr>
<td align="center"><sub>Opening Skyhand starts listening. One line shows your words, then what it's doing, then the result.</sub></td>
<td align="center"><sub>Skyhand's own pointer shows every click. The card shows each step, a timer and Stop.</sub></td>
</tr>
</table>

## Use the plan you already pay for

<img src="docs/media/settings.png" width="340" align="right" alt="Settings: Claude plan in use, Connect your ChatGPT plan">

Settings → Model → **Claude plan** or **ChatGPT plan** → **Connect**.

Skyhand installs the maker's official app if it's missing (`claude` from Anthropic, `codex` from OpenAI) and opens
that app's own sign-in page in your browser. Your sign-in stays with the official app: Skyhand never sees, stores or
forwards it.

Every task gets the same prompt and the same screenshots whichever model runs it, so tasks behave the same on your
plan.

| You have | Connect with |
|---|---|
| Claude Pro or Max | **Claude plan** |
| ChatGPT Plus or Pro | **ChatGPT plan** |
| An OpenRouter account | **Sign in**: hundreds of models |
| An OpenAI, Anthropic or Gemini key | **Paste it** (Gemini has a free tier) |
| A GPU | **Ollama** or **LM Studio**: private, no key |

<br clear="right">

<details>
<summary><b>Why not my Gemini subscription?</b></summary>

Google doesn't allow other apps to use Gemini subscriptions (Google AI Pro or Ultra), so Skyhand doesn't offer it.
Use a free Gemini API key from Google AI Studio instead.
</details>

## How fast is it?

<p align="center"><img src="docs/media/speed.svg" width="100%" alt="Median time from request to finished task: 2.3 s, 3.2 s and 5.9 s"></p>

| Task (live, on the real desktop) | Result | Time |
|---|---|---|
| "What's 15% of 2,340" in Calculator | 351 | 6 s |
| "Buy the cheapest headphones with express delivery…" | correct order, single submit | 7.4 s |
| "Book a table for 4 on Friday at 7:30, window seat…" | every field right | 4–19 s, depending on the network |

<details>
<summary><b>How these numbers are measured</b></summary>

- **Release check** (`evals/run.py`): Skyhand's real prompt and real screenshots of small task pages. Each reply is
  executed in headless Edge, and the page itself records what was submitted, so a run only passes if the order or
  booking is exactly right.
- **Model choice:** seven vision models were compared on the same check. Gemini 3.1 Flash Lite was both the fastest
  and the most accurate; a Claude Pro plan passes the same check too.
- **Live tasks:** timed from the request to Skyhand's final step on a real Windows desktop.
</details>

## How it works

```mermaid
flowchart LR
    V["Your voice<br/>recognised on device"] --> D
    S["Your screen<br/>only changed frames"] --> P
    D{"Complete request?<br/>Step really done?"} --> P
    P["Planner model<br/>one command per line"] -->|"each line as it arrives"| G
    G["Checks<br/>right window? allowed?"] --> E["Mouse and keyboard"]
    E --> C["Your computer"]
    C -->|"fresh screenshot"| S
    U["You: Esc twice,<br/>mouse or keyboard"] -.->|"pause or stop"| E
```

| | Windows | macOS | Browser extension |
|---|:---:|:---:|:---:|
| Voice, recognised on device | ✓ | ✓ | ✓ (through the app) |
| "Hey Sky", opens listening, spoken replies | ✓ | soon | — |
| Keys only go where it looked | ✓ | soon | per tab |
| Works without moving your pointer | — | ✓ (Background mode) | ✓ |
| Claude and ChatGPT plans | ✓ | ✓ | ✓ |
| MCP server for other agents | ✓ | ✓ | — |

## Privacy and control

- **What leaves your computer:** screenshots and the words of your request, sent only to the model you connected.
  With the on-device speech the apps include, your voice itself stays on the computer.
- **"Hey Sky" is checked on your computer.** Until you say it, nothing you say leaves the computer or appears on
  screen. Settings → Wake on "Hey Sky" turns it off.
- **No telemetry.** Timing logs stay on your computer.
- **You stay in charge:** press <kbd>Esc</kbd> twice to stop at any time. On Windows, touching the mouse or keyboard
  pauses it.
- **No approval prompts by default**, for speed. Settings → Ask before risky steps adds confirmation for sending,
  deleting and buying.
- **Limits that always hold:** destructive shell commands are refused, and Skyhand never goes to another site or app on
  its own to buy, book or send.
- **Keys** live in Windows Credential Manager or the macOS Keychain, never in files or logs.

Report vulnerabilities privately: [SECURITY.md](SECURITY.md).

<details>
<summary><b>FAQ</b></summary>

**Do I need an API key?** No. Connect your Claude or ChatGPT plan, sign in with OpenRouter, or run a local model.

**Will it take over my mouse?** On Windows it uses the real mouse and keyboard, like a person, and pauses the moment
you touch them. The Mac app can also work inside an app without moving your pointer.

**Can it use websites I'm signed in to?** Yes, through the browser extension, in your own tabs.

**What about CAPTCHAs and "are you human?" checks?** Skyhand stops and hands control to you.

**Which languages can I speak?** The on-device speech model is English today. Typed requests work in any language
the model understands.
</details>

## For developers

```bash
git clone https://github.com/pumpscoutx/skyhand && cd skyhand
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev,voice]"
skyhand doctor                                    # what's missing, in plain words
skyhand run --text "open the calculator"          # dry run: plans every step, clicks nothing
pytest                                            # offline: no network, no real input
```

| Build | Command | Output |
|---|---|---|
| Windows installer | `powershell -File packaging\windows\build.ps1` | `dist\SkyhandSetup-<version>.exe` |
| Mac app and disk image | `app/scripts/bundle.sh` (on a Mac) | `app/build/Skyhand-<version>.dmg` |
| Both, signed | push a `v*` tag | draft release ([workflow](.github/workflows/release.yml)) |
| Release check | `python evals/run.py <model>` | pass or fail per task, with timings |

Command line, browser mode, the MCP server, every model option and the command grammar are in the
[guide](docs/guide.md). Design rules: [DESIGN.md](DESIGN.md). Contributing: [CONTRIBUTING.md](CONTRIBUTING.md).

## Roadmap

- [x] Windows app with installer, listening widget and spoken replies
- [x] Mac app with the brain bundled inside
- [x] Claude and ChatGPT plans
- [x] "Hey Sky" wake phrase, recognised on device
- [ ] Mac download
- [ ] Skyhand subscription, models included
- [ ] Signed and notarized downloads
- [ ] The extension on the Chrome Web Store
- [ ] Listening widget and window checks on the Mac

<p align="center">
  <img src="brand/icon-64.png" width="32" alt=""><br>
  <sub><a href="https://pumpscoutx.github.io/skyhand-app/">Download</a> · <a href="docs/guide.md">Guide</a> · <a href="SECURITY.md">Security</a></sub>
</p>
