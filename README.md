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

- Enter sends, Shift+Enter newline, each message has a copy button.
- Files: the File button, drag-and-drop, or Ctrl+V. 25 MB max by default.
- History (last 500 messages) is stored in `./localchat-data` in the directory you run from. "Clear all" wipes it.

Options: `--port` (8080), `--host` (0.0.0.0), `--max-mb` (25), `--data-dir` (./localchat-data). Env vars `PORT`, `HOST`, `MAX_MB`, `DATA_DIR` also work.

Windows: allow Python on Private networks when the firewall asks.
No login — anyone on the network can read and post.
