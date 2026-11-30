// Shared by the web simulator's functions on Vercel (files starting with _ are not functions).
// Everything secret comes from the project's environment variables, set in Vercel's dashboard;
// nothing secret is in this repository:
//   ACCESS_CODE                 what visitors type to use the assistant (required: without it, no access)
//   LLM_URL, LLM_MODEL, LLM_API_KEY   an OpenAI-compatible chat service with tool calls (and images, for the camera)
//   TTS_MODEL, TTS_VOICE        optional: its speech (/audio/speech); else the browser's own voice
//   ASR_MODEL                   optional: its transcription (/audio/transcriptions); else the browser's
//   TTS_URL, TTS_API_KEY, ASR_URL, ASR_API_KEY   optional: other services for speech (default: LLM_*)
// SPDX-License-Identifier: Apache-2.0
import crypto from 'node:crypto';

export const env = (k, d = '') => (process.env[k] || d).trim();

export function service(kind) {
  const url = env(`${kind}_URL`, env('LLM_URL')).replace(/\/+$/, '');
  const key = env(`${kind}_API_KEY`, env('LLM_API_KEY'));
  return { url, headers: key ? { Authorization: `Bearer ${key}` } : {} };
}

const digest = (s) => crypto.createHash('sha256').update(String(s)).digest();

// The visitor's access code (header x-access-code) against ACCESS_CODE, in constant time.
export function allowed(req) {
  const want = env('ACCESS_CODE');
  if (!want) return false;
  return crypto.timingSafeEqual(digest(req.headers['x-access-code'] || ''), digest(want));
}

export function deny(res, req) {
  const set = !!env('ACCESS_CODE');
  json(res, set ? 401 : 503, { ok: false, error: set ? 'wrong access code' : 'ACCESS_CODE is not set on the server' });
}

export function json(res, status, obj) {
  res.statusCode = status;
  res.setHeader('Content-Type', 'application/json');
  res.setHeader('Cache-Control', 'no-store');
  res.end(JSON.stringify(obj));
}

export async function body(req, limit) {
  const parts = [];
  let n = 0;
  for await (const c of req) {
    n += c.length;
    if (n > limit) throw new Error('request too large');
    parts.push(c);
  }
  return Buffer.concat(parts);
}

// A request that does not POST with the right code ends here (true).
export function guard(req, res) {
  if (req.method !== 'POST') { json(res, 405, { ok: false, error: 'POST only' }); return true; }
  if (!allowed(req)) { deny(res, req); return true; }
  return false;
}
