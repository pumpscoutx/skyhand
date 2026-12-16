# Skyhand design

Skyhand is an instrument, not a chatbot. It should feel like a precise tool that
acts fast and tells you exactly what it did and how long it took.

## Rules

- **One brand colour.** Orange `#fb6e1f`, from the logo's hand, means one thing:
  *working, or needs you* (running beacon, the step that needs approval, the primary
  action, focus, Skyhand's cursor). Never decoration.
- **Clean by default.** Show one way to do each thing. No explanatory paragraphs on
  the main screen: examples and one line of shortcuts. Settings show the connected
  model in one line; the full list opens on **Change**.
- **Green `#34c77b` means done. Red `#ff4d4d` means failed or stop.** Nothing else is coloured.
- **Flat, with one warm exception.** The popup, desktop window and page overlay stay
  flat: depth comes from hairlines and surface steps. The side panel may use a
  restrained orange glow in two places only: behind the voice waveform, and on the
  focused composer and send button.
- **The panel doesn't introduce itself.** It opens on an empty conversation and the
  composer ("Message Skyhand..."): no welcome headline, no description, no suggested
  prompts, no big logo. The waveform appears only while voice is on. Never
  purple or blue, never sparkles, never more than one glow on screen at a time.
- **Numbers are mono** (`--mono`, tabular figures): timers, per-step times, counts.
  Speed is the product, so every step shows how long it took (`132 ms`, `1.4 s`).
- **Small labels are instrument labels**: 10.5 px mono, uppercase, letter-spaced, muted
  (`MODEL`, `CONNECTION`, `TRY`). Use them for section names only.
- **Running = beacon**, not a spinner: a steady orange light with a ring going out.
- **Write in plain words.** Say what happened and what to do next. No jargon, no raw errors.

## Tokens

| Token | Dark | Light |
|---|---|---|
| `--bg` | `#0a1018` (the logo's navy, deepened) | `#f4f3ef` (warm paper) |
| `--surface` | `#111823` | `#ffffff` |
| `--surface-2` | `#18202c` | `#ecebe6` |
| `--fg` | `#eef0f3` | `#16161a` |
| `--muted` | `#97a0ad` | `#65646c` |
| `--faint` | `#5f6a78` | `#9b9aa0` |
| `--accent` | `#fb6e1f` (brand orange) | same |
| `--accent-2` | `#fdbb5a` (the logo's highlight; sparingly) | same |
| `--accent-ink` | `#1a0b02` (dark ink on orange, like a safety label) | same |

Brand colours measured from the logo: hand `#fb6e1f` (deep `#f95f1f`, highlight
`#fdbb5a`), background navy `#0d151f`.

## The logo

`brand/logo.jpeg` is the master: an orange pointing hand with signal rings on navy.
Every icon is cut from it (`brand/icon-*.png`, `brand/skyhand.ico`,
`brand/skyhand.icns`): the full mark with rings from 48 px up, the hand alone below
that so it still reads at 16 px. Copies live where each surface loads them:
`extension/icons/`, `src/skyhand/desktop/web/` (`mark.png`, `icon.png`,
`skyhand.ico`) and `app/Resources/AppIcon.icns`. When the logo changes, regenerate
from the master and copy them again. An SVG master would be better than the JPEG for
crisp small sizes.

## Skyhand's cursor

An orange pointer with a white outline (it must read on any background), a dark label
pill saying what it is doing, a ripple on click, and a small figure-eight bob while it
thinks. It glides with an ease-out in 160–450 ms. Same shape on Windows
(`Pointer` in `win_shell.py`) and on web pages (`overlay.css`).

## The voice widget (Windows)

Opening Skyhand shows it at the top centre of the screen: the logo (`web/orb.png`, a
round crop of the brand icon, never redrawn) in a soft orange glow, rings that travel
outward with your voice, a spinning arc while working, red only on failure. Below it a
white pill with one line (your newest words, the step, the result) and a black stop
button. It never takes focus and is never in Skyhand's screenshots. Logic:
`desktop/orb.py`; drawing: `Orb` in `desktop/win_shell.py`.

## Where the styles live

- `extension/ui/app.css`: shared tokens and components (settings, models, history,
  step timeline) for the popup, side panel and desktop window. It is copied to
  `src/skyhand/desktop/web/app.css`, and a test checks the two copies match.
- `extension/ui/panel.css` + `panel.js`: the side panel only, a conversation laid out
  for narrow, resizable widths (thread scrolls on its own, composer pinned below,
  content at most 720 px wide, never a horizontal scrollbar). `markdown.js` renders
  replies safely (escaped first, http(s) links only); `waveform.js` draws the voice
  waveform (idle, listening, processing, speaking, error; still when reduced motion
  is on).
- `extension/content/overlay.css`: the on-page cursor, command bar and progress card.
- `src/skyhand/desktop/web/desktop.css`: desktop-only additions.
- `src/skyhand/desktop/win_shell.py`: the native progress card, cursor and tray
  (constants `SURFACE`, `ACCENT`, ...).
- `app/Sources/SkyhandClient/UI/Theme.swift`: the Mac app (`Palette.canopy` is the brand orange).
