# LocalChat

A minimal text and file board for devices on your local network. Pure Python standard library, no dependencies.

## Run without cloning

Needs [uv](https://docs.astral.sh/uv/) (it fetches Python itself if missing):

```
uvx --from git+https://github.com/JustinTzeJi/localchat localchat
```

The repo is private, so the machine needs GitHub access (`gh auth login` then `gh auth setup-git`, or an SSH key with `git+ssh://git@github.com/JustinTzeJi/localchat`).

uv caches the build; to pick up new commits add `--refresh`.

## Run from a clone

```
python -m localchat
```

It prints the LAN URLs to open (e.g. `http://192.168.1.20:8080`) on any device on the same network.

- Enter sends, Shift+Enter newline (on phones Enter is a newline; use Send). Links are clickable.
- Each message can be copied or deleted; deleting removes it for everyone.
- Files: the File button, drag-and-drop, or Ctrl+V. 25 MB max by default. PNG, JPEG, GIF and WebP show a preview; click it for full size.
- Copying images: right-click (or hold) the preview and choose Copy image. The copy button does it in one click, but browsers only allow that on `localhost` or HTTPS, not on `http://192.168.…`.
- History (last 500 messages) is stored in `./localchat-data` in the directory you run from. "Clear all" wipes it.

Options: `--port` (8080), `--host` (0.0.0.0), `--max-mb` (25), `--data-dir` (./localchat-data). Env vars `PORT`, `HOST`, `MAX_MB`, `DATA_DIR` also work.

Windows: allow Python on Private networks when the firewall asks.
No login — anyone on the network can read, post and delete. Other websites can't post through a visitor's browser: requests whose `Origin` doesn't match `Host` are refused, so a reverse proxy must pass `Host` through.

## Tests

```
python -m unittest discover tests
```
