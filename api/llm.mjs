// POST /api/llm: one streamed chat completion for the web simulator's Jarvis (sim/cloud/cloud.js).
// The model, the service and its key are the server's; the page sends only the conversation and
// the tools. Output is capped, so a visitor cannot run up long completions.
// SPDX-License-Identifier: Apache-2.0
import { body, env, guard, json, service } from './_lib.mjs';


export default async function handler(req, res) {
  if (guard(req, res)) return;
  let b;
  try {
    b = JSON.parse((await body(req, 3_000_000)).toString('utf8'));
  } catch (e) {
    return json(res, 400, { ok: false, error: String(e.message || e) });
  }
  if (!Array.isArray(b.messages) || !b.messages.length) return json(res, 400, { ok: false, error: 'no messages' });
  const { url, headers } = service('LLM');
  if (!url || !env('LLM_MODEL')) return json(res, 503, { ok: false, error: 'LLM_URL and LLM_MODEL are not set on the server' });
  const out = {
    model: env('LLM_MODEL'),
    messages: b.messages,
    stream: true,
    temperature: typeof b.temperature === 'number' ? Math.min(1.5, Math.max(0, b.temperature)) : 0.6,
    max_tokens: Math.min(+b.max_tokens || 1024, +env('LLM_MAX_TOKENS', '1024')),
  };
  if (Array.isArray(b.tools) && b.tools.length) out.tools = b.tools;
  let up;
  try {
    up = await fetch(url + '/chat/completions', {
      method: 'POST', headers: { 'Content-Type': 'application/json', ...headers }, body: JSON.stringify(out),
    });
  } catch (e) {
    return json(res, 502, { ok: false, error: `the model service did not answer: ${e.message || e}` });
  }
  if (!up.ok || !up.body) {
    const text = (await up.text().catch(() => '')).slice(0, 300);
    return json(res, 502, { ok: false, error: `the model service returned ${up.status}: ${text}` });
  }
  res.statusCode = 200;
  res.setHeader('Content-Type', 'text/event-stream');
  res.setHeader('Cache-Control', 'no-store');
  for await (const chunk of up.body) res.write(chunk);
  res.end();
}
