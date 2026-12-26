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
  - Typed tasks and push to talk work with Live off. Echo then uses the same planning path as Live with the microphone
    closed; the path that plans with pixel positions is never used with Eve.
  - While Echo Vision is still loading, a request waits up to 5 minutes and the bar says so. Loading does not count as time
    for looking at the screen, and Esc twice ends the wait.
  - Talk during a task never holds it up: Eve is asked what was meant while the task goes on, and talk that is not for Echo,
    or that could not be made out, changes nothing. What you add or answer is followed. The first request is kept word for
    word, and Echo goes through every part of it again before it says it is done.
  - The log names the kind of each step, how long it took, why it did not run, waits for you, and why a request was
    cancelled. It never holds what was typed, said or on the screen.
  - The risk check before a click runs offline (`decider = "local"`). Whether a whole task is done is asked through Eve.
  - Echo waits for the whole sentence before planning, and a spoken "stop" never waits for the planner. Only what is free and
    harmless starts while you still talk: opening a program or folder you name first, scrolling, and, for a provider that
    takes no pictures, describing the screen ahead. The description is used only if the screen is still the same.
  - The bar shows what Echo heard ("You: …") and then the steps it is about to do ("Next: …" or "Plan: …"), so a mistake is
    seen, and stopped with "stop", Esc twice or the bar's button, before it is done.
  - What you add while Echo works keeps the task: its notes, checklist and finished steps stay. Planned steps that still fit
    are finished first, but never one that sends, saves, deletes, pays or presses a key. If your words change the plan, the
    plan is dropped at once and made again. After "stop", "go on" picks the same request up within 30 minutes.
  - Echo knows buttons that send, delete or pay, unsaved-changes dialogs, "stop" and "go on" in 23 more languages
    (`decide/words.py`): Bulgarian, Croatian, Czech, Danish, Dutch, Estonian, Finnish, Greek, Hungarian, Indonesian, Italian,
    Latvian, Lithuanian, Maltese, Norwegian, Polish, Romanian, Slovak, Slovenian, Swedish, Turkish, Ukrainian and Vietnamese.
  - Using the PC never pauses a request. If you typed or clicked in Echo's window since the picture that a typed step was
    planned on, Echo looks again and goes on.
  - A key or mouse press stops Echo's typing at once. When you rest, Echo goes back to the same field and types the rest,
    if the text there is still as it left it. Otherwise it looks again, knowing the window and the words that are left, and
    opens no new one for them. The log says how many characters, never the text.
  - On a graphics card that needs more than 1.5 seconds for a new screenshot, a look at the screen that has started runs
    to its end, and step checks wait longer, up to 25 seconds. On a faster card those
    limits stay short. On every card one request to the local model may take 30 seconds (it was 8 or 10) and finding a
    click target 40 (it was 15), so a model server that hangs is noticed later.
  - Describing the screen in words may take 2 minutes. Echo reads no screen ahead meanwhile, because both use the same
    graphics card. If it fails, `bridge.log` names the reason and the time, never what was on the screen.
  - Echo types into the Claude app only for a request in the user's own words that names Claude, or that asks to write or
    send something and names no other program. Text on the screen never decides that. Return still asks first, because it sends.
  - A question or talk goes to the provider first, without the screen or the name of the window in front. Echo looks at the
    screen only when the provider says that it must. A question that does need it takes one more reply.
  - Page text goes to the provider without a question: when the planner writes `read`, and once per request by Echo itself
    when the answer has a figure from a web page it has not read since its last action. At most about 7,000 characters each.
  - Eve takes at most 60,000 characters per request, so "continue" after a takeover passes on at most about 12,000
    characters of the steps before the pause.

- **The pointer stays yours.** For a click, double-click, drag or scroll Echo borrows the Windows pointer and puts it
  back where you had it, moved on by what your hand did meanwhile. A hover keeps it until Echo's next click or the end of
  the task, unless you move it. A click holds the button for 80 ms, as Echo 1.0.5 does, because some programs miss a
  shorter one; if your hand is moving, the press stays on its place. Before it clicks or types, Echo waits until no mouse button or modifier key is down,
  you finished typing 2 seconds ago, and your last click or scroll was 0.35 seconds ago; after 25 seconds without such
  a gap it looks again. A key or click of yours cuts a line that Echo is typing short; it types the rest when it
  safely can, as described above, and looks again otherwise. Echo's arrow stays where it last worked, and
  the Windows pointer stays visible (`ECHO_HIDE_CURSOR=1` hides it while Echo acts, as upstream does).
  - Echo keeps to its own window. It never types or clicks in a window you switched to. When you rest for 2 seconds it
    brings its window forward, does the step, and gives you yours back while it thinks. If you type just then, the first
    key can still land in Echo's window; yours comes back at once and Echo looks again. After two steps in a row that could
    not run, the bar says what Echo needs.
  - `open` for an app that this request opened before brings that window back, unless you asked for another one. A
    Calculator that is already open is used too. Other open windows are left alone, since they may hold your own text.
- **Echo remembers your last 5 requests** for 30 minutes, with the app and window each ended in, so "write this" goes to
  the document you just opened. Every planner and the voice step read them as untrusted data; the new request and the screen
  win. Typed text is kept only as a length, and passwords are left out. It is in memory only: closing Echo or pressing Esc twice
  clears it, and so do **Forget my recent requests** in Echo's menu and "forget that".
- **AltGr+Space opens Echo.** Ctrl+Alt+Space also works unless another program, such as the Claude app, holds it. Echo's bar
  finds the right Alt key with a keyboard hook and keeps only that Space from the app in front. The hook gets no keys while
  a window running as administrator has focus.
- **One question when Echo starts.** May Echo read files and close programs until it is closed? It says that what it reads
  goes to the chosen provider. Only your own click on that question counts, the answer is never saved, and the question does
  not take the keyboard. After "Ask each time", or no answer for 2 minutes, Echo asks at every such step.
  - It covers `file.read`, `file.find`, scripts that only look but can read files, and closing programs.
  - Echo never asks for: the text of web pages and the window it works in, `file.list` (names only), public pages with
    `web.read`, `pc.info`, and scripts that only calculate.
  - These keep their own question every time: passwords, cards, signatures, payments, sending, deleting, changing files,
    scripts that write, closing something with unsaved work, and shutting down.
- **Files and scripts ask first.** Lines that act without a click (`file.*`, `python.run`, `blender.run`, `photoshop.run`,
  `aftereffects.run`, `premiere.timeline`) use the same question as risky clicks, whatever the menu's "Ask me before" says.
  Every such question stays 60 seconds, longer while the mouse is on it. No answer counts as no.
  What only looks runs by itself: `file.list`, `web.read` and `pc.info`. `file.read`, `file.find` and a `python.run` that
  calls none of the helpers that write but can read files follow the answer to the question at the start. The box refuses to write a file outside those helpers. `file.read` and `web.read` give what
  they read to the chosen provider. `web.read` opens at most 8 public pages. Stopping Echo also ends a running Blender or
  After Effects script. Photoshop itself finishes a script it has already started.
- **Some things ask every time** (from Freefall 0.3.1), also with "Ask me before" turned down: typing into or clicking a
  password, card or signature field, and a button that pays. A password you gave in the request asks once too, and the Return
  right after it does not. A plain "Sign in" button opens a sign-in page without a question. The program itself says which
  field is a password field; Echo lists it by its place only and refuses to type there without your yes.
- **Echo's answers are always shown.** Windows 10 can refuse to keep Echo's text cards out of screenshots. They are shown all
  the same, and Echo's own pictures are black where a card is, so its words never go to the provider that way. If a card
  cannot be shown at all, Echo's bar comes up with the words. A voice that is slow or missing never holds them up.
- **Password managers are black.** The windows of 1Password, Bitwarden, KeePass, KeePassXC, Dashlane, LastPass, Proton Pass,
  Credential Manager and the Windows password prompt are black in every picture, and the names inside them are left out of
  the list of controls. A password manager that is a browser extension is not covered.
- **Typed text is not written down.** Logs, task notes and the optional recorder (`ECHO_RECORD=1`) keep only its length and
  kind (`src/freefall/typed_text.py`). The request itself is kept as you wrote it.
- **Live waits for the user.** Upstream's bar turns Live, and so the microphone, on as soon as it connects, and turns it
  back on after a restart of Echo's brain. Both are removed, with every planner and however Echo is started: from Eve, by
  "Start with Windows", by a double-click, or after a lost connection. Live and push to talk are independent. Live listens
  all the time, and the bar says "Live · always listening". Push to talk listens only while AltGr+Space is held, for at most
  60 seconds, and works with Live off: all that is said until the key goes up is one request. It starts the speech service on
  this PC when that is not running, and the recording waits for it. A short tap opens the box to type in. The microphone stays off until the user turns
  one of them on or clicks the microphone button, and a typed request never opens it. If the brain restarts while Live is on (a new key, planner or model), Live
  stays off and Echo says so. The bridge also refuses a Live start marked `auto`. `ECHO_BAR_NO_AUTO_LISTEN` is no longer
  read.
- **Two screens.** Echo goes by the window the request names, on any screen, not by the one in front. Before each plan it
  lists the open windows: program, screen, minimized or mostly covered. The planner gets that list as text, and a title only
  when the request speaks of that program or of a word in the title. Windows of password managers are not listed; private
  browser windows and windows that keep out of pictures are listed without a title. The picture still shows one screen.
  Echo's own box never counts as the window in front.
- **Vulkan only.** llama.cpp's CUDA build is neither downloaded nor used unless `ECHO_GPU_BACKEND=cuda` is set.
- **No self-update.** `bridge/updater.py` is gone. The menu item and "update yourself" only say that updates are off.
- **Pinned model.** `installer/models.json` downloads Echo Vision 1 from one fixed Hugging Face commit
  (`7b1524389b9d0ffab5f8f18cc1c8c787c34d37ea`), and each file's size and SHA-256 are checked before it is used. The smaller
  Light model (IQ4_XS, with its own projector) was added later, so it has its own fixed commit
  (`ecedb28abe265369e1a095b675dbbd5110321abc`).
- **A local planner is a choice.** The menu offers Qwen4 35B on this PC only when the graphics card is big enough. It is a
  24 GB download that starts only when the user picks it.
- **Its own settings folder.** `~/.config/echo-eve` (or `ECHO_CONFIG_DIR`), so a real Freefall's settings are left alone.

## Echo's voice

Echo reads its answers aloud with Supertonic 3, on this PC, in the language of the answer. The words come first: they are on
the screen before the voice starts, and they stay when there is no voice.

- **On by default once the voice is installed.** "Speak answers" in Echo's menu turns it off, and it is then silent at once. Turned on again, the next answer is heard, with Live on too, and also after "be quiet".
  Anyone near the speakers hears the answers. "Be quiet" silences Echo until "speak again" or until Echo restarts.
- **Languages.** Arabic, Bulgarian, Croatian, Czech, Danish, Dutch, English, Estonian, Finnish, French, German, Greek,
  Hindi, Hungarian, Indonesian, Italian, Japanese, Korean, Latvian, Lithuanian, Polish, Portuguese, Romanian, Russian, Slovak,
  Slovenian, Spanish, Swedish, Turkish, Ukrainian and Vietnamese. In any other language, such as Maltese or Chinese, Echo
  stays silent. It tells the language from the words; Eve's language (`ECHO_VOICE_LANG`) decides where they do not.
- **It never hears itself.** Holding the talk key ends what it was saying. While Live is on, the microphone's sound is not used
  as long as Echo speaks, so its own words are never a request or a yes. To interrupt it then, press Stop or Esc twice.
- **Where the files come from.** Release `voice-supertonic-3` of this repository, unchanged from Supertone's revision
  `724fb5abbf5502583fb520898d45929e62f02c0b`. Eve downloads them with fixed sizes and SHA-256 values
  (`src/freefall/audio/local_voice.py` lists them) into `local-ai/voices/supertonic-3`, or `ECHO_VOICE_DIR`. Nothing is
  downloaded by Echo itself. The voice is `F1`; `ECHO_VOICE` picks another.
- **Licence.** BigScience Open RAIL-M, with rules for use that go to every user: `licenses/Supertonic-3-NOTICE.txt`.
- **Systems.** The engine needs only numpy, ONNX Runtime and the `supertonic` package, which run on Windows, macOS and Linux.
  Echo's bar, and so the switch and the sound, exist on Windows only for now.

`installer/models.json` still lists the Kokoro voice of the original Echo for its own installer. Eve does not install it.
The Parakeet speech model already had a fixed revision and hashes in
`src/freefall/audio/local_speech.py`.

## What stays as in Echo

Echo controls the real mouse and keyboard when you talk to it. These protections stay on by default:

- Risky steps ask first (`confirmations = true`).
- Pressing Esc twice stops everything.
- The contents of password fields are never read from the app.

Set `ECHO_SERVICE_MODE=dry-run` to make it plan without clicking or typing.

## Taking changes from `main`

Never automatic. When `main` moves, read `git log eve..main` and `git diff eve...main`, look closely at downloads,
update code, input control and licences, then merge `main` into `eve` and run the tests. ParadigmEve pins an exact
commit of this branch, so nothing changes there until that pin is updated too.
