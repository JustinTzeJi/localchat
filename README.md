# LocalChat

A minimal text and file board for devices on your local network. No dependencies; needs Node.js 18+.

## Run without cloning

```
npx -y github:JustinTzeJi/localchat
```
or
```
pnpm dlx github:JustinTzeJi/localchat
```

The repo is private, so the machine needs GitHub access (`gh auth login` then `gh auth setup-git`, or an SSH key).

## Run from a clone

```
node server.js
```

It prints the LAN URLs to open (e.g. `http://192.168.1.20:8080`) on any device on the same network.

- Enter sends, Shift+Enter newline, each message has a copy button.
- Files: the File button, drag-and-drop, or Ctrl+V. 25 MB max by default.
- History (last 500 messages) is stored in `./localchat-data` in the directory you run from. "Clear all" wipes it.

Env vars: `PORT` (8080), `MAX_MB` (25), `HOST` (0.0.0.0), `DATA_DIR` (./localchat-data).

Windows: allow Node.js on Private networks when the firewall asks.
No login — anyone on the network can read and post.
