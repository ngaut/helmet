"""眼睛被挡多少：从两眼往各个方向打射线（每 2°），先碰到自己的脸（鼻子 / 眉骨 / 脸颊）算天然遮挡，先碰到头盔不透明零件算头盔遮挡；透明面罩片不算挡。
面罩合上 / 全开两种；炮塔按传感头朝前、俯仰 0 放。"""
import os, math, json, numpy as np, trimesh, headform as HF, helmet as H
P=H.P; Y0,Z0=P['pivot']; OPEN=P['open_deg']
MOV=('visor','visor_shield','servo_hub_l','servo_hub_r')
fixed=[];mov=[]
for f in sorted(os.listdir('parts')):
    n=f[:-4]
    if not f.endswith('.stl') or n.startswith(('option_','tool_')): continue
    (mov if n in MOV else fixed).append((n,trimesh.load('parts/'+f)))
tur=[trimesh.load(f'parts/turret/{k}.stl') for k in ('base','stage','head')]
head=trimesh.load('head/head_preview.stl')
R=trimesh.transformations.rotation_matrix(-math.radians(OPEN),[1,0,0],[0,Y0,Z0])
def opaque(open_):
    ms=[m for _,m in fixed]+tur
    for n,m in mov:
        if n=='visor_shield' and True: 
            if open_: continue          # 透明片：合上 / 打开都不算挡
            else: continue
        mm=m.copy()
        if open_: mm.apply_transform(R)
        ms.append(mm)
    return trimesh.util.concatenate(ms)
AZ=np.arange(-66,111,2.0); EL=np.arange(-80,71,2.0)
def footprint(meshes,e,s):
    """不透明零件在这只眼里占的方向：表面密采样 → 换成（往外角, 仰角）→ 落到 2° 格子里。"""
    G=np.zeros((len(EL),len(AZ)),bool)
    for m in meshes:
        n=int(min(3e6,m.area/0.25)); X=trimesh.sample.sample_surface(m,max(n,200000),seed=0)[0]
        V=X-e; r=np.linalg.norm(V,axis=1); V=V[r>3]/r[r>3,None]
        el=np.degrees(np.arcsin(np.clip(V[:,1],-1,1))); az=np.degrees(np.arctan2(s*V[:,0],V[:,2]))
        i=np.round((el-EL[0])/2).astype(int); j=np.round((az-AZ[0])/2).astype(int); ok=(i>=0)&(i<len(EL))&(j>=0)&(j<len(AZ))
        G[i[ok],j[ok]]=True
    return G
res={}
for state,op in (('合上',False),('全开',True)):
    ms=[m for _,m in fixed]+tur
    for n,m in mov:
        if n=='visor_shield': continue
        mm=m.copy()
        if op: mm.apply_transform(R)
        ms.append(mm)
    res[state]={}
    for e,name in zip(HF.EYES,('左眼','右眼')):
        e=np.array(e,float); s=1 if e[0]>0 else -1
        Gb=footprint(ms,e,s); Gs=footprint([dict(mov)['visor_shield'] if not op else dict(mov)['visor_shield'].copy().apply_transform(R)],e,s)
        res[state][name]=np.where(Gb,2,np.where(Gs,3,0)).tolist()     # 2 头盔挡 3 透过透明面罩片 0 直接看
json.dump({'az':AZ.tolist(),'el':EL.tolist(),'res':res},open('build/eye_view.json','w'))
