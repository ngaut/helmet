// POST /api/tts {text}: Jarvis's voice from the service's /audio/speech (TTS_MODEL, TTS_VOICE), as WAV.
// SPDX-License-Identifier: Apache-2.0
import { body, env, guard, json, service } from './_lib.mjs';


export default async function handler(req, res) {
  if (guard(req, res)) return;
  if (!env('TTS_MODEL')) return json(res, 404, { ok: false, error: 'TTS_MODEL is not set: the browser speaks' });
  let text;
  try {
    text = String(JSON.parse((await body(req, 20_000)).toString('utf8')).text || '').slice(0, 600);
  } catch (e) {
    return json(res, 400, { ok: false, error: String(e.message || e) });
  }
  if (!text.trim()) return json(res, 400, { ok: false, error: 'no text' });
  const { url, headers } = service('TTS');
  const up = await fetch(url + '/audio/speech', {
    method: 'POST', headers: { 'Content-Type': 'application/json', ...headers },
    body: JSON.stringify({ model: env('TTS_MODEL'), voice: env('TTS_VOICE', 'alloy'), input: text, response_format: 'wav' }),
  }).catch((e) => ({ ok: false, status: 502, text: async () => String(e.message || e) }));
  if (!up.ok) return json(res, 502, { ok: false, error: `speech service: ${up.status} ${(await up.text()).slice(0, 200)}` });
  const wav = Buffer.from(await up.arrayBuffer());
  res.statusCode = 200;
  res.setHeader('Content-Type', up.headers.get('content-type') || 'audio/wav');
  res.setHeader('Cache-Control', 'no-store');
  res.end(wav);
}
