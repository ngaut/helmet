// POST /api/asr (audio/wav, 16 kHz mono): the wearer's words, from the service's /audio/transcriptions.
// SPDX-License-Identifier: Apache-2.0
import { body, env, guard, json, service } from './_lib.mjs';


export default async function handler(req, res) {
  if (guard(req, res)) return;
  if (!env('ASR_MODEL')) return json(res, 404, { ok: false, error: 'ASR_MODEL is not set: the browser listens' });
  let wav;
  try {
    wav = await body(req, 2_000_000);             // about 60 s of 16 kHz speech
  } catch (e) {
    return json(res, 413, { ok: false, error: String(e.message || e) });
  }
  const { url, headers } = service('ASR');
  const form = new FormData();
  form.append('file', new Blob([wav], { type: 'audio/wav' }), 'speech.wav');
  form.append('model', env('ASR_MODEL'));
  const up = await fetch(url + '/audio/transcriptions', { method: 'POST', headers, body: form })
    .catch((e) => ({ ok: false, status: 502, text: async () => String(e.message || e) }));
  if (!up.ok) return json(res, 502, { ok: false, error: `transcription service: ${up.status} ${(await up.text()).slice(0, 200)}` });
  const j = await up.json().catch(() => ({}));
  const text = String(j.text || '').replace(/^\s*language\s+\w+\s*<asr_text>/, '').replace('<asr_text>', '').trim();
  json(res, 200, { ok: true, text });
}
