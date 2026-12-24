<p align="center">
  <a href="https://pumpscoutx.github.io/skyhand/"><img src="docs/media/banner.png" width="100%" alt="Skyhand: say it, Skyhand does it"></a>
</p>

<p align="center">
  <a href="https://github.com/pumpscoutx/skyhand/releases/latest/download/SkyhandSetup.exe"><img alt="Download for Windows" src="https://img.shields.io/github/v/release/pumpscoutx/skyhand?label=download&color=fb6e1f&style=for-the-badge"></a>
  <img alt="Windows 10 and 11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?style=for-the-badge&logo=windows&logoColor=white">
  <img alt="macOS 14 or later" src="https://img.shields.io/badge/macOS-14%2B-111111?style=for-the-badge&logo=apple&logoColor=white">
  <img alt="Chrome, Edge and Brave" src="https://img.shields.io/badge/Chrome%20%C2%B7%20Edge%20%C2%B7%20Brave-extension-4285F4?style=for-the-badge&logo=googlechrome&logoColor=white">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-2ea44f?style=for-the-badge"></a>
  <a href="https://x.com/naolgr"><img alt="Follow on X" src="https://img.shields.io/badge/follow-%40naolgr-000000?style=for-the-badge&logo=x&logoColor=white"></a>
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
  <a href="#whats-new-in-038"><b>What's new</b></a> ·
  <a href="#connect-a-model"><b>Connect a model</b></a> ·
  <a href="#how-fast-is-it"><b>Speed</b></a> ·
  <a href="#under-the-hood"><b>Under the hood</b></a> ·
  <a href="#privacy-and-control"><b>Privacy</b></a> ·
  <a href="docs/guide.md"><b>Guide</b></a> ·
  <a href="#contributing-and-releases"><b>Contribute</b></a>
</p>

# Your computer, by voice or text

**Skyhand watches your screen, clicks and types like a person, and finishes the job while you get on with yours.**
Just say **"Hey Sky"** and what you want, the way you would ask a colleague: *"Hey Sky, work out 15% of 2,340"*,
*"Hey Sky, book the cheapest nonstop flight to Lisbon for two, window seats"*, *"Hey Sky, buy the cheapest headphones
with express delivery"*. Skyhand starts while you are still talking, checks every step against the screen, and tells you when
it's really done.

> [!NOTE]
> **New in 0.3.8:** finished work is recognised as finished, downloads are noticed at the first click, and a shaky
> internet connection no longer ends a request. [All changes ↓](#whats-new-in-038)

## See it work

<p align="center">
  <img src="docs/media/demo.gif" width="100%" alt="Skyhand opens directions to JFK in Google Maps, finds an article on Wikipedia, and finishes a chess game">
</p>
<p align="center"><sub>Real runs on a Windows PC, in real time: Google Maps in 7.5 s (12 s the first time), Wikipedia in 8.7 s, and the
end of a chess game won in 42.2 s. <a href="docs/media/demo.mp4"><b>Watch the MP4</b></a> ·
<a href="https://pumpscoutx.github.io/skyhand/#demo"><b>All clips</b></a></sub></p>

## Download

| Platform | Get it | First launch |
|---|---|---|
| **Windows 10 / 11** (x64) | [**SkyhandSetup.exe**](https://github.com/pumpscoutx/skyhand/releases/latest/download/SkyhandSetup.exe) | Per-user install, no admin prompt. Puts Skyhand on your desktop and starts listening for "Hey Sky". |
| **macOS 14+** (Apple silicon) | Coming soon | Drag to Applications, then allow Screen Recording and Accessibility. |
| **Chrome · Edge · Brave** | From the app: Settings → Browser → **Set up** ([other ways](extension/README.md#install)) | Click the Skyhand icon for the listening pill, or press <kbd>Alt</kbd>+<kbd>K</kbd>. |

> [!TIP]
> Skyhand is free; the model is yours. Paste a [Gemini key](https://aistudio.google.com/apikey) (fastest, has a free
> tier), or connect the **Claude** or **ChatGPT** plan you already pay for. [How to connect ↓](#connect-a-model)
> Once installed, Skyhand keeps itself up to date: new versions download in the background, are checked against
> their published SHA-256, and install the next time it starts.

<p align="center">
  <a href="https://pumpscoutx.github.io/skyhand/media/chess.mp4"><img src="site/media/chess.jpg" width="100%" alt="The end of a chess game Skyhand won as White, 39 moves in 42.2 seconds"></a>
</p>
<p align="center"><sub>A whole game in real time: 39 moves, checkmate in 42.2 s, against Stockfish set to 2800 Elo on our own
<a href="evals/arena">test board</a>. <a href="https://pumpscoutx.github.io/skyhand/media/chess.mp4"><b>Watch the clip</b></a></sub></p>

## What's new in 0.3.8

| | |
|---|---|
| **Done means done** | The finish check turned down long requests that were carried out correctly, and forms whose page confirmed them. It now goes through the request detail by detail, and when something really is missing it says what. |
| **Downloads noticed at once** | A page often shows nothing when a download starts, so Sky clicked the link again and again. It now looks for the new file. |
| **"Search this site" stays on the site** | It could end up on a web search instead. It now uses the search on the page in front, without reloading it. |
| **Shaky internet** | A connection that hangs is tried again right away, a model that doesn't answer is asked again, and the message says so in plain words. |

<a id="whats-new-in-037"></a>
<details>
<summary><b>What came in 0.3.7</b></summary>

| | |
|---|---|
| **Connect in one step** | A new Skyhand opens on three choices: a Gemini key, your Claude plan, your ChatGPT plan. The rest is one click away. |
| **Every Gemini key works** | Google AI Studio gives out keys that look different from the old ones. Skyhand used to turn the new ones away; now it simply tries them. |
| **A plan is enough** | Without a Gemini key, your Claude or ChatGPT plan now drives the same live tools: it reads pages by name, checks its work, and can play games with an engine. It takes a few seconds longer per step than the live Gemini model. |
| **Opens a page and works on it in one go** | Opening an address and then clicking or typing in the same step failed every time, whichever model was connected. Fixed. |

</details>

<a id="whats-new-in-036"></a>
<details>
<summary><b>What came in 0.3.6</b></summary>

| | |
|---|---|
| **Chess on real sites** | Most chess sites only draw their board, with no names on the squares. Sky finds the 8 x 8 board in the picture, learns at the first move how that site draws its pieces and squares, and matches every look against the moves the rules allow. The moves come from Stockfish running on your computer; Sky reads, clicks, promotes, and stops at the end. Checked in full games on 8 different boards, as White and as Black, and on a real site against its computer opponent. A drawn game has to be followed from its first move, and one that was interrupted is taken up again. |
| **Only against the computer** | A solver's moves against another person are cheating and get accounts banned. When Sky sees that the opponent is a person, it says so and offers a game against the computer. |
| **Never plays on a guess** | A position that any square in view speaks against isn't accepted: Sky looks again, and if nothing fits it stops and says it lost track. |
| **Fixes what is in the way** | When a small window cuts the board off, Sky enlarges the window and looks again. When something comes up over the board, it reads that first and never clicks through it. |
| **Only the window in front** | A small window is read by itself, not together with the bigger one of the same app behind it. |
| **Finishes sooner, claims less** | The finish check knows which steps already worked, so it confirms on the first look more often. A "Done" that the check turned down is no longer shown. |
| **Typing tests** | Text drawn letter by letter is read as whole words, so a passage is typed in full. |
| **No silent waiting** | A call for a second opinion that hangs is given up after 25 seconds, and a step that takes long says it is still running. |
| **Any browser window** | When the page in front belongs to another profile or an app window, Sky reads it through Windows instead of relying on the extension's answer about a different tab. |

</details>

<details>
<summary><b>What came in 0.3.5</b></summary>

| | |
|---|---|
| **Learns, then plays at full speed** | On a game or tool it hasn't seen, Sky reads the rules on screen first and never guesses. Then it clicks everything one look shows in a single pass: on a memory test of numbered boxes it cleared the 19-box level in 0.64 s, about 20 ms a click, with no mistakes over 90 seconds. Asked to keep going, it doesn't stop at the first "done". |
| **A thinker for hard decisions** | The live model sees and acts in a blink; for a move, a choice or the right wording it asks a stronger model (Claude through your plan by default) and gets one short answer in a few seconds. |
| **Real engines for known games** | Where a proven program exists, it plays instead of a model. Chess: Sky reads the board from the page, Stockfish picks each move in 0.1 s, Sky clicks it and waits for the reply, and stops the moment the game ends. It won four of four games against the local test page's computer, the fastest in 48 s. Every move is checked, and a refused one is said plainly. |
| **Talks like a person** | Follow-ups in plain words carry on the task in hand: *"send it to Sam"*, *"no, the other one"*, *"make it bigger"*, *"do that again"*. When Sky ends with a question, your next words are the answer. When a request could mean quite different things, it asks one short question instead of guessing. |
| **A natural voice** | Replies are spoken by Supertonic 3, a small natural voice made on your computer (downloaded once, about 130 MB). The first words come about 0.6 s after the reply, female or male in Settings, and Sky falls back to the Windows voice on a computer too slow for it. |
| **Hears you, not the room** | A neural speech detector (Silero) hears soft speech that a loudness meter misses, and ignores typing, fans and music. While a task runs, a call or a chat beside you doesn't cut in: it takes a clear request or a follow-up on the task. |
| **Undo, memory, "tell me when"** | *"Undo that"* puts back what the last request did, and says what it couldn't. Sky remembers and forgets things on request, in a private file on your PC. *"Tell me when the download finishes"* watches a window or folder, read-only, and speaks once. |
| **Shows you, or does it** | *"Show me how"* points at each step and waits for your own click. Sky can circle, underline, label and point on the screen, and take a screenshot of what it drew. |
| **Muscle memory** | A request it has done before is done again with the steps that worked, without asking the model. File work in a folder runs as one safe command. |
| **Sharper on real pages** | Pages are read by the page itself through the extension. Icons with no name are found by the words beside them or in a close-up, words drawn on screen by Windows' own text recognition, and calendar days by name. A target off screen is scrolled into view first. |
| **A quieter window** | Conversation first: a sidebar that folds away, one composer with the model, Act/Preview and the mic inside it, and all settings in one place. The pill's text box edits like any chat box: select, copy, paste, undo. |

</details>

<details>
<summary><b>What came in 0.3</b></summary>

| | |
|---|---|
| **Reads the screen by name** | Every step on Windows now carries the window's controls through UI Automation: type, name, value and place. Asked "how many folders are on my desktop", it counts them from the list instead of squinting at a 1280-pixel screenshot, and it can `press #12` instead of guessing pixels. In the browser it reads the page's visible text, so a typing test is typed word for word. |
| **Keep talking while it works** | Say or type more while Skyhand is busy (*"…and play the first one"*): your words join the running task and the plan changes at once. No more "already working, stop it first". |
| **Knows when you're not talking to it** | Talking to someone beside you, a phone call, reading aloud, or *"look, it's opening YouTube"* is ignored, and more strictly while a task runs. |
| **Faster, and never off-task** | Fewer wasted turns, real key presses for typing, done noticed in the same reply as the last step, and it never picks an old request back up. |
| **Type in the pill** | Click the pill to type a request (<kbd>Enter</kbd> sends); click its logo for the full window. |
| **Updates itself** | Verified background updates, an extension that updates with the app, and a cleaner Ask screen. |

</details>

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
<td width="50%"><img src="docs/media/cursor-card.png" alt="Skyhand opening directions in Google Maps, with its own pointer and the widget showing the step"></td>
</tr>
<tr>
<td align="center"><sub>Opening Skyhand starts listening. One line shows your words, then what it's doing, then the result.</sub></td>
<td align="center"><sub>Opening directions in Google Maps. The widget always shows what Skyhand is doing, with Stop.</sub></td>
</tr>
</table>

## Connect a model

<img src="docs/media/settings.png" width="340" align="right" alt="The first screen: Google Gemini, Claude plan or ChatGPT plan">

The first time Skyhand opens, it asks which model to use. Once, about a minute.

**With a Gemini key (fastest).** Click **Google Gemini** → **Get a key**, copy the key from Google AI Studio, paste it,
press **Use this model**. A live model then watches your screen while it works. There is a free tier; on it, Google may
use what you send to improve its products.

**With a plan you already pay for.** Click **Claude plan** or **ChatGPT plan** → **Connect**. Skyhand installs the maker's
official app if it's missing (`claude` from Anthropic, `codex` from OpenAI) and opens that app's own sign-in page. Your
sign-in stays with that app: Skyhand never sees, stores or forwards it.

| You have | Connect with |
|---|---|
| Nothing yet | **Google Gemini**: get a key, paste it |
| Claude Pro or Max | **Claude plan** |
| ChatGPT Plus or Pro | **ChatGPT plan** |
| An OpenRouter account | **Sign in**: hundreds of models |
| An OpenAI or Anthropic key | **Paste it** |
| A GPU | **Ollama** or **LM Studio**: private, no key, for simpler tasks |

<br clear="right">

<details>
<summary><b>Why not my Gemini subscription?</b></summary>

Google doesn't allow other apps to use Gemini subscriptions (Google AI Pro or Ultra), so Skyhand doesn't offer it.
Use a Gemini API key from Google AI Studio instead: it has a free tier.
</details>

## How fast is it?

<p align="center"><img src="docs/media/speed.svg" width="100%" alt="Google Maps directions 7.5 s, Wikipedia 8.7 s, a whole chess game 42.2 s"></p>

| Asked for | Where | Time |
|---|---|---|
| "Show me driving directions from Times Square to JFK Airport" | Google Maps | 7.5 s (about 12 s the first time) |
| "Look up Ada Lovelace, then open the article on the machine she wrote programs for" | Wikipedia | 8.7 s |
| "Play this test and get as far as you can" | Human Benchmark, chimp test | 10 levels, 85 of 85 squares right, 81 s; 13 squares in 3.2 s |
| A whole chess game against Stockfish set to 2800 Elo | our own [test board](evals/arena) | 39 moves, checkmate in 42.2 s |
| A whole chess game against the site's 300-rated computer | chess.com | 19 to 26 moves, 50 to 63 s |

<details>
<summary><b>How these numbers are measured</b></summary>

- **Single filmed runs, not averages**, with a Gemini key on one Windows PC, from the request to the result on screen.
  Your network and the site decide part of it. The clips are on [the site](https://pumpscoutx.github.io/skyhand/#demo).
- **The Maps time is a repeat.** A request Sky has done before is done again without asking the model.
- **Chess moves come from Stockfish** running on your computer. Sky reads the board, clicks the moves and stops at the end.
- **Try it yourself:** `python evals/run.py <model>` runs Skyhand's real prompt on small task pages that record what was
  submitted, so a run only passes if the order or booking is exactly right.
</details>

## Under the hood

Skyhand is a closed loop: **see → decide → act → check**, tuned so that each part starts before the previous one has
finished.

| Stage | What happens | Why it's fast |
|---|---|---|
| **See** | Only changed frames are kept (a change gate on a ring buffer). Each turn pairs the screenshot with a numbered element table: UI Automation on Windows, the DOM and visible text in the browser, Accessibility on the Mac. | The model reads names instead of pixels, so it needs fewer looks. |
| **Decide** | One planner model writes plain command lines (`press #12`, `type "…"`, `press ctrl+s`). Quick yes/no questions (is the request complete? is this step done? did the screen change under the plan?) go to a separate decision model. | Commands stream: each line runs the moment it is complete. |
| **Act** | A safety gate checks every command (right window in front? allowed? kill switch?), then real mouse and keyboard input, or DevTools input inside a browser tab. | No round trip per click. |
| **Check** | "Done" is judged on a fresh screenshot by a second model before Skyhand says it's done. | Checked in the background while the next step runs. |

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
| "Hey Sky", opens listening, spoken replies (natural on-device voice) | ✓ | soon | — |
| Reads a game first, then plays it; engines for known games | ✓ | — | ✓ |
| Keys only go where it looked | ✓ | soon | per tab |
| Works without moving your pointer | — | ✓ (Background mode) | ✓ |
| Claude and ChatGPT plans | ✓ | ✓ | ✓ |
| Reads controls by name (element table) | ✓ UI Automation | ✓ Accessibility | ✓ DOM and page text |
| Add to a running task by voice or text | ✓ | — | ✓ |
| Updates itself | ✓ | soon | with the app |
| MCP server for other agents | ✓ | ✓ | — |

## Privacy and control

- **What leaves your computer:** screenshots, the words of your request and, in the browser, the text visible on the
  page (up to 2,000 characters a turn, so Skyhand reads words instead of guessing them from pixels), sent only to the
  model you connected.
  With the on-device speech the apps include, your voice itself stays on the computer, and so does Sky's: its
  spoken voice and the speech detector run on your computer too.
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

**Do I need an API key?** Not with a Claude or ChatGPT plan. A Gemini key is the fastest way, and has a free tier.

**Will it take over my mouse?** On Windows it uses the real mouse and keyboard, like a person, and pauses the moment
you touch them. The Mac app can also work inside an app without moving your pointer.

**Can it use websites I'm signed in to?** Yes, through the browser extension, in your own tabs.

**What about CAPTCHAs and "are you human?" checks?** Skyhand stops and hands control to you.

**Which languages can I speak?** The on-device speech model is English today. Typed requests work in any language
the model understands.

**What does Sky download after installing?** Once each, only when first needed: the speech model (57 MB) and the
speech detector (2 MB) when you first use voice, Sky's voice (about 130 MB) the first time it speaks, and the
chess engine (about 80 MB) the first time it plays chess. Each comes from its project's own releases, with its
license beside it ([notices](THIRD_PARTY_NOTICES.md)).
</details>

## Contributing and releases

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
| A release | push a `v*` tag | draft release with checksums ([workflow](.github/workflows/release.yml)) |
| Release check | `python evals/run.py <model>` | pass or fail per task, with timings |

Command line, browser mode, the MCP server, every model option and the command grammar are in the
[guide](docs/guide.md). Design rules: [DESIGN.md](DESIGN.md). Contributing: [CONTRIBUTING.md](CONTRIBUTING.md).

**From pull request to everyone's computer.** Pull requests run the full test suite in CI. A maintainer tags a
version; the release workflow builds and tests the Windows installer, the Mac disk image and the extension, and
drafts a release with `SHA256SUMS.txt`. When the draft is published, every installed copy downloads it in the
background, verifies the checksum and updates itself at its next start. Building a fork? Point its updater at your
own releases with `SKYHAND_UPDATE_REPO=you/your-repo`.

## Roadmap

- [x] Windows app with installer, listening widget and spoken replies
- [x] Mac app with the brain bundled inside
- [x] Claude and ChatGPT plans
- [x] "Hey Sky" wake phrase, recognised on device
- [ ] Mac download
- [ ] Skyhand subscription, models included
- [x] Automatic, verified updates
- [x] Element tables on Windows (UI Automation)
- [x] Natural on-device voice; engines for known games; a thinker for hard decisions
- [x] Boards drawn as pictures with no square names, for the engines
- [ ] Signed and notarized downloads
- [ ] The extension on the Chrome Web Store
- [ ] Listening widget and window checks on the Mac

## Contact

Questions, ideas or a demo you want to share: **[@naolgr on X](https://x.com/naolgr)**. Bugs and feature requests:
[open an issue](https://github.com/pumpscoutx/skyhand/issues). Security reports: [SECURITY.md](SECURITY.md).

## License

Skyhand is open source under the [MIT License](LICENSE). It builds on open-source components listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

<p align="center">
  <img src="brand/icon-clear-64.png" width="32" alt=""><br>
  <sub><a href="https://pumpscoutx.github.io/skyhand/">Download</a> · <a href="docs/guide.md">Guide</a> · <a href="https://x.com/naolgr">X</a> · <a href="SECURITY.md">Security</a> · <a href="LICENSE">MIT License</a></sub>
</p>
