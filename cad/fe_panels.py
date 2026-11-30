"""大平面板受压：拇指用力按在最大的几块平面板中间（50 N，Ø16 的面积上），看板凹多少、应力多大。
体素有限元（1 mm 六面体，E 取 PAHT-CF 层间模量 2180 MPa），模型：主壳 y ≥ 0 的部分，y < 8 那一圈固定。
注意：2 mm 壁只有 2 层单元，弯曲偏硬——凹陷和应力是偏小的估计，旁边给出简支圆板的解析值当上限。

    PYTHONPATH=. python3 fe_panels.py      # → build/reports/fe_panels.txt（不通过返回非 0）
"""
import sys, os, math, numpy as np, trimesh
from scipy.spatial import cKDTree
import helmet as H, headform as HF
from fe_solver import voxelize, solve
P = H.P
HERE = os.path.dirname(os.path.abspath(__file__))
t = trimesh.load(os.path.join(HERE, 'parts', 'shell.stl'))
c = HF._to_manifold(t) ^ H.box(-300, 300, 0, 300, -300, 300)
h = 1.0
occ, grid = voxelize(c, h)
so, w = P['shell_out'], P['wall']
N, C = H.facet_planes(P)
S = H.to_trimesh(HF.offset_solid(so)).vertices
S = S[H.rim_keep(P, S) & ~H.in_opening(P, S)]
u = S - HF.CENTER; u /= np.linalg.norm(u, axis=1, keepdims=True); nu = u @ N.T
tt = np.where(nu > 1e-6, (C - N @ HF.CENTER) / np.where(nu > 1e-6, nu, 1), np.inf)
k = tt.argmin(1); Fp = HF.CENTER + u * tt.min(1)[:, None]
pan = []
for i in range(len(N)):
    p_ = Fp[k == i]
    if len(p_) < 50 or p_[:, 1].mean() < 45:
        continue
    q = p_ - p_.mean(0); _, _, vt = np.linalg.svd(q, full_matrices=False)
    a, b = np.ptp(q @ vt[0]), np.ptp(q @ vt[1])
    cen = p_.mean(0); cen = cen - N[i] * (cen @ N[i] - C[i])
    pan.append((min(a, b), max(a, b), cen, N[i]))
import json as _js
_vp = _js.load(open('build/visor_params.json')); _Y0, _Z0 = P['pivot']; _P1 = _vp['PT'] + P['open_deg']
pan = [e for e in pan if not ((_vp['FO'] - 1 <= math.degrees(math.atan2(e[2][1] - _Y0, e[2][2] - _Z0)) <= _P1 + 1) and abs(e[2][0]) <= 92)]   # 额头 / 头顶前半是同心落位皮，不是平面板（单独一个工况）
pan.sort(key=lambda e: -e[0] * e[1])
sel = []
for e in pan:                                              # 最大的 3 块（左右对称的只取 x ≥ 0 那块）
    if e[2][0] > -1.0 and len(sel) < 3:
        sel.append(e)
FORCE = 50.0
def mk(cen, n):
    def f(nodes, F):
        d = nodes - cen
        s_ = (np.linalg.norm(d - np.outer(d @ n, n), axis=1) < 8.0) & (np.abs(d @ n) < 1.2)
        idx = np.where(s_)[0]; assert len(idx), 'empty patch'
        for a_ in range(3):
            F[3 * idx + a_] += -FORCE * n[a_] / len(idx)
    return f
loads = {f'按第 {j + 1} 大的板中间（{e[1]:.0f} × {e[0]:.0f} mm，中心 {e[2].round(0).tolist()}）': mk(e[2], e[3]) for j, e in enumerate(sel)}
_d = _js.load(open('data/visor_rin.json')); _r = max(float(np.interp(0.0, _d['x'], _d['R'])), 105.0) - 2.5; _ph = math.radians(46.0)
_n = np.array([0.0, math.sin(_ph), math.cos(_ph)]); _c = np.array([0.0, _Y0, _Z0]) + _n * _r
loads[f'按同心落位皮正中（额头上方 46°，中心 {_c.round(0).tolist()}）'] = mk(_c, _n)
sel.append((60.0, 120.0, _c, _n))                       # 落位皮不是平板，解析上限按 60 mm 跨度给个参考

res, ec, fixed, npos = solve(occ, grid, h, lambda n: n[:, 1] < 8.0, loads)
dfix = cKDTree(npos[fixed]).query(ec)[0]
out = [f'## 大平面板受压（{FORCE:.0f} N 按在 Ø16 上；{occ.sum()} 个 1 mm 体素；y < 8 固定）']
D_ = H.STRUCT['E_z'] * w ** 3 / (12 * (1 - 0.39 ** 2))
G = []
for (name, lf), e in zip(loads.items(), sel):
    vm, uu, n = res[name]
    um = np.linalg.norm(uu.reshape(-1, 3), axis=1).max()
    dl = np.linalg.norm(ec - e[2], axis=1)
    ok = (dfix > 6.0) & (dl > 10.0)                        # 去掉加载面积里面（压头底下是压应力峰）
    sm = vm[ok].max()
    a_ = e[0] / 2
    w_an = FORCE * a_ ** 2 * (3 + 0.39) / (16 * math.pi * D_ * (1 + 0.39))
    out.append(f'  {name}：凹 {um:.2f} mm，压头外面最大 {sm:.1f} MPa；简支圆板（直径 = 板的短边）解析上限：凹 {w_an:.1f} mm')
    G.append((name, um, sm))
KS, KU = H.fe_wall_factor()
G = [(n_, u_, s_) if '落位皮' in n_ else (n_, u_ * KU, s_ * KS) for n_, u_, s_ in G]   # 落位皮固定 2.4 mm 厚（build.py TK），不跟壁厚走，不乘
out.append(f'## 关卡（平面板壁 {P["wall"]} mm：应力 ×{KS:.2f}、凹陷 ×{KU:.2f}；落位皮 2.4 mm 不乘，见 helmet.fe_wall_factor）')
bad = 0
for name, um, sm in G:
    ok_ = um <= 3.0 and sm <= H.fe_gates()[1]
    bad += not ok_
    out.append(f'  {"通过" if ok_ else "不通过"}  {name}：凹 {um:.2f} mm、{sm:.1f} MPa（要求 凹 ≤ 3 mm、应力 ≤ {H.fe_gates()[1]:.1f} MPa（偶尔用力按，只要求不坏、不明显塌））')
out.append(f'  共 {len(G)} 项，不通过 {bad} 项')
open(os.path.join(HERE, 'build/reports/fe_panels.txt'), 'w', encoding='utf-8').write('\n'.join(out) + '\n')
print('\n'.join(out))
sys.exit(1 if bad else 0)
