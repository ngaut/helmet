// Serve the built web simulator (dist/) and api/*.mjs as Vercel would, for trying it locally and
// for tests/test_cloud.py:
//   ACCESS_CODE=... LLM_URL=... LLM_MODEL=... node sim/cloud/devserver.mjs [dist] [port]
// SPDX-License-Identifier: Apache-2.0
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const dist = path.resolve(process.argv[2] || path.join(root, 'dist'));
const port = +(process.argv[3] || 3000);
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.json': 'application/json',
  '.wasm': 'application/wasm', '.bin': 'application/octet-stream', '.png': 'image/png', '.jpg': 'image/jpeg' };

http.createServer(async (req, res) => {
  const u = new URL(req.url, 'http://x');
  const m = u.pathname.match(/^\/api\/([a-z]+)$/);
  if (m) {
    const f = path.join(root, 'api', `${m[1]}.mjs`);
    if (!fs.existsSync(f)) { res.statusCode = 404; return res.end(); }
    try {
      return await (await import(pathToFileURL(f))).default(req, res);
    } catch (e) {
      res.statusCode = 500;
      return res.end(String(e.stack || e));
    }
  }
  let p = path.join(dist, decodeURIComponent(u.pathname));
  if (!p.startsWith(dist)) { res.statusCode = 403; return res.end(); }
  if (fs.existsSync(p) && fs.statSync(p).isDirectory()) p = path.join(p, 'index.html');
  if (!fs.existsSync(p)) { res.statusCode = 404; return res.end('not found'); }
  res.setHeader('Content-Type', TYPES[path.extname(p)] || 'application/octet-stream');
  fs.createReadStream(p).pipe(res);
}).listen(port, '127.0.0.1', () => console.log(`http://127.0.0.1:${port}/`));
