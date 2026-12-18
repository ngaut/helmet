"""闭运算距离场：把头型先往外胀 RHO、再往回缩 RHO（填平鼻子两侧、眼窝、颈后这些凹处），
再量“离闭运算后的头”的距离。面罩、主壳都从这个场取等距面：表面顺滑，鼻子那里不鼓包。输出 head/Dc.npy（同 D.npy 网格）。"""
import numpy as np, trimesh, os
from scipy.spatial import cKDTree
from skimage import measure
HD = os.path.dirname(os.path.abspath(__file__))
RHO = 50.0
D = np.load(os.path.join(HD, 'D.npy')).astype(np.float32)
lo, hh = np.load(os.path.join(HD, 'grid.npy'))
h = float(hh[0])
v, f, _, _ = measure.marching_cubes(D, RHO, spacing=(h, h, h))
tm = trimesh.Trimesh(v + lo, f)
tm = max(tm.split(only_watertight=False), key=lambda c: np.prod(c.extents))
pts, _ = trimesh.sample.sample_surface_even(tm, 600000)
tree = cKDTree(pts)
inside = D < RHO
idx = np.argwhere(inside)
P = lo + idx * h
E, _ = tree.query(P, workers=-1)
Dc = D.copy()
Dc[inside] = (RHO - E).astype(np.float32)
Dc = np.maximum(Dc, 0)          # 头里面（闭运算后的实体内部）取 0：等距面只用 d > 0 的
np.save(os.path.join(HD, 'Dc.npy'), Dc)
print('Dc saved', Dc.shape)
