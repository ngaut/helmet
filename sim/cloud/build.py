"""Build the web simulator for Vercel into dist/ (vercel.json runs this).

    python3 sim/cloud/build.py [dist]

The page is the same as the one the Mac's Jarvis serves (server/jarvis/sim_web), with cloud.js
loaded first: it stands in for the Jarvis server, with the model behind api/*.mjs. The helmet's
3D model is built from the CAD parts when numpy and trimesh are there (else the page asks for one).
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "server/jarvis/sim_web"
HERE = Path(__file__).resolve().parent
MARK = '<script src="vendor/three.min.js"></script>'


def build(out):
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(WEB, out)
    html = (out / "index.html").read_text()
    if MARK not in html:
        raise SystemExit("index.html changed: cannot find where to load cloud.js")
    html = html.replace(MARK, '<script src="jarvis_link.js"></script>\n<script src="cloud.js"></script>\n' + MARK, 1)
    html = html.replace("<title>Helmet simulator</title>", "<title>Helmet simulator (web)</title>", 1)
    (out / "index.html").write_text(html)
    for f in (ROOT / "sim/web/jarvis_link.js", HERE / "cloud.js", HERE / "jarvis.json"):
        shutil.copy(f, out / f.name)
    model = out / "helmet_model.bin"
    r = subprocess.run([sys.executable, str(ROOT / "sim/web/build_model.py"), str(ROOT / "cad"), str(model)],
                       capture_output=True, text=True)
    print("helmet model:", f"{model.stat().st_size / 1e6:.1f} MB" if r.returncode == 0 and model.exists()
          else "not built (" + (r.stderr.strip().splitlines() or ["?"])[-1] + "): the page asks for one")
    print(f"built {out}")


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else ROOT / "dist")
