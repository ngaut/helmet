"""头型与“头外 d 毫米”等距面（主壳、护杠、内衬间隙的几何基础）。

头模：MakeHuman 基础网格（CC0），按头宽 155、头长 185、耳孔到头顶 128 缩放；坐标：
x 向右、y 向上、z 向前，原点在两侧耳孔连线中点。
head/D.npy 是去耳头型的无符号距离场（1.5 mm 网格），任意 d 的等距面都从它取。
"""
import math
import os

import numpy as np
import trimesh
from manifold3d import Manifold, Mesh

HERE = os.path.dirname(os.path.abspath(__file__))
HD = os.path.join(HERE, 'head')
CACHE = os.path.join(HERE, 'build', 'cache')        # 等距面、壳面网格的缓存（可以整个删掉，下次自动重算）
os.makedirs(CACHE, exist_ok=True)
_D = None
_LO = None
_H = None
_cache = {}
FIELD = 'D'          # 'D' = 去耳头型的距离场；'Dc' = 闭运算后的


_FIELDS = {}


def use_field(name):
    """切换默认距离场。"""
    global FIELD
    FIELD = name


def _field(name=None):
    global _LO, _H
    name = name or FIELD
    if name not in _FIELDS:
        f_ = os.path.join(HD, name + '.npy')
        if os.path.exists(f_):
            _FIELDS[name] = np.load(f_).astype(np.float32)
        else:                                            # 打包版：float16 压缩（等距面精度约 0.02 mm）
            _FIELDS[name] = np.load(os.path.join(HD, name + '.npz'))['a'].astype(np.float32)
        g = np.load(os.path.join(HD, 'grid.npy'))
        _LO, _H = g[0], float(g[1][0])
    return _FIELDS[name], _LO, _H


def dist(pts, field=None):
    """离头型表面的距离（三线性插值）；pts (n,3)；field 选距离场（默认 FIELD）。"""
    D, lo, h = _field(field)
    q = (np.atleast_2d(pts) - lo) / h
    i = np.clip(np.floor(q).astype(int), 0, np.array(D.shape) - 2)
    f = np.clip(q - i, 0, 1)
    out = 0
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                w = (f[:, 0] if dx else 1 - f[:, 0]) * (f[:, 1] if dy else 1 - f[:, 1]) * (f[:, 2] if dz else 1 - f[:, 2])
                out = out + w * D[i[:, 0] + dx, i[:, 1] + dy, i[:, 2] + dz]
    return out


def normal(pts, e=0.75, field=None):
    """等距面外法线 = 距离场梯度。"""
    pts = np.atleast_2d(pts).astype(float)
    g = np.zeros_like(pts)
    for k in range(3):
        d = np.zeros(3); d[k] = e
        g[:, k] = dist(pts + d, field) - dist(pts - d, field)
    return g / np.linalg.norm(g, axis=1, keepdims=True)


CENTER = np.array([0.0, 30.0, 0.0])   # 从这里往外打射线找等距面（头内一点，上半部分都是星形）


def surf_point(direction, d, origin=CENTER, field=None):
    """从 origin 沿 direction 找到离头 d 的那一点（最外那一次穿过）和外法线。"""
    o = np.asarray(origin, float); u = np.asarray(direction, float); u = u / np.linalg.norm(u)
    ts = np.arange(0, 260, 1.0)
    v = dist(o + ts[:, None] * u, field) - d
    idx = np.where((v[:-1] < 0) & (v[1:] >= 0))[0]
    if len(idx) == 0:
        raise ValueError('ray misses offset surface')
    a, b = ts[idx[-1]], ts[idx[-1] + 1]
    for _ in range(30):
        m = (a + b) / 2
        if dist(o + m * u, field)[0] - d < 0: a = m
        else: b = m
    q = o + (a + b) / 2 * u
    return q, normal(q, field=field)[0]


def project(pt, d, origin=CENTER, field=None):
    """把点沿从 origin 出发的射线投到离头 d 的等距面上。"""
    return surf_point(np.asarray(pt, float) - np.asarray(origin, float), d, origin, field)


def _to_manifold(tm):
    return Manifold(Mesh(vert_properties=np.asarray(tm.vertices, np.float32), tri_verts=np.asarray(tm.faces, np.uint32)))


def offset_solid(d, smooth=True, field=None):
    """离头型 d 以内的实体（等距面包起来的那一块，不含里面的反向面）。结果缓存成 head/off_<场>_<d>.stl。"""
    field = field or FIELD
    key = (field, round(float(d), 2))
    if key in _cache:
        return _cache[key]
    fn = os.path.join(CACHE, f'off{"" if field == "D" else "_" + field}_{key[1]:g}.stl')
    if os.path.exists(fn):
        tm = trimesh.load(fn)
    else:
        from skimage import measure
        D, lo, h = _field(field)
        v, f, _, _ = measure.marching_cubes(D, level=float(d), spacing=(h, h, h))
        tm = trimesh.Trimesh(v + lo, f)
        comps = tm.split(only_watertight=True)
        tm = max(comps, key=lambda c: np.prod(c.extents))
        if smooth:
            trimesh.smoothing.filter_taubin(tm, lamb=0.5, nu=-0.53, iterations=10)
        if tm.volume < 0:
            tm.invert()
        tm.export(fn)
    m = _to_manifold(tm)
    _cache[key] = m
    return m


def head_mesh(ears=True):
    return trimesh.load(os.path.join(HD, 'head_full_smooth.stl' if ears else 'head_noear_smooth.stl'))


def head_solid(ears=True):
    return _to_manifold(head_mesh(ears))


def torso_mesh():
    return trimesh.load(os.path.join(HD, 'torso.stl'))


# 眼睛（瞳孔中心，双眼）；耳屏 / 耳孔就是原点
EYES = [np.array([s * 30.8 * 155 / 150, (7.284 - 7.15) * 100 * 128 / 134, (1.245 - 0.46) * 100 * 185 / 192]) for s in (-1, 1)]
NECK_PIVOTS = (np.array([0, -16.7, -28.8]), np.array([0, -105.0, -40.0]))   # 寰枕关节、颈根（低头仰头各分一半）


def neck_move(X, deg):
    """头相对躯干转 deg 度（正 = 低头，负 = 仰头），一半在颈根、一半在寰枕。"""
    a = math.radians(deg) / 2
    c, s = math.cos(a), math.sin(a)
    R = np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
    up, lo = NECK_PIVOTS
    X = (np.asarray(X) - lo) @ R.T + lo
    return (X - up) @ R.T + up
