"""制造校验（FFF，自己的打印机；以前是嘉立创 MJF PA12）：成型尺寸、单一实体、封闭空腔、最薄壁抽样、贴脸锐棱。任何一项不过，以非零状态退出。"""
import glob, os, sys, math
import numpy as np, trimesh, trimesh
import helmet as H
from manifold3d import Manifold, Mesh
import headform as HF
P = H.P
here = os.path.dirname(os.path.abspath(__file__))
res, G = [], []
def say(s):
    print(s); res.append(s)
def gate(name, value, ok, need):
    G.append((name, value, ok, need))

parts = {}                                        # 读 parts/*.stl（构建时 clean() 已查空腔/碎片，记在 parts/clean_log.json）
import json
_log = json.load(open(os.path.join(here, 'parts', 'clean_log.json'))) if os.path.exists(os.path.join(here, 'parts', 'clean_log.json')) else {}
H.CLEAN_LOG.update(_log)
for f in sorted(glob.glob(os.path.join(here, 'parts', '*.stl'))):
    k = os.path.basename(f)[:-4]
    tm_ = trimesh.load(f)
    parts[k] = Manifold(Mesh(vert_properties=np.asarray(tm_.vertices, np.float32), tri_verts=np.asarray(tm_.faces, np.uint32)))
parts['option_plugin_plate_l'] = H.clean(H.build_plugin_plate_l(P))                 # 选配插件底板也按 MJF 校验
say(f'## 1 成型尺寸、实体、空腔（工艺：{P["process"]}，最大 {P["bed"]} mm）')
for k, m in parts.items():
    if k == 'visor_shield':
        continue
    tm = H.to_trimesh(m); ext = sorted(tm.extents); log = H.CLEAN_LOG.get(k, {})
    fits = all(e <= b for e, b in zip(ext, sorted(P['bed'])))
    ok = fits and tm.is_watertight and sum(abs(b.volume()) > 1.0 for b in m.decompose()) == 1 and not log.get('voids') and not log.get('dropped')
    if not ok: say(f'  {k}: 尺寸 {np.round(ext, 1)} 实体 {sum(abs(b.volume()) > 1.0 for b in m.decompose())} 封闭空腔 {log.get("voids")} 碎片 {log.get("dropped")}')
    gate(f'{k} 可制造（尺寸/实体/空腔）', 'OK' if ok else '有问题', ok, '单一实体、无封闭空腔、在成型尺寸内')

say('## 2 最薄壁（按面积抽样；FFF 0.4 mm 喷嘴最少 2 道线 0.9 mm）')
np.random.seed(0)
FEATHER_FRAC = 0.02                    # 羽边（零件相交、倒角收尖处）不超过 2%：小盖板倒角占比天然高，实测最大 1.2%
WALL_MIN, THIN_FRAC = 0.9, 0.01        # FFF（0.4 mm 喷嘴、0.45 mm 线宽）最少 2 道线 = 0.9 mm（MJF 时是 1.0）；小于它的面积不超过该零件表面积的 1%（零件贴着主壳的收边、倒角根部会有一点）
EXCEPT = {'option_well_plug': (0.015, '盖板两侧边和插头侧面之间有 < 0.6 mm 的薄翅，FFF 切片时打不出来，不影响')}   # 已知、可以接受的例外：零件名 → (限值, 理由)
for k, m in parts.items():
    if k in ('visor_skin', 'visor_shield'): continue      # 透明面罩片是 2 mm PETG 热压，不打印
    tm = H.to_trimesh(m)
    # 按面积在表面上均匀撒点（随机抽三角形再按面积加权的话，大三角形多的零件方差大、读数偏低）
    # 同时把"薄"分成两种：对面那一面朝向相反（两面近似平行）才是真的薄壁；另一种是零件相交处的羽边（楔形收尖），
    # 打印时只是棱不锐，不是一片薄板。两种分别报、分别设关。
    c, fi = trimesh.sample.sample_surface(tm, 20000); n = tm.face_normals[fi]
    o = c - n * 0.01
    d = np.full(len(o), np.nan); hn = np.zeros(len(o))
    for s0 in range(0, len(o), 400):                       # 分批打射线（没有 embree，整批在大零件上会吃光内存）
        loc, ri, ti = tm.ray.intersects_location(o[s0:s0 + 400], -n[s0:s0 + 400], multiple_hits=False)
        d[s0 + ri] = np.linalg.norm(loc - o[s0 + ri], axis=1); hn[s0 + ri] = (tm.face_normals[ti] * n[s0 + ri]).sum(1)
    ok_ = ~np.isnan(d)
    thin = ok_ & (d < WALL_MIN) & (hn < -0.7)
    feather = ok_ & (d < WALL_MIN) & (hn >= -0.7)
    frac = thin.sum() / ok_.sum(); ffrac = feather.sum() / ok_.sum()
    say(f'  {k:22s} 最薄 {np.nanmin(d):.2f} mm，< {WALL_MIN} mm 的平行薄壁 {100 * frac:.2f}%，羽边 {100 * ffrac:.2f}%' + (f'（例如 {np.round(c[thin][np.argsort(d[thin])[:2]], 0).tolist()}）' if thin.any() else ''))
    gate(f'{k} 羽边面积', f'{100 * ffrac:.2f}%', ffrac <= max(FEATHER_FRAC, EXCEPT.get(k, (0, ''))[0]), f'≤ {100 * max(FEATHER_FRAC, EXCEPT.get(k, (0, ""))[0]):.0f}%')
    lim, why = EXCEPT.get(k, (THIN_FRAC, ''))
    gate(f'{k} 薄壁面积', f'{100 * frac:.2f}%', frac <= lim, f'≤ {100 * lim:.0f}%' + (f'（例外：{why}）' if why else ''))

say('## 3 贴脸锐棱（离头 20 mm 以内、从棱到头没有遮挡、转角 > 75° 的凸棱总长；只算没有内衬盖住的皮肤：脸和壳下沿以下）')
head = HF.head_mesh(True).simplify_quadric_decimation(face_count=40000)   # 真人头模
tot = 0.0
for k, m in parts.items():
    if k == 'visor_shield' or k.startswith('tool_'):          # 热压阳模是工具，不戴在头上
        continue
    tm = H.to_trimesh(m)
    ang, conv, e = tm.face_adjacency_angles, tm.face_adjacency_convex, tm.face_adjacency_edges
    sel = (ang > np.radians(75)) & conv
    v = tm.vertices; mid = (v[e[sel, 0]] + v[e[sel, 1]]) / 2; L = np.linalg.norm(v[e[sel, 0]] - v[e[sel, 1]], axis=1)
    keep = np.abs(mid[:, 0]) > 0.6 if k.startswith('shell') else np.ones(len(mid), bool)
    q, dist, _ = trimesh.proximity.closest_point(head, mid)
    # 壳贴着头（头外 18 mm），壳里全是 8 mm 内衬，硬件的棱碰不到皮肤；只算没有内衬盖着的皮肤：脸（面部开口）和壳下沿以下
    import helmet as _H
    bare = _H.in_face(_H.P, q, grow=10.0) | (q[:, 1] < _H.rim_y(_H.P, q) + 5.0)
    near = np.where((dist < 20) & keep & bare)[0]
    if len(near):
        dd = q[near] - mid[near]; dl = np.linalg.norm(dd, axis=1); dd /= dl[:, None]
        o = mid[near] + dd * 0.25
        blocked = np.zeros(len(near), bool)
        for s0 in range(0, len(o), 400):
            locs, ri, _ = tm.ray.intersects_location(o[s0:s0 + 400], dd[s0:s0 + 400], multiple_hits=False)
            for j, r_ in enumerate(ri):
                if np.linalg.norm(locs[j] - o[s0 + r_]) < dl[s0 + r_] - 0.3: blocked[s0 + r_] = True
        tot += L[near[~blocked]].sum()
say(f'  合计 {tot:.0f} mm')
gate('贴脸锐棱总长', f'{tot:.0f} mm', tot <= 500, '≤ 500 mm（剩下的是拼接片、孔边的几毫米短棱和外罩片边）')

say('## 3b 面罩片热压阳模的倒扣（片子从模上往前 +z 取下：模面上被上面挡住的面积）')
bk = os.path.join(here, 'parts', 'tool_shield_buck.stl')
if os.path.exists(bk):
    b = trimesh.load(bk)
    c_, n_, a_ = b.triangles_center, b.face_normals, b.area_faces
    z0 = b.bounds[0, 2]
    outer = np.where(((n_ * (c_ - np.array([0, c_[:, 1].mean(), 0]))).sum(1) > 0) & (c_[:, 2] > z0 + 1.0))[0]
    hit = np.zeros(len(outer), bool)
    for s0 in range(0, len(outer), 400):
        idx = outer[s0:s0 + 400]
        loc, ri, _ = b.ray.intersects_location(c_[idx] + n_[idx] * 0.05, np.tile([0, 0, 1.0], (len(idx), 1)), multiple_hits=False)
        hit[s0 + ri] = True
    # 修边刻线（0.6 mm 深的半圆槽）在斜坡上本来就有小倒扣，片子只压出印、不卡模：离刻线 1.2 mm 以内的面不算
    from scipy.spatial import cKDTree
    shd = trimesh.load(os.path.join(here, 'parts', 'visor_shield.stl'))
    g_, t_ = P['shield_t']
    _r = shd.triangles_center - np.array([0.0, 0.0, 40.0])
    fin = np.where((shd.face_normals * _r).sum(1) < -0.3 * np.linalg.norm(_r, axis=1))[0]   # 面罩片内表面（法线朝头）
    fin2 = np.where(HF.dist(shd.triangles_center, field=H.FACE) < P['visor_in'] + P['wall'] + g_ + t_ / 2)[0]
    ents = [e for f_ in (fin, fin2) if len(f_) for e in shd.submesh([f_], append=True).outline().discrete if len(e) >= 10]   # 两种挑法的轮廓都算刻线
    ol = np.vstack([np.linspace(a0, b0, 8) for e in ents for a0, b0 in zip(e[:-1], e[1:])])
    near = cKDTree(ol).query(c_[outer[hit]])[0] < 1.2
    ua = a_[outer[hit]][~near].sum() / 100
    say(f'  被挡住的模面 {ua:.2f} cm²（刻线两侧 {a_[outer[hit]][near].sum() / 100:.2f} cm² 不算）')
    gate('热压阳模没有倒扣', f'{ua:.2f} cm²', ua <= 0.5, '≤ 0.5 cm²（只剩网格误差）')

say('## 4 关卡')
say('## 4 FFF 打印朝向、支撑、材料（只报告，不设关卡；66 个朝向里挑支撑最少的。支撑 = 朝下且离竖直 > 50° 的面）')
def _fib(n):
    i = np.arange(n) + 0.5; ph_ = np.arccos(1 - 2 * i / n); th_ = np.pi * (1 + 5 ** 0.5) * i
    return np.c_[np.cos(th_) * np.sin(ph_), np.sin(th_) * np.sin(ph_), np.cos(ph_)]
def _rot_to_z(u):
    u = u / np.linalg.norm(u); z = np.array([0, 0, 1.0]); v = np.cross(u, z); s_ = np.linalg.norm(v); c_ = u @ z
    if s_ < 1e-9: return np.eye(3) if c_ > 0 else np.diag([1, -1, -1])
    K = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + K + K @ K * ((1 - c_) / s_ ** 2)
def _orient(tm, up):
    R = _rot_to_z(up); V = tm.vertices @ R.T; N = tm.face_normals @ R.T
    fz = V[tm.faces][:, :, 2].min(1); z0 = V[:, 2].min()
    down = (N[:, 2] < -math.cos(math.radians(40))) & (fz > z0 + 0.4)
    cz = V[tm.faces][:, :, 2].mean(1)
    return (tm.area_faces[down] * -N[down, 2]).sum() / 100, (tm.area_faces[down] * -N[down, 2] * (cz[down] - z0)).sum() / 1000, float(np.ptp(V[:, 2]))
NAMES = {(0, 1, 0): '头顶朝上', (0, -1, 0): '头顶朝下', (0, 0, 1): '正面朝上', (0, 0, -1): '后脑朝上', (1, 0, 0): '左侧朝上', (-1, 0, 0): '右侧朝上'}
plan = {}
DIRS = np.r_[np.eye(3), -np.eye(3), _fib(60)]
for k, m in sorted(parts.items()):
    if k in ('visor_shield',): continue
    tm = H.to_trimesh(m)
    ev = [(d, _orient(tm, d)) for d in DIRS]
    d, (sa, sv, h) = min(ev, key=lambda t: t[1][1] + 0.2 * t[1][0])
    if k == 'shell':                     # 外表面要干净：头顶朝上，支撑全在里面（内衬盖住）
        d = np.array([0, 1.0, 0]); sa, sv, h = _orient(tm, d)
    if k.startswith(('servo_hub', 'visor_gear')):   # 齿轮：轴竖直，齿形全在层内打（精度和强度都最好）
        d, (sa, sv, h) = min([(np.array([sx, 0, 0.0]), _orient(tm, np.array([sx, 0, 0.0]))) for sx in (1.0, -1.0)], key=lambda t: t[1][1])
    near = min(NAMES, key=lambda q: -np.dot(q, d))
    desc = NAMES[near] if np.dot(near, d) > 0.97 else f'朝上方向 ({d[0]:+.2f}, {d[1]:+.2f}, {d[2]:+.2f})'
    mat = H.material_of(k)
    plan[k] = dict(material=mat, up=np.round(d, 3).tolist(), support_cm2=round(float(sa), 1), height_mm=round(h), grams=round(tm.volume / 1000 * H.density_of(k), 1))
    say(f'  {k:22s} {mat:9s} {plan[k]["grams"]:6.1f} g  {desc}，支撑 {sa:5.1f} cm²，高 {h:.0f} mm' + ('（实心算的；阳模按 4 圈墙、15–20% 填充打）' if k.startswith('tool_') else ''))
json.dump(plan, open(os.path.join(here, 'build/reports/print_plan.json'), 'w'), ensure_ascii=False, indent=1)

fail = [g for g in G if not g[2]]
for (n_, v_, ok_, need_) in G:
    if not ok_ or '例外' in need_:
        say(f'  {"通过" if ok_ else "不通过"}  {n_}：{v_}（要求 {need_}）')
say(f'  共 {len(G)} 项，不通过 {len(fail)} 项')
open(os.path.join(here, 'build/reports/check_mfg.txt'), 'w').write('\n'.join(res) + '\n')
sys.exit(1 if fail else 0)
