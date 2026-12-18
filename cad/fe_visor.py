"""面罩体素有限元：眉带 + 侧框（PAHT-CF）+ 透明面罩片 / 侧窗（PETG，按 PAHT-CF 模量算偏保守地连成一体）+ 两侧转环。
固定：两侧转环内圈（压在耳环上的 PTFE 滑块）+ 转环外圈齿和惰轮啮合的那一段（扭矩）。关卡：受力件材料层间抗拉强度的 1/3（≈ 疲劳；PAHT-CF 15.7 MPa，见 helmet.fe_gates）。"""
import os, sys, math, json, numpy as np, trimesh
from scipy.spatial import cKDTree
from manifold3d import Manifold
import helmet as H
from fe_solver import voxelize, solve
P=H.P; Y0,Z0=P['pivot']; _F=H.ear_drive_frame(P); py0,pz0=_F['py'],_F['pz']
L=lambda n: H.HF._to_manifold(trimesh.load(os.path.join('parts',n+'.stl')))
m=L('visor')+L('visor_shield')+L('servo_hub_l')+L('servo_hub_r')
h=1.0; occ,grid=voxelize(m,h); print('voxels',occ.sum(),flush=True)
u=np.array([py0-Y0,pz0-Z0],float); u/=np.linalg.norm(u); mesh_pt=np.array([Y0,Z0])+u*53.0
def fix_fn(n):
    r=np.hypot(n[:,1]-Y0,n[:,2]-Z0); ax=np.abs(n[:,0])
    bore=(r<=47.9)&(ax>=104.0)&(ax<=112.0)
    teeth=(np.hypot(n[:,1]-mesh_pt[0],n[:,2]-mesh_pt[1])<=4.0)&(ax>=104.0)&(ax<=108.0)
    return bore|teeth
def patch(n,F,sel,f_):
    idx=np.where(sel)[0]; assert len(idx),'empty patch'
    for a in range(3): F[3*idx+a]+=f_[a]/len(idx)
def front_low(n):
    m_=(np.abs(n[:,0])<15)&(n[:,2]>60); yb=n[m_,1].min(); return m_&(n[:,1]<yb+4)
def front_mid(n):
    m_=(np.abs(n[:,0])<10)&(n[:,1]>40)&(n[:,1]<70); zm=n[m_,2].max(); return m_&(n[:,2]>zm-3)
def corner(n,sd):
    m_=(sd*n[:,0]>50)&(n[:,2]>40); yb=n[m_,1].min(); m_=m_&(n[:,1]<yb+6); return m_&(sd*n[:,0]>np.percentile(sd*n[m_,0],70))
loads={
 '下沿正中往上推 30 N（手掀面罩）':lambda n,F: patch(n,F,front_low(n),(0,30,0)),
 '额头正面（眉带）往侧面推 30 N':lambda n,F: patch(n,F,front_mid(n),(30,0,0)),
 '两个下角一前一后各 15 N（扭）':lambda n,F:(patch(n,F,corner(n,1),(0,0,15)),patch(n,F,corner(n,-1),(0,0,-15))),
 '一个下角往上抬 20 N':lambda n,F: patch(n,F,corner(n,1),(0,20,0)),
 '额头正面往里按 40 N（摘头盔时按着面罩）':lambda n,F: patch(n,F,front_mid(n),(0,0,-40)),
}
res,ec,fixed,npos=solve(occ,grid,h,fix_fn,loads)
dfix=cKDTree(npos[fixed]).query(ec)[0]
out=[f'## 面罩体素有限元（{occ.sum()} 个 {h:.0f} mm 体素；眉带 + 侧框 + 面罩片 / 侧窗 + 转环；转环内圈 + 啮合齿段固定）']; G=[]
for name,lf in loads.items():
    vm,uu,n=res[name]; F=np.zeros(3*len(n)); lf(n,F); lp=np.where(np.abs(F.reshape(-1,3)).sum(1)>0)[0]
    dl=cKDTree(n[lp]).query(ec)[0]; ok=(dfix>3.0)&(dl>6.0)
    side=ok&(np.abs(ec[:,0])>95); frm=ok&(np.abs(ec[:,0])<=95)
    i_s=np.where(side)[0][np.argmax(vm[side])]; i_f=np.where(frm)[0][np.argmax(vm[frm])]
    um=np.linalg.norm(uu.reshape(-1,3),axis=1).max()
    out.append(f'  {name}：侧板 / 转环最大 {vm[i_s]:.1f} MPa（{ec[i_s].round(0).tolist()}）；面罩带最大 {vm[i_f]:.1f} MPa（{ec[i_f].round(0).tolist()}）；最大变形 {um:.1f} mm')
    G.append((name,max(vm[i_s],vm[i_f]),um))
GF,_GB=H.fe_gates()
out.append(f'## 关卡（材料 PAHT-CF，反复受力 ≤ {GF:.1f} MPa；眉带 2.4 mm、转环都是固定尺寸，不跟壳壁厚走，不用薄壁修正）')
for name,s,um in G: out.append(f'  {"通过" if s<=GF else "不通过"}  {name}：{s:.1f} MPa（要求 ≤ {GF:.1f} MPa），变形 {um:.1f} mm')
bad=sum(1 for g in G if g[1]>GF); out.append(f'  共 {len(G)} 项，不通过 {bad} 项')
print('\n'.join(out)); open('build/reports/fe_visor.txt','w',encoding='utf-8').write('\n'.join(out)+'\n'); sys.exit(1 if bad else 0)
