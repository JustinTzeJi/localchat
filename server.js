#!/usr/bin/env node
// LocalChat — zero-dependency LAN text + small-file board.
// Run: node server.js   (env: PORT=8080, MAX_MB=25, HOST=0.0.0.0, DATA_DIR=./localchat-data)
const http = require('http');
const fs = require('fs');
const path = require('path');
const os = require('os');
const crypto = require('crypto');

const PORT = Number(process.env.PORT) || 8080;
const HOST = process.env.HOST || '0.0.0.0';
const MAX_BYTES = (Number(process.env.MAX_MB) || 25) * 1024 * 1024;
const MAX_TEXT = 100_000;
const MAX_HISTORY = 500;

// Data lives in the directory you run from (not the package dir, which is a temp cache under npx/pnpm dlx).
const DATA = path.resolve(process.env.DATA_DIR || 'localchat-data');
const FILES = path.join(DATA, 'files');
const DB = path.join(DATA, 'messages.json');
fs.mkdirSync(FILES, { recursive: true });

let messages = [];
try { messages = JSON.parse(fs.readFileSync(DB, 'utf8')); } catch {}

let saveTimer = null;
function save() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => fs.writeFile(DB, JSON.stringify(messages), () => {}), 200);
}

const clients = new Set();
function broadcast(event, data) {
  const payload = `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
  for (const res of clients) res.write(payload);
}

function addMessage(msg) {
  messages.push(msg);
  while (messages.length > MAX_HISTORY) {
    const old = messages.shift();
    if (old.file) fs.unlink(path.join(FILES, old.file.id), () => {});
  }
  save();
  broadcast('message', msg);
}

const cleanName = (s, max) => String(s || '').replace(/[\x00-\x1f\x7f]/g, '').trim().slice(0, max);

function json(res, code, obj) {
  res.writeHead(code, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify(obj));
}

function readBody(req, limit, cb) {
  const chunks = []; let size = 0; let aborted = false;
  req.on('data', c => {
    size += c.length;
    if (size > limit) { aborted = true; req.destroy(); return; }
    chunks.push(c);
  });
  req.on('end', () => !aborted && cb(Buffer.concat(chunks)));
  req.on('close', () => aborted && cb(null));
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://x');
  const p = url.pathname;

  if (req.method === 'GET' && (p === '/' || p === '/index.html')) {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    return fs.createReadStream(path.join(__dirname, 'index.html')).pipe(res);
  }

  if (req.method === 'GET' && p === '/api/config') return json(res, 200, { maxBytes: MAX_BYTES });

  if (req.method === 'GET' && p === '/api/events') {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', Connection: 'keep-alive' });
    res.write(`event: history\ndata: ${JSON.stringify(messages)}\n\n`);
    clients.add(res);
    const ping = setInterval(() => res.write(': ping\n\n'), 25000);
    req.on('close', () => { clearInterval(ping); clients.delete(res); });
    return;
  }

  if (req.method === 'POST' && p === '/api/message') {
    return readBody(req, MAX_TEXT * 4, buf => {
      if (!buf) return json(res, 413, { error: 'Too large' });
      let body; try { body = JSON.parse(buf); } catch { return json(res, 400, { error: 'Bad JSON' }); }
      const text = String(body.text || '').slice(0, MAX_TEXT);
      if (!text.trim()) return json(res, 400, { error: 'Empty' });
      addMessage({ id: crypto.randomUUID(), name: cleanName(body.name, 40) || 'anon', text, ts: Date.now() });
      json(res, 200, { ok: true });
    });
  }

  if (req.method === 'POST' && p === '/api/upload') {
    const filename = cleanName(decodeURIComponent(req.headers['x-filename'] || 'file'), 200).replace(/[\\/]/g, '_') || 'file';
    const name = cleanName(decodeURIComponent(req.headers['x-name'] || ''), 40) || 'anon';
    if (Number(req.headers['content-length']) > MAX_BYTES) return json(res, 413, { error: 'File too large' });
    return readBody(req, MAX_BYTES, buf => {
      if (!buf) return json(res, 413, { error: 'File too large' });
      const id = crypto.randomUUID();
      fs.writeFile(path.join(FILES, id), buf, err => {
        if (err) return json(res, 500, { error: 'Write failed' });
        const type = cleanName(req.headers['content-type'], 100) || 'application/octet-stream';
        addMessage({ id: crypto.randomUUID(), name, ts: Date.now(), file: { id, filename, size: buf.length, type } });
        json(res, 200, { ok: true });
      });
    });
  }

  const fm = p.match(/^\/files\/([0-9a-f-]{36})$/);
  if (req.method === 'GET' && fm) {
    const msg = messages.find(m => m.file && m.file.id === fm[1]);
    const fp = path.join(FILES, fm[1]);
    if (!msg || !fs.existsSync(fp)) { res.writeHead(404); return res.end('Not found'); }
    res.writeHead(200, {
      'Content-Type': 'application/octet-stream',
      'Content-Length': msg.file.size,
      'Content-Disposition': `attachment; filename*=UTF-8''${encodeURIComponent(msg.file.filename)}`,
      'X-Content-Type-Options': 'nosniff',
    });
    return fs.createReadStream(fp).pipe(res);
  }

  if (req.method === 'POST' && p === '/api/clear') {
    for (const m of messages) if (m.file) fs.unlink(path.join(FILES, m.file.id), () => {});
    messages = []; save(); broadcast('clear', {});
    return json(res, 200, { ok: true });
  }

  res.writeHead(404); res.end('Not found');
});

server.listen(PORT, HOST, () => {
  console.log(`LocalChat running. Open on any device on your network:`);
  console.log(`  http://localhost:${PORT}`);
  for (const addrs of Object.values(os.networkInterfaces()))
    for (const a of addrs || [])
      if (a.family === 'IPv4' && !a.internal) console.log(`  http://${a.address}:${PORT}`);
  console.log(`Max file size: ${MAX_BYTES / 1024 / 1024} MB. Data stored in ${DATA}`);
});
