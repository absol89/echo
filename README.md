<p align="center"><img src="assets/banner.png" alt="Echo" width="100%"></p>

> **This is a lasting fork** of [deegolol/echo](https://github.com/deegolol/echo) for ParadigmEve. The `eve` branch is what Eve installs, and this
> repository's releases also hold model files that Eve needs. What differs is in [EVE.md](EVE.md). The download below is the original Echo.

<p align="center"><b>Free and open source Skydive alternative for Windows</b><br><a href="https://github.com/deegolol/echo/releases/latest/download/EchoSetup.exe">Download</a> · <a href="https://huggingface.co/deegoo/echo-vision-1">Echo Vision 1 model</a> · <a href="https://x.com/deegolol/status/2134782265939075219">Launch post</a></p>

**Say what you want, and Echo does it on your Windows PC.** It clicks, types and drags in your apps and on websites, sorts your files, fills in forms, and makes Excel, Word and PowerPoint files.

<p align="center"><img src="assets/demo.gif" alt="Echo demo" width="720"></p>

- **Talk or type.** Echo turns your voice into text on your own PC. With an API key, that text and a screenshot go to the AI provider you chose, not the recording.
- **You stay in control.** Keep using your mouse and keyboard while Echo works. Press `Esc` twice and everything stops. It asks before it pays, sends, submits or deletes something, not before harmless things like closing a tab. You can make it ask more in its menu.
- **Two ways to run it.** With an API key (we recommend Claude Haiku 5.5), or fully on your PC with a graphics card of 12 GB or more (free and private, less exact, experimental).
- **Free and open source** (MIT). Echo is built on [Freefall](https://github.com/walidboulanouar/freefall)'s code.

[Install it](#install-windows-11-x64) · [How it compares with Skydive and Freefall](#benchmarks) · [What it costs](#what-it-costs) · [Privacy](#privacy--security)

---

## Install (Windows 11 x64)

1. Download and run **`EchoSetup.exe`** from the [Releases](../../releases) page. One click: it installs per-user into `%LOCALAPPDATA%\Echo` (no administrator rights) and opens Echo.
2. A short animated tour shows the basics while Echo downloads its models in the background. In it you pick the vision model; the one that fits your GPU is already selected:
   - **Best** (12 GB+ VRAM): `Echo Vision 1 Q8_0` (`8.1 GB`, `83.3%` click accuracy) + `mmproj-F16`
   - **Light** (8 to 11 GB VRAM): `Echo Vision 1 IQ4_XS` (`4.2 GB`, `81.9%`) + `mmproj-Q8_0`
   - **NVIDIA**: Vulkan too. llama.cpp's CUDA build is off on this `eve` branch (`ECHO_GPU_BACKEND=cuda` turns it on)
   - **Speech (CPU)**: Parakeet v3 speech recognition. Echo's voice, Supertonic 3, comes with ParadigmEve ([EVE.md](EVE.md))
3. Add the API key for your planner in the tour, or later: right-click the cloud and open **API keys**. If you ask for something before adding one, Echo tells you and opens that field. Keys are encrypted with Windows DPAPI (`%APPDATA%\Echo\keys.dpapi`) and never logged.
4. Click the cloud or press **AltGr+Space** (the right Alt key; **Ctrl+Alt+Space** also works unless another program uses it) and say what you need. (The tour is under **How to use Echo** in the menu too.) While Echo works, **Stop** ends the task.
5. Updates: off on this `eve` branch. See [EVE.md](EVE.md).

### Planners

| Planner | Model | Key |
|---|---|---|
| Claude Haiku 5.5 (default) | `claude-haiku-5-5` | Anthropic |
| GPT-6 Luna | `gpt-6-luna` | OpenAI |
| DeepSeek V4.1 Flash | `deepseek-flash` | DeepSeek |

One key is enough. With an Anthropic and an OpenAI key, GPT-6 Luna answers Echo's small "is this step done?" questions; with only an Anthropic key, Claude Haiku 5.5 does.

#### Without an API key (experimental: free and private, less exact than with an API key)

We recommend Claude Haiku 5.5. If you'd rather keep everything on your PC, Echo can plan with **Qwen4-35B-A3B** instead, an open model by Qwen that Ora Computing made small enough for a normal graphics card. It is less exact than Claude Haiku 5.5, so use it for short, simple jobs, and an API key for anything harder.

- It needs a graphics card with 12 GB or more, and 32 GB of RAM.
- A step takes about 1.5 s on a 16 GB card. On a 12 GB card, part of the model sits in normal RAM and a step takes about 2.8 s. We measured that on a 16 GB card with the same amount moved to RAM, and have not tried a real 12 GB card yet.
- With an API key, Echo's own small vision model (Echo Vision 1) finds the clicks on your card. With Qwen4, one model does everything.
<!-- local-result -->
- On the 65 LiveStage tasks under [Benchmarks](#benchmarks), Echo passed 47 with Qwen4 and 58 with Claude Haiku 5.5. The tasks it passed took 3.6 s (median) and 6.1 s (average), against 4.5 s and 9.2 s.
<!-- /local-result -->
- Nothing you ask is sent to an AI provider: planning, clicking, listening and speaking all run on your PC.
- The download is 24.3 GB, from [Ora Computing on Hugging Face](https://huggingface.co/oracomputing/Qwen4-35B-A3B-Ora-GGUF) (the 2.6-bit version, Apache-2.0), and only if you pick it. NVIDIA cards are not tested yet.

Thinking is set to `low` on every step, because Claude Haiku 5.5 got clearly fewer steps right without it (DeepSeek: always off).

### Hardware & Requirements

| Component | Recommended | Minimum |
|---|---|---|
| **OS** | Windows 11 (64-bit) | Windows 10/11 (64-bit) |
| **GPU (Local Vision)** | 12+ GB Vulkan GPU (`Echo Vision 1 Q8_0`) | 8 GB Vulkan GPU (`IQ4_XS`) or CPU-only UIA mode |
| **RAM** | 16 GB+ | 16 GB |
| **Planner** | Anthropic key (Claude Haiku 5.5) | Anthropic, OpenAI or DeepSeek key, or none with Qwen4 on your PC (experimental, graphics card with 12 GB or more and 32 GB of RAM) |

---

## Highlights

Under the hood, Echo is a small Rust app for Windows (the cloud at the top of the screen and its own pointer) and a Python brain that plans each step. It clicks through Windows UI Automation first, and finds the rest on the screen with a local vision model.

- **UIA-First + Local Vision Grounding**: Resolves **88–96%** of real desktop clicks directly through Windows UI Automation (`~172 ms` average, 0 GPU) and falls back to single-file **Echo Vision 1** running locally on Vulkan (`345 ms` single-pass with Best, `81.9–83.3%` with zoom).
- **Streaming Whole-Task Execution**: Executes safe action batches as tokens arrive from the planner, cutting cloud planner calls by **52%** (`1.69` calls/task average) and reaching **0 planner calls** for instant commands and Experience Replay workflows.
- **Live screen stream, one local model**: Echo Vision 1 also watches the screen as a stream of about one frame a second, to check that an app or page opened cleanly before Echo types into it. The same loaded copy does the clicks and the stream (`~9.5 GB` VRAM for Best, `~5.6 GB` for Light). With Qwen4 on your PC it is not loaded.
- **Files and Office, without clicking**: sorts, renames, zips and searches files, and reads and makes Excel, Word, PowerPoint and PDF files directly, also with charts. The scripts for this run in a closed box: only your own folders, no internet. They can't delete your files, and until you close Echo you can ask it to undo its last file changes.
- **Whole forms and long tasks**: fills in a form by its field names in one go, opens and reads several items of a web list in one step, and looks for missing parts before it says it's done.
- **Creative apps by script**: Blender, Photoshop and After Effects are worked with a script instead of clicking through their menus. The script is checked first: it can only change the scene or document, only use your own folders, and never overwrites your files. After Effects is new and only lightly tested.
- **Ready-made timeline for Premiere Pro and DaVinci Resolve**: Echo puts your clips in order, already cut, in a timeline file that both programs import. New and only lightly tested.
- **Knows popular apps**: shortcuts and tips for more than 30 apps (Office, Google Docs and Sheets, browsers, chat, Spotify, Figma, CapCut and more). Only the ones that fit your request are used. Echo also has built-in facts about 27 apps and Windows tools, like Excel, Word, Photoshop and Paint, that help it plan.
- **Click by name, and warnings**: say "click Export" or "File, then Save As" and Echo clicks straight away when that name is on screen, in any app. When a warning pops up, it reads it, fixes the cause and carries on.
- **Menus, scrolling, switches**: goes through a whole menu path (File > Export > ...) in one step, scrolls pages and lists, and reads what a field holds and whether a switch is on. If a button ignores a click, Echo presses it another way once.
- **Hard Kill Switch**: Press **`Esc` twice** to stop everything. Using your mouse or keyboard does not pause Echo: it puts the pointer back after each click.
- **Text cards**: what Echo says shows in a card on a free part of the screen. Ask it to write something there, then to make it bigger, change its colour or font, or move it. Drag a card or close it with the X; it also leaves by itself, or when the next task starts.
- **Draws on your screen**: "draw a cat", "circle the Save button" or "underline that sentence" draws right on the screen, over whatever is open. It opens Paint only when you say Paint. Point at a drawing and click its X, or say "clear it".
- **Companion Cursor & Top Orb**:
  - Minimal floating top orb with smooth mic-reactive breathing and zero screen-clutter text underneath.
  - Gradient companion cursor with a playful *Thinking* animation, automatic system-cursor hiding while driving, and multi-monitor taskbar/edge clamping.
  - Agent-controlled **on-screen floating note cards** (`note.show` / `note.update` / `note.hide`) for checklists, reminders, and visual callouts.
- **Natural On-Device Voice**: Local CPU speech recognition (**Parakeet v3**) with Adaptive End-of-Turn detection + a local voice (**Supertonic 3**) that reads answers aloud in 31 languages, once its files are installed. **Speak answers** in the menu turns it off.
- **Self-Control Commands**: Say *"hide yourself"*, *"show yourself"* (or *"unhide"*, *"come back"*), *"stop listening"*, *"be quiet"*, *"unmute"*, or *"clear notes"* (English or Spanish) to control Echo directly without touching your active app.
- **Safety Gates Always On**: Sending messages/emails, submitting forms, deleting files, and interacting with password/credential fields are gated behind explicit on-screen confirmation pills and UIA password masking.

---

## Benchmarks

<!-- livestage -->
### 1.0.5 on a public test, next to Skydive, Glide and Freefall

![Web tasks passed on LiveStage: Skydive 97%, Glide 91%, Echo with an API key 89%, Freefall with an API key 77%, Echo with a local model 72%](charts/echo-1.0.5-livestage.png)

[LiveStage](https://github.com/lexmount/livestage) is a public benchmark made by Lexmount, not by us. Its browser part (MiniWoB++) has small tasks on test pages: click the right thing, fill in a form, pick a date, answer a mail. A task counts only when the page itself says it was done fully right, within 65 seconds. We ran half of it, 65 tasks.

| | Passed, of 65 | | Median time | Average time |
| :--- | ---: | ---: | ---: | ---: |
| Skydive, build 1002552 (cloud) | 63 | 96.9% | 5.3 s | 6.3 s |
| Glide, build 6d9938d (closed source, by the makers of LiveStage) | 59 | 90.8% | 4.5 s | 7.7 s |
| **Echo 1.0.5, Claude Haiku 5.5 (API key)** | 58 | 89.2% | 4.5 s | 9.2 s |
| Freefall 9f629e4, GPT-6 Luna (API key) | 50 | 76.9% | 2.7 s | 6.5 s |
| Echo 1.0.5, Qwen4 (fully local, no API key, experimental) | 47 | 72.3% | 3.6 s | 6.1 s |

**Skydive is ahead, by 5 tasks, and Glide by 1.** Echo passed 8 more than Freefall, the other open source project LiveStage has results for.

**Fully local, Echo comes close to Freefall on an API key:** 47 against 50. LiveStage ran Freefall with GPT-6 Luna, a cloud model.

**Echo isn't the quick one here.** Times are for passed tasks only. Echo's median with Claude Haiku 5.5 is 4.5 s, but its average is 9.2 s, worse than Skydive's 6.3 s and Freefall's 6.5 s: a few tasks took Echo very long. The clocks also start at different moments in our test and in LiveStage's, so take the times as a rough guide, not as a ranking.

How to read this:

- **We used these 65 tasks while building Echo.** The first full run passed 45. The other 65 have not been run yet.
- **The Skydive, Glide and Freefall rows are LiveStage's published results** for the same 65 tasks (typed requests), not measured by us.
- **Not the same values.** The pages are the same, but each run fills them with other names and numbers. LiveStage used seed 1, we used seed 10.
- **Different computers.** Echo ran on Windows 11 with the real mouse and keyboard. LiveStage ran Skydive, Glide and Freefall on a Mac, Freefall on a simulated desktop in a browser without a window.
- **Questions were answered yes automatically.** Echo asks before risky steps. On these offline test pages the test said yes by itself (34 of the 65 tasks with Haiku, 38 with Qwen4). In normal use you decide.
- **One extra sentence.** Every request to Echo ended with a line telling it to stay on the test page.
- One page (`ascending-numbers`) is drawn wrong at this zoom: after the first click, the other squares sit outside the box. It counts as a fail for Echo. Freefall failed it too, Skydive passed it.
- One run each, from builds of 22 December. On 23 December the final build passed 58 of 65 again, with Claude Haiku 5.5 set to think longer (`plan_thinking = "high"`; the default is low) and other names and numbers (seed 20). Builds in between, on the default, passed 53 to 61. Qwen4 was not run again on the final build.
- Qwen4 ran on a 16 GB graphics card (RX 7800 XT). On a 12 GB card each step takes longer, so expect longer times than these.

Echo is built on Freefall's code (MIT License).
<!-- /livestage -->

The measurements from here on are our own tests, recorded end-to-end on real **Windows 11** desktop apps (AMD RX 7800 XT 16 GB Vulkan) with independent file/OS/window verification checks.

### Our own 15 tasks: 1.0.5, the first release and Freefall's Windows preview

<img src="charts/echo-1.0.5.png" width="520" alt="Our own 15 tasks: Echo 1.0.0 finished 8, Freefall's Windows preview 1, Echo 1.0.5 finished 14">

This is our own test, not a public one: the same 15 tasks on the same PC, all with Claude Haiku 5.5 only, one run each. The Freefall row covers only its Windows preview. Echo 1.0.5 was a build from earlier that day; its clicking was improved afterwards. Six are longer jobs, like a web shop order up to the last step or a report made from a folder of files.

| | Finished | AI cost of all 15 |
| :--- | ---: | ---: |
| Echo 1.0.5 | 14 | 2.6 cents |
| Echo 1.0.0, the first release | 8 | 5.0 cents |
| Freefall 0.3.0, Windows preview | 1 | 20.3 cents |

The task 1.0.5 missed is the shop order: it put a cable in the cart twice, and asked before removing it, which our test does not answer. It did finish it in earlier runs the same day.

What to keep in mind: we picked the tasks and improved Echo on many of them, so expect less on something completely new. On the 8 short tasks both finished, 1.0.0 was a little faster (33 s against 41 s in all). Freefall's Windows version is a preview: it blocks shortcuts like Ctrl+L, it ran without its recommended helper model, and its Mac app was not tested.

### 1.0.4 against 1.0.3

![Echo 1.0.4 against 1.0.3: average 25 s before, 10 s now](charts/echo-1.0.4.png)

**1.0.4 against 1.0.3**, on the same PC with the same AI models, both starting with nothing learned. The average is over the 7 tasks that 1.0.3 usually finished, taking the middle of three runs: 25 s before, 9.6 s now (62% less time).

| Task | 1.0.3 | 1.0.4 |
| :--- | ---: | ---: |
| Photoshop: new canvas, draw, undo, save | 49 s | 17 s |
| VS Code: write and run a script | 43 s | 11 s |
| Calculator to Notepad, saved | 18 s | 9 s |
| Sort files into folders | 18 s | 4 s |
| Explorer: rename and undo | 20 s | 8 s |
| OBS: read the video settings | 14 s | 15 s |
| Move files | 12 s | 3 s |
| Paint: resize a canvas | failed 3 of 3 | 15 s |
| Blender: red cube | failed 2 of 2 | 7 s |

On these 9 tasks 1.0.4 finished 27 of 27 runs, 1.0.3 finished 20 of 26. These are tasks we worked on while building 1.0.4, so expect less on something completely new. Fixing a failing test in VS Code was not run again on the final build: 1.0.3 and an earlier 1.0.4 build both failed it 2 times out of 3.

### What it costs

Echo itself is free. You pay your own AI provider, and only when a task needs planning. Measured on 15 real desktop and web tasks with Claude Haiku 5.5:

| | |
|---|---|
| All 15 tasks | about 2.6 cents |
| One task, average | about 0.18 cents |
| Cheapest | 0 (instant commands, like opening a folder) |
| Most expensive (a whole web shop order, up to the last step) | about 1 cent |

Listening, speaking and watching the screen run on your PC, so leaving Echo on costs nothing at the provider. Your electricity isn't counted. Counted from the tokens each request used and the provider's prices on 22 December 2026, one run per task.

### It remembers what worked

Echo keeps what it learns on your PC: tasks that worked, and the names of buttons and menus in the apps you use. When you ask for the same thing again, it can reuse that instead of working it out from scratch. The list itself stays on your PC. If you use a cloud model, the few parts that help with your request are sent to it together with the request. With the local model, none of it is sent anywhere.

### Earlier measurements

![Echo benchmarks](charts/echo-benchmarks.png)

Top row: Freefall's own speed benchmark (Freefall's numbers are the ones it publishes) and 16 real desktop tasks against estimated times for a skilled person. Bottom row: every vision model we ran, on the same 72 Windows 11 targets and the same PC, each at its best setting.

### Summary Table

| Metric | Echo Release Result | Notes & Source |
|---|---|---|
| **Core Desktop Suite (16 tasks)** | **16 / 16 (100.0%)**, `100.1 s` total | one round; `3.51×` faster than our estimate for a skilled person (`351.0 s`, estimated, not timed); `1.69` planner calls/task; `96.2%` UIA clicks |
| **Broadened Windows Suite (10 tasks)** | **9 / 10 (90.0%)** | Includes 5 WAA-ported pilot tasks (`5/5`, indicative subset only — not apples-to-apples with the 154-task WAA VM); sole miss is elevated Task Manager (UIPI respected) |
| **Live Voice Suite (9 tasks, Adaptive EOT)** | **8 / 9 (88.9%)**, `1,172 ms` median `end_to_first` | `0` false early cuts; `100%` UIA clicks (`61 ms` avg); `2.68×` faster than the estimated human time on passing tasks |
| **Echo Vision 1 `Q8_0` (72 Win11 targets)** | **83.3% (60/72)** Zoom / **77.8% (56/72)** Single | `8.11 GB` GGUF, `~10.6 GB` VRAM on RX 7800 XT Vulkan; `345 ms` med single-pass, `1,142 ms` med zoom |
| **Echo Vision 1 `Q4_K_M` (72 Win11 targets)** | **80.6% (58/72)** Zoom / **70.8% (51/72)** Single | `4.68 GB` GGUF, `~7.1 GB` VRAM; `220 ms` med single-pass, `825 ms` med zoom |
| **Local voice (Supertonic 3, CPU, 2 threads)** | `2.8–4.1 s` for a sentence of 7 to 8 s, one laptop | Two sentences, English and Swedish, voice `F1`. Echo plays the first sentence while it makes the next |

See [`MODEL-CARD.md`](MODEL-CARD.md) for full **Echo Vision 1** quantization benchmarks, training mix, and dataset license notes.

---

## Build from Source

### Prerequisites
- Python 3.12+
- Rust toolchain (`rustup`, MSVC build tools on Windows)
- Optional: Inno Setup 6 (to build `EchoSetup.exe`)

### 1. Python Brain & Tests
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,voice,local-stt]"
.\.venv\Scripts\python.exe -m pytest
```

### 2. Rust Windows Client & Companion Bar
```powershell
cd clients
cargo test -p freefall-windows --lib
cargo test -p freefall-windows --bin echo
cargo build --release -p freefall-windows
```
Built binaries appear in `clients\target\release\echo.exe` and `clients\target\release\freefall-windows.exe`.

### 3. Build Windows Installer (`EchoSetup.exe`)
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File installer\build_installer.ps1
```

---

## Privacy & Security

- **What Runs Locally**: Speech-to-text (**Parakeet v3**), text-to-speech (**Supertonic 3**), Windows UI Automation inspection, visual click grounding (**Echo Vision 1**), and Experience Replay all run locally on your machine.
- **What Goes to the Cloud**: When a task needs multi-step planning, Echo sends your text/transcribed command, a downscaled screenshot (with password fields masked), and a compact UI element list to the cloud planner you choose (Anthropic, OpenAI or DeepSeek) using your own API key. Instant commands, self-control commands, and cached Experience Replay workflows make **0** cloud calls.
- **Encrypted API Keys**: Keys entered in Echo's menu are encrypted per-user using Windows DPAPI (`%APPDATA%\Echo\keys.dpapi`) and are never logged, printed, or stored in plaintext config files.
- **Credential Protection**: Password fields are automatically masked from UI Automation trees and screen sharing, and on-screen note/action safety gates block phishing or credential-harvesting prompts.
- **No Privilege Escalation**: Echo runs as a standard per-user process and respects Windows UIPI boundaries (elevated system dialogs require manual user action).

---

## Repository Structure

```text
├── src/freefall/          # Python brain: streaming planner, UIA resolver, safety gate, voice & replay
├── clients/               # Rust workspace: Windows UIA/capture/input engine + Echo top orb & companion cursor
├── bridge/                # Local WebSocket bridge, Freefall service manager, local model launcher
├── local-ai/              # Local CPU speech server (Parakeet v3 listens, Supertonic 3 speaks)
├── installer/             # Inno Setup 6 script, DPAPI key store, model list for the first-run download
├── charts/                # Benchmark chart generator and release figures
├── tests/                 # Unit and integration test suite
├── licenses/              # Licence texts of what ships in the installer
├── MODEL-CARD.md          # Echo Vision 1 model card and quantization benchmarks
├── CREDITS.md             # Third-party attributions and license boundary notices
└── LICENSE                # MIT License
```

---

## Credits & License

**Using Echo in your own project?** You're welcome to, also commercially. The MIT License asks one thing: keep the copyright lines and the license text from [`LICENSE`](LICENSE) in your copy, including Echo's. A visible "Based on [Echo](https://github.com/deegolol/echo) by deegolol" in your README is very welcome too.

Echo is licensed under the **MIT License** (see [`LICENSE`](LICENSE)). It builds on **[Freefall](https://github.com/walidboulanouar/freefall)** (`MIT License`) and integrates open-source runtimes and models including **llama.cpp** (MIT), **MiniCPM-o 4.5** (Apache-2.0; **Echo Vision 1**, our fine-tune of it, is Apache-2.0 too — see [`MODEL-CARD.md`](MODEL-CARD.md)), **Qwen4-35B-A3B** by Qwen, made smaller by Ora Computing (Apache-2.0, optional), **Parakeet v3** (CC-BY-4.0) and **Supertonic 3** (BigScience Open RAIL-M, with [rules for its use](licenses/Supertonic-3-NOTICE.txt)).

**Zero GPL-licensed code is vendored in this repository.** Full attributions, dataset audits, and optional external fallback notices are documented in [`CREDITS.md`](CREDITS.md).
