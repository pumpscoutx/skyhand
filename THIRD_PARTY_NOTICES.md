# Third-party notices

Skyhand is released under the [MIT License](LICENSE). The Windows and Mac apps also ship the open-source
components below, each under its own license; each project publishes its full license text.

## Bundled with the apps

| Component | Version | License |
|---|---|---|
| Python runtime | 3.13 | PSF-2.0 |
| ONNX Runtime (inside sherpa-onnx) | | MIT |
| PortAudio (inside sounddevice) | | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| attrs | 26.1.0 | MIT |
| certifi | 2026.11.20 | MPL-2.0 |
| cffi | 2.1.1 | MIT-0 |
| click | 8.5.1 | BSD-3-Clause |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause |
| h11 | 0.16.0 | MIT |
| h2 | 4.4.1 | MIT |
| hpack | 4.2.0 | MIT |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpx | 0.29.0 | BSD-3-Clause |
| httpx-sse | 0.4.3 | MIT |
| hyperframe | 6.1.0 | MIT |
| idna | 3.20 | BSD-3-Clause |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| mcp | 1.26.0 | MIT |
| msgpack | 1.2.4 | Apache-2.0 |
| mss | 10.2.0 | MIT |
| pillow | 13.0.0 | MIT-CMU |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic-settings | 2.16.4 | MIT |
| pydantic_core | 2.50.5 | MIT |
| PyJWT | 2.15.1 | MIT |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| python-multipart | 0.0.34 | Apache-2.0 |
| pywin32 | 312 | PSF-2.0 |
| pywin32-ctypes | 0.2.3 | BSD-3-Clause |
| referencing | 0.37.0 | MIT |
| rpds-py | 2026.9.1 | MIT |
| sherpa-onnx-core | 2.0.4 | Apache-2.0 |
| sherpa_onnx | 2.0.4 | Apache-2.0 |
| sounddevice | 0.5.6 | MIT |
| sse-starlette | 3.8.0 | BSD-3-Clause |
| starlette | 1.10.0 | BSD-3-Clause |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| uvicorn | 0.57.0 | BSD-3-Clause |
| websockets | 15.0.1 | BSD-3-Clause |

**Icons:** the desktop window's icons are from Lucide 0.468.0 (<https://lucide.dev>), ISC License, copyright Lucide
Contributors; portions copyright Cole Bemis (Feather, MIT). They are copied as SVG paths into
`src/skyhand/desktop/web/icons.js`.

**Window type and motion:** Geist and Geist Mono (Vercel, SIL Open Font License 1.1) and Instrument Serif (SIL Open
Font License 1.1), with their license files in `src/skyhand/desktop/web/fonts/`. GSAP 3.13 with its Flip and
SplitText plugins (GreenSock, the standard no-charge GSAP license, <https://gsap.com/standard-license>), in
`src/skyhand/desktop/web/vendor/`.

## Downloaded on first use

**On-device speech model:** `sherpa-onnx-streaming-zipformer-en-kroko-2025-08-06`, the Kroko ASR English
community model by Banafo (<https://huggingface.co/Banafo/Kroko-ASR>), distributed through the sherpa-onnx project
(<https://github.com/k2-fsa/sherpa-onnx>). Licensed CC-BY-SA. Skyhand downloads it from the sherpa-onnx releases the
first time you use voice; it is not part of the installer or of this repository.

**Speech detector:** `silero_vad_v5.onnx`, Silero VAD by Silero Team (<https://github.com/snakers4/silero-vad>),
MIT License, fetched from the sherpa-onnx releases with the speech model.

**Sky's voice:** `sherpa-onnx-supertonic-3-tts-int8-2026-05-11`, Supertonic 3 by Supertone Inc.
(<https://github.com/supertone-inc/supertonic>): sample code under the MIT License, model weights under the
OpenRAIL-M License. Downloaded from the sherpa-onnx releases the first time Sky speaks, kept with its license file.

**Test chess board (`evals/arena`, not part of the app):** chess.js (Jeff Hlywa, BSD 2-Clause; license beside it) and
Geist and Geist Mono (Vercel, SIL Open Font License 1.1).

**Chess engine:** Stockfish 19 (<https://stockfishchess.org>), GNU General Public License v3. It runs as a separate
program that Skyhand downloads from Stockfish's official release the first time a chess board is played, with its
license file (`Copying.txt`) beside it; Skyhand talks to it over the UCI text protocol and does not link to it.

## Models you connect

Models from Anthropic, OpenAI, Google, OpenRouter and others are used under your own account and their terms.
Skyhand includes none of their code or weights. The Claude and ChatGPT plan links run the makers' official apps,
installed from the makers themselves.
