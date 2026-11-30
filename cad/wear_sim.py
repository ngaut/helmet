"""头盔 + 头顶炮塔：模拟真人佩戴。真人头模（开源，成年男性中码）+ 肩颈模型；头相对躯干做正常成人的活动范围
（低头 / 仰头 / 转头 / 侧弯和它们的组合），面罩合上 / 全开，炮塔转四个方向、传感头最低 / 最高，看头盔哪一部分离脖子 / 胸口 / 肩最近。
躯干模型比较粗：下颌底下那片算头（跟头一起动），和 check_assembly.py 一样；关卡 ≥ 5 mm。"""
import os, math, json, numpy as np, trimesh, headform as HF, helmet as H
from scipy.spatial import cKDTree
P=H.P; Y0,Z0=P['pivot']; OPEN=P['open_deg']
S=lambda m,k: trimesh.sample.sample_surface_even(m,k,seed=0)[0]
T=HF.torso_mesh(); tp=S(T,200000); tp=tp[~((tp[:,1]>-100)&(tp[:,2]>10))]; TT=cKDTree(tp)
MOV=('visor','visor_shield','servo_hub_l','servo_hub_r')
GROUP={'主壳 / 耳部':[],'下颌护杠':['chin_bar'],'面罩':list(MOV),'炮塔':[]}
pts={}
for f in os.listdir('parts'):
    n=f[:-4]
    if not f.endswith('.stl') or n.startswith(('option_','tool_')): continue
    k='面罩' if n in MOV else '下颌护杠' if n=='chin_bar' else '主壳 / 耳部'
    pts.setdefault(k,[]).append(S(trimesh.load('parts/'+f),int(min(60000,max(3000,trimesh.load('parts/'+f).area/8)))))
pts={k:np.vstack(v) for k,v in pts.items()}
# 炮塔：底座 + 转接板不动；转台 / 传感头取四个偏航 × 最低 / 最高俯仰的包络
C,hcg,_=np.load('parts/turret/frame.npy'); hc=(hcg-C)[1]
def trot(X,ps,th):
    t,s=math.radians(th),math.radians(ps); x,y,z=(X-C).T; y=y-hc
    y2=y*math.cos(t)+z*math.sin(t)+hc; z2=z*math.cos(t)-y*math.sin(t)
    return np.column_stack([x*math.cos(s)+z2*math.sin(s),y2,-x*math.sin(s)+z2*math.cos(s)])+C
st=S(trimesh.load('parts/turret/stage.stl'),3000); hd=S(trimesh.load('parts/turret/head.stl'),2000)
tur=[S(trimesh.load(f'parts/turret/{k}.stl'),3000) for k in ('base',)]
tur+= [trot(st,ps,0) for ps in (0,90,180,270)]+[trot(hd,ps,th) for ps in (0,90,180,270) for th in (-35,60)]
pts['炮塔']=np.vstack(tur)
def visor_at(X,a):
    R=trimesh.transformations.rotation_matrix(-math.radians(a),[1,0,0],[0,Y0,Z0]); return trimesh.transform_points(X,R)
def pose(X,nod=0,turn=0,tilt=0):
    a=math.radians(turn); R=np.array([[math.cos(a),0,math.sin(a)],[0,1,0],[-math.sin(a),0,math.cos(a)]]); piv=np.array([0,0,-20.0]); X=(X-piv)@R.T+piv
    a=math.radians(tilt); R=np.array([[math.cos(a),-math.sin(a),0],[math.sin(a),math.cos(a),0],[0,0,1]]); piv=np.array([0,-105.0,-40.0]); X=(X-piv)@R.T+piv
    return HF.neck_move(X,nod)
POSES=[('正常站立',0,0,0),('低头 45°',45,0,0),('仰头 60°',-60,0,0),('转头 80°',0,80,0),('侧弯 40°',0,0,40),
       ('低头 35° + 转头 60°',35,60,0),('低头 35° + 侧弯 30°',35,0,30),('仰头 45° + 转头 60°',-45,60,0),('仰头 45° + 侧弯 30°',-45,0,30),
       ('转头 60° + 侧弯 30°（回头看）',0,60,30),('低头 20° + 转头 70° + 侧弯 20°',20,70,20)]
rows=[]; worst=(1e9,'','')
print('## 每个姿态：头盔各部分离脖子 / 胸口 / 肩最近（mm；面罩合上 / 全开取小的）')
for name,nod,turn,tilt in POSES:
    res={}
    for k,X in pts.items():
        best=1e9
        for a in ((0,OPEN) if k=='面罩' else (0,)):
            Y=visor_at(X,a) if k=='面罩' else X
            for sg in ((1,-1) if (turn or tilt) else (1,)):
                best=min(best,TT.query(pose(Y,nod,sg*turn,sg*tilt))[0].min())
        res[k]=best
    k_min=min(res,key=res.get); rows.append((name,res)); worst=min(worst,(res[k_min],name,k_min))
    print(f'  {name}：'+'；'.join(f'{k} {v:.1f}' for k,v in res.items())+f'  → 最近：{k_min} {res[k_min]:.1f}')
print(f'## 结论：最紧的是「{worst[1]}」时的{worst[2]}，{worst[0]:.1f} mm（关卡 ≥ 5）→ {"通过" if worst[0]>=5 else "不通过"}')
json.dump({'rows':[(n,{k:float(v) for k,v in r.items()}) for n,r in rows]},open('build/wear_sim.json','w'),ensure_ascii=False)
