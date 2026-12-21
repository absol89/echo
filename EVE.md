# The `eve` branch

This branch is Echo as ParadigmEve (Eve) uses it. It starts from `main`, which follows upstream Echo.

What is different here:

- **No self-update.** `bridge/updater.py` is gone. The menu item and "update yourself" only say that updates are off.
- **Pinned model.** `installer/models.json` downloads Echo Vision 1 from one fixed Hugging Face commit
  (`7b1524389b9d0ffab5f8f18cc1c8c787c34d37ea`), and each file's size and SHA-256 are checked before it is used.
- **Plans only by default.** The client starts in `dry-run`. Set `ECHO_SERVICE_MODE=drive` to let it click and type.
- **Its own settings folder.** `~/.config/echo-eve` (or `ECHO_CONFIG_DIR`), so a real Freefall's settings are left alone.

Not pinned yet: the Kokoro voice files (GitHub publishes no hash for them) and the Parakeet speech model.

## Taking changes from `main`

Never automatic. When `main` moves, read `git log eve..main` and `git diff eve...main`, look closely at downloads,
update code, input control and licences, then merge `main` into `eve` and run the tests. ParadigmEve pins an exact
commit of this branch, so nothing changes there until that pin is updated too.
