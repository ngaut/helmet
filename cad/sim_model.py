"""The helmet model for the web simulator: build/preview.html (preview.py) → the simulator's
helmet_model.bin form (server/jarvis/sim_web/model.js), gzipped into
server/jarvis/sim_web/helmet_model.bin.gz. Jarvis serves it until someone drops a newer model on
the simulator page.   python3 sim_model.py [build/preview.html]"""
import base64, gzip, json, os, struct, sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, '..', 'server', 'jarvis', 'sim_web', 'helmet_model.bin.gz')


def convert(html):
    a = html.index('PARTS=['); c = html.index('],CFG=', a)
    parts = json.loads(html[a + 6:c + 1])
    end = html.index(';', c)
    cfg = json.loads(html[c + 6:end])
    head, blobs, off = {'cfg': cfg, 'parts': []}, [], 0
    for p in parts:
        v, i = base64.b64decode(p['v']), base64.b64decode(p['i'])
        head['parts'].append({'name': p['name'], 'label': p['label'], 'color': p['color'], 'moving': bool(p.get('moving')),
                              'gear': bool(p.get('gear')), 'tur': p.get('tur') or '',
                              'v': [off, len(v) // 4], 'i': [off + len(v), len(i) // 4]})
        blobs += [v, i]; off += len(v) + len(i)
    js = json.dumps(head, ensure_ascii=False, separators=(',', ':')).encode()
    start = (8 + len(js) + 3) & ~3
    return struct.pack('<II', 0x314d4c48, len(js)) + js + b' ' * (start - 8 - len(js)) + b''.join(blobs)


if __name__ == '__main__':
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, 'build', 'preview.html')
    data = convert(open(src, encoding='utf-8').read())
    with open(OUT, 'wb') as f:
        f.write(gzip.compress(data, 9, mtime=0))
    print(f'helmet model: {len(data) / 1e6:.1f} MB, gzipped {os.path.getsize(OUT) / 1e6:.1f} MB → {os.path.relpath(OUT)}')
