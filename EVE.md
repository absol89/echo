# The `eve` branch

This branch is Echo as ParadigmEve (Eve) uses it. It starts from `main`, which follows upstream Echo.

What is different here:

- **No self-update.** `bridge/updater.py` is gone. The menu item and "update yourself" only say that updates are off.
- **Pinned model.** `installer/models.json` downloads Echo Vision 1 from one fixed Hugging Face commit
  (`7b1524389b9d0ffab5f8f18cc1c8c787c34d37ea`), and each file's size and SHA-256 are checked before it is used.
- **Its own settings folder.** `~/.config/echo-eve` (or `ECHO_CONFIG_DIR`), so a real Freefall's settings are left alone.

The Kokoro voice files are checked the same way. The Parakeet speech model already had a fixed revision and hashes in
`src/freefall/audio/local_speech.py`.

## What stays as in Echo

Echo controls the real mouse and keyboard when you talk to it. These protections stay on by default:

- Risky steps ask first (`confirmations = true`).
- Pressing Esc twice stops everything, and using the mouse or keyboard yourself takes over.
- The contents of password fields are never read from the app.

Set `ECHO_SERVICE_MODE=dry-run` to make it plan without clicking or typing.

## Taking changes from `main`

Never automatic. When `main` moves, read `git log eve..main` and `git diff eve...main`, look closely at downloads,
update code, input control and licences, then merge `main` into `eve` and run the tests. ParadigmEve pins an exact
commit of this branch, so nothing changes there until that pin is updated too.
