# The `eve` branch

This branch is Echo as ParadigmEve (Eve) uses it. It starts from `main`, which follows upstream Echo.

What is different here:

- **Eve plans.** Started by Eve, Echo asks Eve what to do next (`src/freefall/providers/eve.py`, `eve:planner`) and Eve
  asks the chat provider chosen in its settings, so Echo needs no API key. Eve passes a `127.0.0.1` address and a token
  for that run in `ECHO_EVE_URL` and `ECHO_EVE_TOKEN`; only Echo's brain keeps them. The provider only chooses steps:
  Echo Vision finds the spot on the screen and Echo does the input. A provider that takes no pictures gets a description
  that Echo Vision writes on this PC. A planner with your own API key can still be picked in Echo's menu.
  - Each step takes seconds to minutes. `bridge/logs/bridge.log` shows provider, mode and time per step on lines with
    `[eve-planner]`, never what was asked or seen.
  - Typed tasks and push to talk need Live on, because the path without Live plans with pixel positions. Echo asks for
    that and never opens the microphone by itself.
  - The risk check before a click runs offline (`decider = "local"`). Whether a whole task is done is asked through Eve.
  - Echo waits for the whole sentence before planning, and a spoken "stop" never waits for the planner.
  - Using the PC while the planner thinks keeps the request: its answer waits until the mouse and keyboard have rested
    for 2 seconds, and Echo looks again if another window is in front by then, or if this
    window changed and the step starts with keys. Input while Echo acts still pauses it, and the bar says why.
  - On a graphics card that needs more than 1.5 seconds for a new screenshot, a look at the screen that has started runs
    to its end, and step checks wait longer, up to 25 seconds. On a faster card those
    limits stay short. On every card one request to the local model may take 30 seconds (it was 8 or 10) and finding a
    click target 40 (it was 15), so a model server that hangs is noticed later.
  - Describing the screen in words may take 2 minutes. Echo reads no screen ahead meanwhile, because both use the same
    graphics card. If it fails, `bridge.log` names the reason and the time, never what was on the screen.
  - Page text goes to the provider without a question: when the planner writes `read`, and once per request by Echo itself
    when the answer has a figure from a web page it has not read since its last action. At most about 7,000 characters each.
  - Eve takes at most 60,000 characters per request, so "continue" after a takeover passes on at most about 12,000
    characters of the steps before the pause.

- **Files and scripts ask first.** Lines that act without a click (`file.*`, `blender.run`, `photoshop.run`,
  `aftereffects.run`, `premiere.timeline`) use the same question as risky clicks; only `file.list` runs by itself. Stopping
  Echo also ends a running Blender or After Effects script. Photoshop itself finishes a script it has already started.
- **Live waits for the user.** Upstream's bar turns Live, and so the microphone, on as soon as it connects, and turns it
  back on after a restart of Echo's brain. Both are removed, with every planner and however Echo is started: from Eve, by
  "Start with Windows", by a double-click, or after a lost connection. Live and push to talk open the microphone only when
  the user turns them on or presses their key. If the brain restarts while Live is on (a new key, planner or model), Live
  stays off and Echo says so. The bridge also refuses a Live start marked `auto`. `ECHO_BAR_NO_AUTO_LISTEN` is no longer
  read.
- **Vulkan only.** llama.cpp's CUDA build is neither downloaded nor used unless `ECHO_GPU_BACKEND=cuda` is set.
- **No self-update.** `bridge/updater.py` is gone. The menu item and "update yourself" only say that updates are off.
- **Pinned model.** `installer/models.json` downloads Echo Vision 1 from one fixed Hugging Face commit
  (`7b1524389b9d0ffab5f8f18cc1c8c787c34d37ea`), and each file's size and SHA-256 are checked before it is used.
- **Its own settings folder.** `~/.config/echo-eve` (or `ECHO_CONFIG_DIR`), so a real Freefall's settings are left alone.

The Kokoro voice files are checked the same way. The Parakeet speech model already had a fixed revision and hashes in
`src/freefall/audio/local_speech.py`.

## What stays as in Echo

Echo controls the real mouse and keyboard when you talk to it. These protections stay on by default:

- Risky steps ask first (`confirmations = true`).
- Pressing Esc twice stops everything, and using the mouse or keyboard yourself while it acts takes over.
- The contents of password fields are never read from the app.

Set `ECHO_SERVICE_MODE=dry-run` to make it plan without clicking or typing.

## Taking changes from `main`

Never automatic. When `main` moves, read `git log eve..main` and `git diff eve...main`, look closely at downloads,
update code, input control and licences, then merge `main` into `eve` and run the tests. ParadigmEve pins an exact
commit of this branch, so nothing changes there until that pin is updated too.
