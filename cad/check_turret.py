"""头顶炮塔：面罩开到多少度还不挡炮塔——激光能打的范围、炮塔摄像头看得见目标的范围、面罩离炮塔多远；外加视野。"""
import numpy as np, trimesh, math, sys, headform as HF, helmet as H
from scipy.spatial import cKDTree
P=H.P; py,pz=P['pivot']; OPEN=P['open_deg']
def L(f):
    m=trimesh.load(f) if isinstance(f,str) else f
    if len(m.faces)>40000: m=m.simplify_quadric_decimation(face_count=40000)
    return m
C,hcg,_=np.load('parts/turret/frame.npy'); hc=(hcg-C)[1]
las=np.array([6.5,hc+1.5,15.0]); cam=np.array([-5.5,hc+1.5,15.0])
fixed=['visor_gear_l','visor_gear_r','gear_cover_l','gear_cover_r','chin_bar','pod_cover','bezel_l','bezel_r','bezel_rear','ear_cover_l','ear_cover_r','bay_cover_top_back_l','bay_cover_top_back_r','servo_door_l','servo_door_r']
FX=trimesh.util.concatenate([L(f'parts/{f}.stl') for f in fixed]+[L('parts/shell.stl'),L(f'parts/turret/base.stl'),L('head/head_preview.stl'),L(HF.torso_mesh())])
vis=trimesh.util.concatenate([L('parts/visor.stl'),L('parts/visor_shield.stl'),L('parts/servo_hub_l.stl'),L('parts/servo_hub_r.stl')])
def vis_at(a):
    m=vis.copy(); m.apply_transform(trimesh.transformations.rotation_matrix(-math.radians(a),[1,0,0],[0,py,pz])); return m
def rot(p,ps,th):
    t,s=math.radians(th),math.radians(ps); x,y,z=p; y-=hc
    y2=y*math.cos(t)+z*math.sin(t)+hc; z2=z*math.cos(t)-y*math.sin(t)
    return np.array([x*math.cos(s)+z2*math.sin(s),y2,-x*math.sin(s)+z2*math.cos(s)])
def rays(src,YAW,PIT):
    O=[];D=[]
    for ps in YAW:
        for th in PIT:
            t,s=math.radians(th),math.radians(ps); d=np.array([math.sin(s)*math.cos(t),math.sin(t),math.cos(s)*math.cos(t)])
            O.append(C+rot(src,ps,th)+d*0.3); D.append(d)
    return np.array(O),np.array(D)
def hits(m,O,D,shape):
    h=np.zeros(len(O),bool)
    for s0 in range(0,len(O),500): h[s0:s0+500]=m.ray.intersects_any(O[s0:s0+500],D[s0:s0+500])
    return h.reshape(shape)
YA=np.arange(-180,180,2); PA=np.arange(-35,61,2)               # 炮塔全行程
YW=np.arange(-60,61,2); PW=np.arange(-35,21,2)                 # 工作区
OL,DL=rays(las,YA,PA); OC,DC=rays(cam,YW,PW)
wz=(np.abs(YA)<=60)[:,None]&((PA<=20))[None,:]
bL=hits(FX,OL,DL,(len(YA),len(PA))); bC=hits(FX,OC,DC,(len(YW),len(PW)))
print(f'## 头盔 + 头 + 肩本身挡的（面罩不算）：激光 360° 全行程能打 {100*(1-bL.mean()):.1f}%，工作区 {100*(1-bL[wz].mean()):.1f}%；摄像头工作区看得见目标 {100*(1-bC.mean()):.1f}%')
print('## 面罩开到 a°：')
S=lambda f,k: trimesh.sample.sample_surface_even(trimesh.load(f),k,seed=0)[0]
VS=np.vstack([S('parts/visor.stl',15000),S('parts/visor_shield.stl',15000),S('parts/servo_hub_l.stl',1000),S('parts/servo_hub_r.stl',1000)])
st=S(f'parts/turret/stage.stl',3000); hd=S(f'parts/turret/head.stl',2000)
env=np.vstack([np.array([C+rot(p-C,ps,0) for p in st]) for ps in range(-180,180,30)]+[np.array([C+rot(p-C,ps,th) for p in hd]) for ps in range(-180,180,30) for th in (-35,0,60)]+[S(f'parts/turret/base.stl',3000)])
T=cKDTree(env); rows=[]
for a in (0,10,20,30,40,46):
    vm=vis_at(a); hL=bL|hits(vm,OL,DL,bL.shape); hC=bC|hits(vm,OC,DC,bC.shape)
    gap=T.query(trimesh.transform_points(VS,trimesh.transformations.rotation_matrix(-math.radians(a),[1,0,0],[0,py,pz])))[0].min()
    xL=100*(hL.mean()-bL.mean()); xW=100*(hL[wz].mean()-bL[wz].mean()); xC=100*(hC.mean()-bC.mean())
    rows.append((a,xL,xW,xC)); print(f'  {a:3d}°：面罩多挡 激光 360° 全行程 {xL:.2f}%、工作区 {xW:.2f}%；摄像头工作区 {xC:.2f}%（能打 {100*(1-hL[wz].mean()):.1f}%，看得见 {100*(1-hC.mean()):.1f}%）；面罩离炮塔 {gap:.1f} mm',flush=True)
np.save(f'parts/turret/visorrows.npy',np.array(rows))
print('## 视野：炮塔所有姿态的点进不进佩戴者视野')
E=np.array(HF.EYES); fv=P['fov']
def in_fov(X):
    bad=0
    for e,sg in zip(E,(-1,1)):
        d=X-e; az=np.degrees(np.arctan2(d[:,0],d[:,2]))*sg; el=np.degrees(np.arctan2(d[:,1],np.hypot(d[:,0],d[:,2])))
        out_=np.where(az>=0,az<=fv[0],-az<=30); dn=np.where(np.abs(az)<=20,-fv[2],-20)
        bad+=int((out_&(el<=fv[1])&(el>=dn)&(d[:,2]>0)).sum())
    return bad
print('  进视野的点',in_fov(env))
