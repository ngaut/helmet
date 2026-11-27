// The helmet model: the parts of our CAD preview ("头盔 v2 佩戴版预览", three.js r128), kept by
// Jarvis as helmet_model.bin. The preview page itself can be dropped onto the simulator: its
// PARTS / CFG are read out of the HTML and stored in the same binary form.
//
// helmet_model.bin: "HLM1", u32 header length, JSON header
//   {"cfg": {"pivot": [y, z], "open": deg, "ratio", "gear": [y, z], "C": [x, y, z], "hy"},
//    "parts": [{name, label, color, moving, gear, tur ("yaw" | "pitch" | ""), v: [offset, count], i: [offset, count]}]}
// padded to 4 bytes, then the float32 xyz positions and uint32 indices the header points into.
// SPDX-License-Identifier: Apache-2.0

const MAGIC = 0x314d4c48;   // "HLM1" little-endian

function b64bytes(s) {
  const bin = atob(s);
  const u = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
  return u;
}

// The preview HTML: `var PARTS=[...],CFG={...};`
export function partsFromPreviewHtml(html) {
  const a = html.indexOf('PARTS=[');
  const c = html.indexOf('],CFG=', a);
  if (a < 0 || c < 0) throw new Error('this file is not the helmet preview page (no PARTS / CFG)');
  const parts = JSON.parse(html.slice(a + 6, c + 1));
  const end = html.indexOf(';', c);
  const cfg = JSON.parse(html.slice(c + 6, end));
  return {
    cfg,
    parts: parts.map((p) => ({
      name: p.name, label: p.label, color: p.color, moving: !!p.moving, gear: !!p.gear, tur: p.tur || '',
      v: new Float32Array(b64bytes(p.v).buffer), i: new Uint32Array(b64bytes(p.i).buffer),
    })),
  };
}

export function encodeModel(model) {
  let off = 0;
  const head = { cfg: model.cfg, parts: [] };
  for (const p of model.parts) {
    const v = [off, p.v.length];
    off += p.v.length * 4;
    const i = [off, p.i.length];
    off += p.i.length * 4;
    head.parts.push({ name: p.name, label: p.label, color: p.color, moving: p.moving, gear: !!p.gear, tur: p.tur || '', v, i });
  }
  const json = new TextEncoder().encode(JSON.stringify(head));
  const start = (8 + json.length + 3) & ~3;
  const out = new Uint8Array(start + off);
  const dv = new DataView(out.buffer);
  dv.setUint32(0, MAGIC, true);
  dv.setUint32(4, json.length, true);
  out.set(json, 8);
  out.fill(32, 8 + json.length, start);
  let at = start;
  for (const p of model.parts) {
    out.set(new Uint8Array(p.v.buffer, p.v.byteOffset, p.v.byteLength), at);
    at += p.v.byteLength;
    out.set(new Uint8Array(p.i.buffer, p.i.byteOffset, p.i.byteLength), at);
    at += p.i.byteLength;
  }
  return out;
}

export function decodeModel(buf) {
  const dv = new DataView(buf);
  if (buf.byteLength < 8 || dv.getUint32(0, true) !== MAGIC) throw new Error('not a helmet_model.bin');
  const n = dv.getUint32(4, true);
  const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 8, n)));
  const start = (8 + n + 3) & ~3;
  return {
    cfg: head.cfg,
    parts: head.parts.map((p) => ({
      name: p.name, label: p.label, color: p.color, moving: p.moving, gear: !!p.gear, tur: p.tur || '',
      v: new Float32Array(buf, start + p.v[0], p.v[1]),
      i: new Uint32Array(buf, start + p.i[0], p.i[1]),
    })),
  };
}
