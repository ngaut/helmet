// POST /api/config: checks the access code and says what the server offers (no secrets).
// SPDX-License-Identifier: Apache-2.0
import { env, guard, json } from './_lib.mjs';

export default async function handler(req, res) {
  if (guard(req, res)) return;
  json(res, 200, {
    ok: true,
    llm: !!(env('LLM_URL') && env('LLM_MODEL')),
    tts: !!env('TTS_MODEL'),
    asr: !!env('ASR_MODEL'),
  });
}
