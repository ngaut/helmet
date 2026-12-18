"""头（带鼻子、不带耳朵）凸包的距离场：透明面罩片、面罩眉框、下颌护板用它，前脸是一整块顺滑的凸面（鼻子不鼓包）。
只在 z > -10、y < 80 这一块算（面罩和下颌护板都在这里），其余位置抄 Dc。输出 head/Dh.npy。"""
import numpy as np, trimesh, os
from scipy.spatial import cKDTree
HD = os.path.dirname(os.path.abspath(__file__))
Dc = np.load(os.path.join(HD, 'Dc.npy'))
lo, hh = np.load(os.path.join(HD, 'grid.npy')); h = float(hh[0])
head = trimesh.load(os.path.join(HD, 'head_noear_smooth.stl'))
hull = head.convex_hull
pts, _ = trimesh.sample.sample_surface_even(hull, 500000)
tree = cKDTree(pts)
nx, ny, nz = Dc.shape
xs = lo[0] + np.arange(nx) * h; ys = lo[1] + np.arange(ny) * h; zs = lo[2] + np.arange(nz) * h
jy = np.where(ys < 80)[0]; kz = np.where(zs > -10)[0]
G = np.stack(np.meshgrid(xs, ys[jy], zs[kz], indexing='ij'), -1).reshape(-1, 3)
# 凸包外面：所有面的平面距离最大值 > 0
from scipy.spatial import Delaunay
tri = Delaunay(hull.vertices)
outside = tri.find_simplex(G) < 0
d = np.zeros(len(G), np.float32)
dd, _ = tree.query(G[outside], workers=-1)
d[outside] = dd
Dh = Dc.copy()
Dh[np.ix_(np.arange(nx), jy, kz)] = d.reshape(nx, len(jy), len(kz))
np.save(os.path.join(HD, 'Dh.npy'), Dh)
print('Dh saved', outside.mean())
