# 读 MakeHuman CC0 基础网格，只要 body 组，取头颈部分，打印包围盒
import numpy as np, sys
V=[];F=[];grp=None
for ln in open(sys.argv[1]):
    if ln.startswith('v '): V.append([float(t) for t in ln.split()[1:4]])
    elif ln.startswith('g '): grp=ln.split()[1]
    elif ln.startswith('f ') and grp=='body':
        F.append([int(t.split('/')[0])-1 for t in ln.split()[1:]])
V=np.array(V); print('verts',len(V),'body faces',len(F), 'quads', sum(len(f)==4 for f in F))
used=np.unique(np.concatenate([np.array(f) for f in F]))
B=V[used]; print('body bbox', B.min(0).round(3), B.max(0).round(3))
np.save('V.npy',V); import pickle; pickle.dump(F,open('F.pkl','wb'))
# MakeHuman CC0 基础网格 → 头颈网格（毫米，原点 = 耳孔，y 上、z 前、x 右），按头宽 155 / 头长 185 / 耳孔到头顶 128 缩放
import numpy as np, pickle, trimesh
V=np.load('V.npy'); F=pickle.load(open('F.pkl','rb'))
EAR=(7.15,0.46)
sx=155/150.0; sz=185/192.0; sy=128/134.0
F=np.array(F)
cent=V[F].mean(1)
keep=cent[:,1]>5.95
Q=F[keep]
tri=np.vstack([Q[:,[0,1,2]],Q[:,[0,2,3]]])
P=np.c_[V[:,0]*100*sx, (V[:,1]-EAR[0])*100*sy, (V[:,2]-EAR[1])*100*sz]
m=trimesh.Trimesh(P,tri,process=True); m.remove_unreferenced_vertices()
print('head mesh',m.vertices.shape, m.bounds.round(1), 'watertight',m.is_watertight)
m.export('head_full.stl')
# 去耳朵：耳朵区域的点按周围头皮拟合的二次面压平
X=m.vertices.copy()
def ear_mask(X,side):
    return (side*X[:,0]>70)&(X[:,1]>-26)&(X[:,1]<24)&(X[:,2]>-20)&(X[:,2]<20)
for side in (1,-1):
    em=ear_mask(X,side)
    ring=(side*X[:,0]>60)&(X[:,1]>-45)&(X[:,1]<45)&(X[:,2]>-40)&(X[:,2]<40)&~em
    ring&= ~((side*X[:,0]>66)&(X[:,1]>-32)&(X[:,1]<30)&(X[:,2]>-26)&(X[:,2]<26))   # 耳根附近也不要
    y,z=X[ring,1],X[ring,2]
    A=np.c_[np.ones_like(y),y,z,y*y,y*z,z*z]
    c,*_=np.linalg.lstsq(A,side*X[ring,0],rcond=None)
    big=(side*X[:,0]>62)&(X[:,1]>-32)&(X[:,1]<30)&(X[:,2]>-26)&(X[:,2]<26)
    y,z=X[big,1],X[big,2]
    X[big,0]=side*(np.c_[np.ones_like(y),y,z,y*y,y*z,z*z]@c)
m2=trimesh.Trimesh(X,m.faces,process=False)
m2.export('head_noear.stl')
for yy in (60,30,0):
    s=m2.vertices[abs(m2.vertices[:,1]-yy)<2]
    print('noear y',yy,'x',s[:,0].min().round(1),s[:,0].max().round(1),'z',s[:,2].min().round(1),s[:,2].max().round(1))
s=m.vertices[abs(m.vertices[:,1]-0)<3]; print('full ear level x', s[:,0].max().round(1))
print('top', m.vertices[:,1].max().round(1))
import trimesh, numpy as np
def cap(m):
    m=m.copy()
    out=m.outline()
    V=list(m.vertices); F=list(m.faces)
    n=0
    for e in out.entities:
        idx=e.points
        if idx[0]==idx[-1]: idx=idx[:-1]
        P=out.vertices[idx]
        # map to mesh vertex ids
        from scipy.spatial import cKDTree
        t=cKDTree(m.vertices); _,vid=t.query(P)
        c=P.mean(0); ci=len(V); V.append(c)
        for a,b in zip(vid, np.roll(vid,-1)): F.append([a,b,ci])
        n+=1
    mm=trimesh.Trimesh(np.array(V),np.array(F),process=True)
    trimesh.repair.fix_normals(mm)
    return mm,n
for nm in ('head_full','head_noear'):
    m=trimesh.load(nm+'.stl'); mm,n=cap(m)
    print(nm,'loops',n,'watertight',mm.is_watertight,'vol',round(mm.volume/1000,0),'cm3')
    mm.export(nm+'_closed.stl')
# 头（细分平滑）+ 颈肩躯干（用于活动范围检查），毫米，原点耳孔
import numpy as np, pickle, trimesh
V=np.load('V.npy'); F=np.array(pickle.load(open('F.pkl','rb')))
EAR=(7.15,0.46); sx=155/150.0; sz=185/192.0; sy=128/134.0
P=np.c_[V[:,0]*100*sx,(V[:,1]-EAR[0])*100*sy,(V[:,2]-EAR[1])*100*sz]
cent=V[F].mean(1)
# 躯干：肩到胸（MH y 4.3–6.3），手臂去掉（|x|>2.3 dm）
keep=(cent[:,1]>4.3)&(cent[:,1]<6.6)&(abs(cent[:,0])<2.3)
Q=F[keep]; tri=np.vstack([Q[:,[0,1,2]],Q[:,[0,2,3]]])
t=trimesh.Trimesh(P,tri,process=True); t.remove_unreferenced_vertices()
print('torso bounds',t.bounds.round(0))
t.export('torso.stl')
for nm in ('head_full_closed','head_noear_closed'):
    m=trimesh.load(nm+'.stl')
    v,f=trimesh.remesh.subdivide_loop(m.vertices,m.faces,iterations=2)
    mm=trimesh.Trimesh(v,f,process=True); print(nm,'subdiv',len(mm.faces),'wt',mm.is_watertight,'bounds',mm.bounds.round(1))
    mm.export(nm.replace('_closed','_smooth')+'.stl')
# 去耳头型的等距外表面（无符号距离场 + marching cubes），取最外一层
import trimesh, numpy as np, sys
from scipy.spatial import cKDTree
from skimage import measure
m=trimesh.load('head_noear_smooth.stl')
pts,_=trimesh.sample.sample_surface_even(m, 400000)
tree=cKDTree(pts)
h=1.5
lo=m.bounds[0]-30; hi=m.bounds[1]+30
xs=np.arange(lo[0],hi[0],h); ys=np.arange(lo[1],hi[1],h); zs=np.arange(lo[2],hi[2],h)
G=np.stack(np.meshgrid(xs,ys,zs,indexing='ij'),-1).reshape(-1,3)
d,_=tree.query(G, workers=-1)
D=d.reshape(len(xs),len(ys),len(zs))
np.save('D.npy',D); np.save('grid.npy',np.array([lo,[h,h,h]]))
for lev in (16.0,18.0):
    v,f,_,_=measure.marching_cubes(D,lev,spacing=(h,h,h))
    v+=lo
    mm=trimesh.Trimesh(v,f)
    comps=mm.split(only_watertight=False)
    big=max(comps,key=lambda c: np.prod(c.extents))
    print(lev,'comps',len(comps),'outer verts',len(big.vertices),'bounds',big.bounds.round(1))
    big.export(f'off_{int(lev)}.stl')
