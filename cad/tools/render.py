"""棚拍渲染（headless Chromium + three.js，要 pip install playwright && playwright install chromium）：
    python3 tools/render.py out.png 'path.stl:#color[:rough[:metal[:alpha]]]' ... --views='yaw,pitch,dist,tx,ty,tz;...' [--flat=1] [--edges=1] [--size=900x700]
yaw/pitch in radians around target; y is up, +z is the helmet's front."""
import sys, os, json, base64, asyncio, io
import numpy as np, trimesh
args = [a for a in sys.argv[1:] if not a.startswith('--')]
opt = {a.split('=')[0]: a.split('=', 1)[1] for a in sys.argv[1:] if a.startswith('--')}
out = args[0]
W, Hh = map(int, opt.get('--size', '900x700').split('x'))
parts = []
for a in args[1:]:
    f, col, *rest = a.split(':')
    m = trimesh.load(f)
    if hasattr(m, 'geometry'):
        m = trimesh.util.concatenate(list(m.geometry.values()))
    rough = float(rest[0]) if len(rest) > 0 else 0.55
    metal = float(rest[1]) if len(rest) > 1 else 0.1
    alpha = float(rest[2]) if len(rest) > 2 else 1.0
    parts.append(dict(color=col, rough=rough, metal=metal, alpha=alpha,
                      v=base64.b64encode(m.vertices.astype(np.float32).tobytes()).decode(),
                      i=base64.b64encode(m.faces.astype(np.uint32).tobytes()).decode()))
flat = opt.get('--flat', '1') == '1'
edges = opt.get('--edges', '1') == '1'
html = """<html><body style="margin:0;background:#1d2024"><script src="three.min.js"></script><script>
const P=%s, FLAT=%s, EDGES=%s, W=%d, H=%d, FOV=%s;
const r=new THREE.WebGLRenderer({antialias:true,preserveDrawingBuffer:true});r.setSize(W,H);r.setClearColor(0x1d2024);
r.outputEncoding=THREE.sRGBEncoding;r.toneMapping=THREE.ACESFilmicToneMapping;r.toneMappingExposure=0.95;document.body.appendChild(r.domElement);
const sc=new THREE.Scene();const cam=new THREE.PerspectiveCamera(FOV,W/H,1,5000);
sc.add(new THREE.HemisphereLight(0xcfd8e6,0x15181c,0.55));
const k=new THREE.DirectionalLight(0xffffff,1.6);sc.add(k);const k2=new THREE.DirectionalLight(0x88aaff,0.55);sc.add(k2);const k3=new THREE.DirectionalLight(0xffd2a0,0.5);sc.add(k3);
function b(s,T){const x=atob(s),u=new Uint8Array(x.length);for(let i=0;i<x.length;i++)u[i]=x.charCodeAt(i);return new T(u.buffer)}
for(const p of P){let g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.BufferAttribute(b(p.v,Float32Array),3));g.setIndex(new THREE.BufferAttribute(b(p.i,Uint32Array),1));
 if(FLAT){g=g.toNonIndexed();} g.computeVertexNormals();
 const m=new THREE.MeshStandardMaterial({color:p.color,roughness:p.rough,metalness:p.metal,flatShading:FLAT,side:THREE.DoubleSide,transparent:p.alpha<1,opacity:p.alpha});
 const me=new THREE.Mesh(g,m);sc.add(me);
 if(EDGES&&p.alpha>=1){const e=new THREE.LineSegments(new THREE.EdgesGeometry(g,22),new THREE.LineBasicMaterial({color:0x000000,transparent:true,opacity:0.35}));sc.add(e);}}
window.setv=function(o){const t=new THREE.Vector3(o.t[0],o.t[1],o.t[2]);const d=o.dist;
 cam.position.set(t.x+d*Math.cos(o.pitch)*Math.sin(o.yaw),t.y+d*Math.sin(o.pitch),t.z+d*Math.cos(o.pitch)*Math.cos(o.yaw));cam.lookAt(t);
 const c=cam.position;k.position.set(c.x+300*Math.cos(o.yaw+0.9),c.y+400,c.z+300*Math.sin(o.yaw+0.9));
 k2.position.set(-c.x,c.y*0.3+50,-c.z);k3.position.set(c.x*0.3-200,c.y-300,c.z*0.3);
 r.render(sc,cam);return r.domElement.toDataURL('image/png')}
</script></body></html>""" % (json.dumps(parts), 'true' if flat else 'false', 'true' if edges else 'false', W, Hh, opt.get('--fov', '28'))
import tempfile
hp = os.path.join(tempfile.gettempdir(), 'render_%d.html' % os.getpid())
open(hp, 'w').write(html)
views = [list(map(float, v.split(','))) for v in opt.get('--views', '0.6,0.15,700,0,10,10').split(';')]
from playwright.async_api import async_playwright
from PIL import Image


async def main():
    async with async_playwright() as p:
        br = await p.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox', '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'])
        pg = await br.new_page(viewport={'width': W, 'height': Hh})
        await pg.route('**/three.min.js', lambda r: r.fulfill(path=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'three.min.js'), content_type='application/javascript'))
        await pg.goto('file://' + hp)
        await pg.wait_for_timeout(1500)
        ims = []
        for v in views:
            y, pi, d, tx, ty, tz = v
            dd = await pg.evaluate('o=>window.setv(o)', dict(yaw=y, pitch=pi, dist=d, t=[tx, ty, tz]))
            ims.append(Image.open(io.BytesIO(base64.b64decode(dd.split(',')[1]))))
        await br.close()
        n = len(ims); cols = 2 if n > 1 else 1; rows = (n + 1) // 2
        Wt = Image.new('RGB', (W * cols, Hh * rows))
        for k, im in enumerate(ims):
            Wt.paste(im, ((k % cols) * W, (k // cols) * Hh))
        Wt.save(out)
asyncio.run(main())
