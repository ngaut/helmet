"""下颌护杠和下巴带强度：体素有限元（1 mm 六面体，PA12 E = 1800 MPa、ν = 0.39），求解器在 fe_solver.py。
模型：主壳眉毛高度（y 40）以下整圈（两侧耳部模块 + 护杠插座 + 耳座 + 耳后穿带座 + 后脑）+ 装好的可拆护杠，y 40 截面固定（往上是壳顶，戴着时头顶由内衬顶住）。
护杠和主壳只在导轨 / 导槽那里连着（导轨按填满导槽建模 = 导槽四面都顶住、手拧螺丝拉住；护杠其他地方离主壳都放大到 ≥ 1.5 mm，不让它们在体素里粘上——不算接触，偏保守）。载荷是日常会遇到的：下巴带拉、手抓下颌戴 / 摘、
正面顶、两侧捏、低头时整盔挂在下巴带上晃。看护板本体、凸台根部、挂带环的最大 von Mises 应力和最大变形。

    PYTHONPATH=. python3 fe_chin.py      # → build/reports/fe_chin.txt（不通过返回非 0）

体素表面是台阶，尖角的应力偏高、只能做对比；关卡和面罩一样按受力件材料的层间抗拉强度取（helmet.fe_gates）：反复受力 1/3（≈ 疲劳极限，PAHT-CF 15.7 MPa），
只要求不断的工况 2/3（PAHT-CF 31.3 MPa）。以前 MJF PA12 是 16 / 32。
这不是摩托车 / 自行车头盔的认证意义上的下巴防护：2 mm PA12 壳不吸收冲击能量。
"""
import sys, os, numpy as np
from scipy.spatial import cKDTree
import helmet as H
from fe_solver import voxelize, solve

P = H.P
h = 1.0
import trimesh as _tm
from manifold3d import Manifold as _M, Mesh as _Me
_t = _tm.load('parts/shell.stl')
c = _M(_Me(vert_properties=np.asarray(_t.vertices, np.float32), tri_verts=np.asarray(_t.faces, np.uint32))) ^ H.box(-300, 300, -300, 40, -300, 300)
if P.get('chin_detach'):
    _d0 = dict(H.DOCK)
    H.DOCK.update(trim=81.5, rail_y=(_d0['rail_y'][0] - _d0['clr'], _d0['rail_y'][1] + _d0['clr']), rail_x1=_d0['groove_x1'], rail_z0=_d0['z_stop'])
    _bar = H.build_chin_bar(P)
    _bar = (_bar - H.HF._to_manifold(_tm.load('build/chin_sub.stl'))) + H.HF._to_manifold(_tm.load('build/chin_add.stl'))   # 上沿让开同心面罩 + 闭合挡边（build.py）
    H.DOCK.clear(); H.DOCK.update(_d0)
    # 护杠和主壳在导轨以外只隔 0.3–0.6 mm（小于体素），会在体素里粘上：有限元模型里把主壳往外胀 1.5 mm 从护杠上挖掉（导轨那段除外）
    _z = c ^ H.box(-120, 120, -100, -35, 0, 60)
    # 六面体单元只要角点挨着就连上：要胀 2.5 mm（26 个方向）才保证护杠和主壳的体素在导轨以外一个角点都不挨着（下面会验）
    _dirs = [np.array(v, float) for v in np.ndindex(3, 3, 3)]
    _dirs = [(v - 1) for v in _dirs]
    _dil = H.Manifold.batch_boolean([_z.translate(list(2.5 * v / (np.linalg.norm(v) or 1.0))) for v in _dirs], H.OpType.Add)
    _keep = H.Manifold()
    for _s in (-1, 1):
        _b = H.box(78, 92, H.DOCK['rail_y'][0] - 2.5, H.DOCK['rail_y'][1] + 2.5, 12, 41)
        _keep = _keep + (_b if _s > 0 else _b.mirror([1, 0, 0]))
    _barfe = _bar - (_dil - _keep)
    c = c + _barfe
occ, grid = voxelize(c, h)
print('voxels', occ.sum())
if P.get('chin_detach'):
    from matplotlib.path import Path as _Path
    from scipy.ndimage import binary_dilation as _bd
    def _vox_on(m):
        xs, ys, zs = grid; X, Y = np.meshgrid(xs, ys, indexing='ij'); pts = np.column_stack([X.ravel(), Y.ravel()])
        o = np.zeros(occ.shape, bool)
        for k, z in enumerate(zs):
            pl = m.slice(z).to_polygons()
            if pl:
                ins = sum(_Path(np.asarray(q)).contains_points(pts).astype(int) for q in pl)
                o[:, :, k] = (ins % 2 == 1).reshape(len(xs), len(ys))
        return o
    _B = _vox_on(_barfe) & occ
    _n_touch = int((_bd(_B, np.ones((3, 3, 3), bool)) & occ & ~_B & ~_bd(_vox_on(_keep), np.ones((3, 3, 3), bool))).sum())
    print('护杠和主壳在导轨以外挨着的体素', _n_touch)
    assert _n_touch == 0, '护杠和主壳的体素在导轨以外连上了'

ins_r = H.M3_INSERT
def axis_r(n, yy, zz):
    return np.hypot(n[:, 1] - yy, n[:, 2] - zz)

def fix_fn(n):
    return n[:, 1] >= 39.0                                    # 截面（眉毛高度以上是整个主壳顶，头顶由内衬顶着）


def patch(n, F, sel, f):
    idx = np.where(sel)[0]
    assert len(idx), 'empty load patch'
    for a in range(3):
        F[3 * idx + a] += f[a] / len(idx)

def strap_sel(n, sd):
    A, nn, sv, b, _ = H.strap_frame(P, sd)
    d = n - A
    ln, ls, lb = d @ nn, d @ sv, d @ b
    if P['strap'].get('on') == 'shell':                     # 带子绕过穿带座两槽之间的横梁
        ss = H.STRAP_SLOT
        return (np.abs(lb) < ss['slot'][0]) & (np.abs(ls) < ss['slot_s'] - ss['slot'][1] - 0.2) & (ln > -P['wall'] - 0.5) & (ln < ss['pad'] + 0.5)
    hw = P['strap']['width'] / 2 + 2.0
    return (ln > P['strap']['gap'] + 0.3) & (ln < P['strap']['gap'] + 4.6) & (np.abs(lb) < hw) & (np.abs(ls) < 5.0)


def strap_dir(sd):
    A, nn, sv, b, B = H.strap_frame(P, sd)
    t = B - A
    return t / np.linalg.norm(t)

def front(n, depth=4.0):
    m = (np.abs(n[:, 0]) < 12) & (n[:, 1] > -90) & (n[:, 1] < -60)
    zm = n[m, 2].max()
    return m & (n[:, 2] > zm - depth)

def bottom_front(n):
    m = (np.abs(n[:, 0]) < 15) & (n[:, 2] > 90)
    ym = n[m, 1].min()
    return m & (n[:, 1] < ym + 4)

def side(n, sd):
    m = (sd * n[:, 0] > 0) & (n[:, 1] < -60) & (n[:, 1] > -85) & (n[:, 2] > 60) & (n[:, 2] < 90)
    xm = (sd * n[m, 0]).max()
    return m & (sd * n[:, 0] > xm - 3)

def front_sel(n, sd):
    q, nn = H.strap_front_point(P, sd)
    d = n - q
    ax = d @ nn
    rad = np.linalg.norm(d - np.outer(ax, nn), axis=1)
    return (ax > -0.5) & (ax < H.STRAP_FRONT['depth'] + 0.5) & (rad < H.M3_INSERT + 1.6)


def front_dir(sd):
    q, nn = H.strap_front_point(P, sd)
    jy, jz = H.STRAP_FRONT['junction']
    J = np.array([sd * 48.0, jy, jz])
    t = J - q
    return t / np.linalg.norm(t)


def front_load(N):
    def f(n, F):
        for sd in (-1, 1):
            patch(n, F, front_sel(n, sd), N * front_dir(sd))
    return f


def strap_load(N):
    def f(n, F):
        for sd in (-1, 1):
            patch(n, F, strap_sel(n, sd), N * strap_dir(sd))
    return f

GF, GB = H.fe_gates()                     # 反复受力 / 只要求不断（PAHT-CF 层间 47 MPa 的 1/3、2/3）
loads = {
    '下巴带两侧各拉 75 N（系紧 + 剧烈甩头，约实际的 2 倍；反复受力）': (strap_load(75.0), GF),
    '下巴带两侧各拉 150 N（有人抓着带子拽 / 绊倒时头盔被掀；只要求不断）': (strap_load(150.0), GB),
    '下巴带两侧各拉 300 N（参考，不是关卡：摔倒——这不是防护头盔）': (strap_load(300.0), 1e9),
    'Y 形前带两侧各拉 75 N（耳前螺丝；反复受力）': (front_load(75.0), GF),
    'Y 形前带两侧各拉 150 N（只要求不断）': (front_load(150.0), GB),
    '手抓护杠正面往前下拉 60 N（拎着护杠拿头盔、拽一把）': (lambda n, F: patch(n, F, front(n), (0, -30, 52)), GF),
    '护杠正面往里顶 80 N（脸朝下放在桌上 / 撞到门框）': (lambda n, F: patch(n, F, front(n), (0, 0, -80)), GF),
    '护杠底边往上推 60 N（戴着用手往上托护杠 / 扶正头盔）': (lambda n, F: patch(n, F, bottom_front(n), (0, 60, 0)), GF),
    '两侧往里捏各 40 N': (lambda n, F: (patch(n, F, side(n, 1), (-40, 0, 0)), patch(n, F, side(n, -1), (40, 0, 0))), GF),
}

if os.environ.get('FE_ONLY'):
    loads = {k: v for k, v in loads.items() if any(t in k for t in os.environ['FE_ONLY'].split(','))}
res, ec, fixed, npos = solve(occ, grid, h, fix_fn, {k: v[0] for k, v in loads.items()})
# 薄壁修正（helmet.fe_wall_factor）只给主壳（1.8 mm 壁）的单元；护杠壁厚 wall + chin_in ≥ 3 mm，体素分得出来，不乘
KS, KU = H.fe_wall_factor()
if P.get('chin_detach'):                               # 单元中心就是体素中心：查上面体素化的护杠掩码 _B（射线法 contains 会吃光内存）
    _xs, _ys, _zs = grid
    _ix = np.clip(np.rint((ec[:, 0] - _xs[0]) / h).astype(int), 0, len(_xs) - 1)
    _iy = np.clip(np.rint((ec[:, 1] - _ys[0]) / h).astype(int), 0, len(_ys) - 1)
    _iz = np.clip(np.rint((ec[:, 2] - _zs[0]) / h).astype(int), 0, len(_zs) - 1)
    _inbar = _B[_ix, _iy, _iz]
else:
    _inbar = np.zeros(len(ec), bool)
KF = np.where(_inbar, 1.0, KS)
dfix = cKDTree(npos[fixed]).query(ec)[0]
out = [f'## 下颌护杠 + 下巴带体素有限元']
G = []
for name, (lf, lim) in loads.items():
    vm, u, n = res[name]
    vm = vm * KF                                         # 主壳单元乘薄壁系数
    F = np.zeros(3 * len(n)); lf(n, F); lp = np.where(np.abs(F.reshape(-1, 3)).sum(1) > 0)[0]
    dl = cKDTree(n[lp]).query(ec)[0]
    ok = (dfix > 6.0) & (dl > 4.0)                      # 去掉固定截面 6 mm 以内（截面夹死的假峰）和加载点紧挨着的体素
    i = np.where(ok)[0][np.argmax(vm[ok])]
    boss = ok & (np.abs(ec[:, 0]) > 60)
    ib = np.where(boss)[0][np.argmax(vm[boss])]
    body = ok & (np.abs(ec[:, 0]) < 60)
    io = np.where(body)[0][np.argmax(vm[body])]
    um = np.linalg.norm(u.reshape(-1, 3), axis=1).max()
    out.append(f'  {name}：最大 {vm[i]:.1f} MPa @ {ec[i].round(0).tolist()}；两侧（凸台 / 侧舱 / 挂带环）{vm[ib]:.1f} MPa，'
               f'正面护板 {vm[io]:.1f} MPa；最大变形 {um:.2f} mm')
    G.append((name, vm[i], lim, um))
    if os.environ.get('FE_DUMP'):
        np.save(f'/tmp/fechin_{len(G)}.npy', np.c_[ec, vm, ok])
    idx = np.where(ok)[0][np.argsort(-vm[ok])][:4000]
    hot = []
    for j in idx:
        if all(np.linalg.norm(ec[j] - ec[k]) > 25 for k in hot):
            hot.append(j)
        if len(hot) == 4:
            break
    out.append('      应力集中：' + '；'.join(f'{vm[j]:.1f} MPa @ {ec[j].round(0).tolist()}（{"护杠" if _inbar[j] else "主壳"}）' for j in hot))
G = [(n_, s_, l_, u_ * KU) for n_, s_, l_, u_ in G]
out.append(f'## 关卡（主壳壁 {H.P["wall"]} mm：主壳单元的应力已 ×{KS:.2f}（上面的数字都是修正后的），变形 ×{KU:.2f}；护杠 {H.P["wall"] + H.P["chin_in"]:.1f} mm 不乘，见 helmet.fe_wall_factor）')
for name, s, lim, um in G:
    if lim > 1e6:
        out.append(f'  参考  {name}：{s:.1f} MPa（PAHT-CF 层间抗拉约 {H.STRUCT['ts_z']:.0f} MPa、层内 {H.STRUCT['ts_xy']:.0f}，{"不会断" if s < H.STRUCT['ts_z'] else "层间可能开裂"}），变形 {um:.2f} mm')
        continue
    out.append(f'  {"通过" if s <= lim else "不通过"}  {name}：{s:.1f} MPa（要求 ≤ {lim:.1f} MPa），变形 {um:.2f} mm')
bad = sum(1 for g in G if g[1] > g[2])
G = [g for g in G if g[2] < 1e6]
out.append(f'  共 {len(G)} 项，不通过 {bad} 项')
print('\n'.join(out))
if not os.environ.get('FE_ONLY'):
    open('build/reports/fe_chin.txt', 'w', encoding='utf-8').write('\n'.join(out) + '\n')
sys.exit(1 if bad else 0)
