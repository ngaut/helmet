"""戴头盔 + 炮塔：每个方向转到头盔第一次碰到脖子 / 胸口 / 肩（< 2 mm）的角度，以及是哪个零件先碰。"""
import numpy as np, headform as HF
exec(open('wear_sim.py').read().split("POSES=[")[0])
rng=np.random.default_rng(0)
def sub(X,n=6000): return X if len(X)<=n else X[rng.choice(len(X),n,replace=False)]
G={k:sub(v) for k,v in pts.items() if k!='面罩'}
G0=dict(G,面罩=sub(pts['面罩'])); G1=dict(G,面罩=sub(visor_at(pts['面罩'],OPEN)))
DIRS=[('低头',1,0,0,80),('仰头',-1,0,0,90),('转头',0,1,0,100),('侧弯',0,0,1,60),
      ('低头 + 转头',0.5,1,0,100),('低头 + 侧弯',1,0,1,60),('仰头 + 转头',-1,1,0,90),('仰头 + 侧弯',-1,0,1,60)]
def limit(GG,dn,dt,dl,amax):
    hit=lambda a:[k for k,X in GG.items() if TT.query(pose(X,dn*a,dt*a,dl*a))[0].min()<2.0]
    lo,hi=0.0,float(amax)
    if not hit(hi): return amax,'—'
    for a in np.arange(0,amax+0.1,4.0):          # 粗扫 4°，再二分到 0.5°
        if hit(a): hi=a; break
        lo=a
    while hi-lo>0.5:
        m=(lo+hi)/2
        if hit(m): hi=m
        else: lo=m
    return hi,hit(hi)[0]
for name,dn,dt,dl,amax in DIRS:
    (a0,k0),(a1,k1)=limit(G0,dn,dt,dl,amax),limit(G1,dn,dt,dl,amax)
    print(f'{name}|{a0:.0f}|{k0}|{a1:.0f}|{k1}',flush=True)
