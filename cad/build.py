"""第二步：同心翻盖面罩、主壳额头 / 头顶前半、护杠上沿、面罩驱动（读 build/base/，写 parts/）。
转轴 = 耳环中心（P['pivot'] = (0, 2)，沿 x）。面罩 = 绕轴的回转带：透明面罩片（PB…PL）+ 深色眉带（PS…PT，PS…PL 一段搭在面罩片外面粘）+ 两侧透明侧窗 + 深色侧框；
耳环外一圈转环（servo_hub_l/r，橙色）托着面罩，外圈齿由耳后舵机的小齿轮直接带动（5.89:1）。
主壳：面罩扫过的扇区里离轴 > R − 2.5 的削掉；额头到头顶前半（15.5°…PT+开度）换成离面罩 2.5 mm 的同心落位皮（2.4 mm），和保留下来的壳之间补封边墙。"""
import glob, json, math, os, shutil, numpy as np, trimesh, helmet as H, headform as HF
from manifold3d import Manifold, CrossSection, OpType
P=H.P; Y0,Z0=P['pivot']; TH=P['open_deg']
PB,PS,PL,PT=-24.0,16.0,20.0,30.0; FO=15.5; PW=26.0     # 下沿、眉带下沿、搭接上沿、上沿、落位皮前沿（正面视野最高 13.5°）、侧窗上沿（侧面视野最高 24.3°）
TS,TB,GAP,TK=2.0,2.4,2.5,2.8                           # 面罩片厚、眉带厚、落位缝、落位皮厚（2.4 时 50 N 按正中凹 3.9 mm，超 3 mm 关卡；2.7 时正好 3.0：收敛的有限元）
TBS=2.4; RT=6.0                                          # 侧框厚（沿 x）；侧框根部往转环外端面里搭多少（1 mm 时眉带侧推 30 N 在根部 16.6 MPa，超 PAHT-CF 关卡 15.7）
X1=110.0; XS=92.0                                       # 面罩带到 x 110；落位皮到 x 92（再往外是太阳穴的壳，本来就离面罩 ≥ 3）
RC0,RC1,XC0,XC1=46.7,52.0,104.5,111.5                  # 转环（内圈离耳环 0.7，中间垫 3 块 PTFE 滑块）
OUT='parts'; BASE='build/base'
os.makedirs(OUT,exist_ok=True); os.makedirs('build/reports',exist_ok=True)
if not os.path.exists(f'{BASE}/shell.stl'): import runpy; runpy.run_path('build_base.py')
d=json.load(open('data/visor_rin.json')); XX,RR=np.array(d['x']),np.array(d['R'])
rin=lambda x: max(float(np.interp(abs(x),XX,RR)),105.0)      # 两侧最小 105
# ---------- 块面：额头到头顶前半的落位皮、眉带外表面按同一组折线做成平面块 ----------
XB=[0.0,30.0,50.0,70.0,80.0,92.0]                            # 沿 x 的折线（左右对称）：中间一道中脊，两侧各 5 道
def _fit(sign,tol=0.0):
    """沿 x 的折线剖面：sign = −1 处处 ≤ rin（落位皮，只能往里收，离面罩只会更远）；+1 处处 ≥ rin（眉带外表面，只往外长）。"""
    xs=np.linspace(0,XB[-1],921); v=np.array([rin(x) for x in XB]); rr=np.array([rin(x) for x in xs])
    for _ in range(400):
        viol=sign*(rr-np.interp(xs,XB,v))
        if viol.max()<=tol+1e-3: break
        i=int(np.argmax(viol)); j=int(np.searchsorted(XB,xs[i]))
        for k in (j-1,j):
            if 0<=k<len(v): v[k]+=sign*((viol.max()-tol)/2+1e-3)
    return v
_VLO,_VHI=_fit(-1,0.8),_fit(+1)                              # 落位皮的折线最多比 rin 高 0.8（那里离面罩 1.7 mm，其余 ≥ 2.5）
RLO=lambda x: float(np.interp(abs(x),XB,_VLO))                # 落位皮用（≤ rin + 0.8）
RHI=lambda x: float(np.interp(abs(x),XB,_VHI)) if abs(x)<=XB[-1] else rin(x)   # 眉带外表面用（≥ rin）
XL_=sorted(set([-x for x in XB]+XB))                           # 折线处的 x（band 用这组点，中间直线连 = 平面）
NPHI=4                                                         # 落位皮沿 φ 分 4 块
KF=(1-0.4/140.0)/math.cos(math.radians((PT+TH-FO)/NPHI/2))   # 弦的两端往外放，弦中间只比圆弧低 0.4（折棱处比圆弧高约 0.8）
def rot_x(m,deg): return m.translate([0,-Y0,-Z0]).rotate([-deg,0,0]).translate([0,Y0,Z0])
def band(r0f,r1f,x0,x1,p0,p1,n=128,nx=61,xl=None):
    if xl is None: xl=np.linspace(x0,x1,nx) if (x1-x0)>10 else np.array([x0,x1])
    xl=np.asarray([x for x in xl if x0-1e-6<=x<=x1+1e-6],float)
    poly=[(float(r1f(x)),float(x)) for x in xl]+[(float(r0f(x)),float(x)) for x in xl[::-1]]
    m=Manifold.revolve(CrossSection([poly]),n,p1-p0)
    return rot_x(m.transform(np.array([[0,0,1,0],[0,1,0,Y0],[1,0,0,Z0]],float)),p0)
L=lambda n: H.HF._to_manifold(trimesh.load(f'{BASE}/{n}.stl'))
big=lambda x:400.0
# ---------- 面罩 ----------
shield=band(rin,lambda x:rin(x)+TS,-X1,X1,PB,PL)
for sx in (-1,1):
    x0,x1=(X1,X1+TS) if sx>0 else (-X1-TS,-X1)
    shield=shield+band(lambda x:RC1+0.5,lambda x:rin(X1)+TS,x0,x1,PB,PW,96)   # 侧窗（整片，到护杠上沿）
brow=band(rin,lambda x:RHI(x)+TS+TB,-X1,X1,PL,PT,xl=sorted(set(list(np.linspace(-X1,X1,61))+XL_)))+band(lambda x:rin(x)+TS,lambda x:RHI(x)+TS+TB,-X1,X1,PS,PL,xl=sorted(set(list(np.linspace(-X1,X1,61))+XL_)))   # 外表面按折线做成平面块（只往外长）
for sx in (-1,1):
    x0,x1=(X1+TS,X1+TS+TBS) if sx>0 else (-X1-TS-TBS,-X1-TS)
    brow=brow+band(lambda x:RC1-RT,lambda x:rin(X1)+TS+TB,x0,x1,PW,PT,96)          # 侧框：侧窗上面一条（26°…30°，侧面视野最高 24.3°），从转环接到眉带
    xa,xb=(X1,X1+TS) if sx>0 else (-X1-TS,-X1)
    brow=brow+band(lambda x:RC1+0.5,lambda x:rin(X1)+TS,xa,xb,PW,PT,96)               # 侧窗那一层也补上 26°…30°
FD=H.ear_drive_frame(P); GX0,GX1=FD['gx']; RP=FD['rp']; py0,pz0=FD['py'],FD['pz']
def xcyl(r,x0,x1,y,z,n=64): return Manifold.cylinder(x1-x0,r,r,n).rotate([0,90,0]).translate([x0,y,z])
mir=lambda m,sx: m if sx>0 else m.mirror([1,0,0])
hubs={}
dr_,da_=P['detent']; rs_=P['detent_seat'][0]/2
for sx,nm in ((1,'servo_hub_r'),(-1,'servo_hub_l')):
    ring=band(lambda x:RC0,lambda x:RC1,XC0,XC1,0,359.9,128)
    teeth=band(lambda x:RC1-1.0,lambda x:52.6,GX0,GX1,0,359.9,128)                          # 外圈齿：模数 1.0、106 齿（节圆 r 53，齿顶 r 54，齿宽 5）；这里按节圆往里 0.4 画
    seats=None
    for a_ in (da_,da_-TH):                                                                 # 卡点座孔：闭合位、打开位（打开时转环转过 TH）
        y_,z_=Y0+dr_*math.sin(math.radians(a_)),Z0+dr_*math.cos(math.radians(a_))
        c=xcyl(rs_,XC0-0.1,XC0+1.2,y_,z_,24); seats=c if seats is None else seats+c
    hubs[nm]=mir((ring+teeth)-seats,sx)
# ---------- 舵机小齿轮 + 齿轮罩 ----------
gears={}; covers={}
for sx,sfx in ((1,'r'),(-1,'l')):
    g=xcyl(RP-0.4,GX0,GX1,py0,pz0)-xcyl(1.2,GX0-1,GX1+1,py0,pz0)                           # 小齿轮：模数 1.0、18 齿（节圆 r 9，齿顶 r 10），按节圆往里 0.4 画；中间 M2 过孔，2 颗 M2 固定在舵盘上
    for k in (-1,1): g=g-xcyl(1.1,GX0-1,GX1+1,py0+k*5.0,pz0)
    gears['visor_gear_'+sfx]=mir(g,sx)
    X1p=FD['pod'][1]; cx0,cx1=X1p+0.1,GX1+1.8; TIP_P,TIP_R=RP+1.0,54.0                   # 齿顶：小齿轮 r 10、转环 r 54
    phd=math.degrees(math.atan2(py0-Y0,pz0-Z0))%360                                          # 小齿轮所在方向（0 = 正前、90 = 正上）
    # 齿轮罩：罩住小齿轮，并顺着转环往两边各包 35°，把啮合处整个关在里面（防夹头发、手指）
    cv=xcyl(TIP_P+2.2,cx0,cx1,py0,pz0)+band(lambda x:TIP_R-0.9,lambda x:TIP_R+2.2,cx0,cx1,phd-35,phd+35,64)
    cv=cv-xcyl(TIP_P+0.6,cx0-1,cx1-1.2,py0,pz0)                                              # 小齿轮腔（齿顶外 0.6）
    cv=cv-band(lambda x:1.0,lambda x:TIP_R+0.6,cx0-1,GX1+0.6,phd-40,phd+40,64)                # 转环齿走的地方（齿顶外 0.6）
    cv=cv-band(lambda x:1.0,lambda x:RC1+1.1,cx0-1,cx1+1,phd-40,phd+40,64)                  # 罩顶内沿离转环本体 1.1
    fl=Manifold.hull(xcyl(3.5,cx0,cx0+1.6,*FD['cover_screws'][0])+xcyl(3.5,cx0,cx0+1.6,*FD['cover_screws'][1]))
    cv=cv+((fl-xcyl(TIP_P+0.6,cx0-1,cx1,py0,pz0))-band(lambda x:1.0,lambda x:TIP_R+0.6,cx0-1,cx1+1,phd-40,phd+40,64))
    for (yy,zz) in FD['cover_screws']: cv=cv-xcyl(1.2,cx0-1,cx1+1,yy,zz,16)
    covers['gear_cover_'+sfx]=mir(cv,sx)
print('齿轮：舵机小齿轮 r %.0f（中心 y %.1f z %.1f）直接带转环齿 r 53 → 减速 %.2f'%(RP,py0,pz0,53.0/RP))
json.dump({'gear_ratio':53.0/RP,'PB':PB,'PS':PS,'PL':PL,'PT':PT,'FO':FO,'PW':PW},open('build/visor_params.json','w'))
# ---------- 主壳 ----------
shT=trimesh.load(f'{BASE}/shell.stl'); shell=L('shell')
hdT=trimesh.load('head/head_preview.stl'); hp=trimesh.sample.sample_surface_even(hdT,200000,seed=0)[0]
ah=np.degrees(np.arctan2(hp[:,1]-Y0,hp[:,2]-Z0)); dh=np.hypot(hp[:,1]-Y0,hp[:,2]-Z0)
def rhead(x,p0,p1):          # 这一段 x、扇区里头最远 + 10.5（内衬空间）
    m=(np.abs(np.abs(hp[:,0])-abs(x))<3)&(ah>=p0)&(ah<=p1); return (dh[m].max() if m.any() else 60.0)+10.5
def rshell(x,phi):            # 第一步的壳沿 φ 方向（从轴出发）的内外半径
    o=np.array([[x,Y0,Z0]]); dv=np.array([[0,math.sin(math.radians(phi)),math.cos(math.radians(phi))]])
    loc,_,_=shT.ray.intersects_location(o,dv)
    if not len(loc): return None
    r=np.linalg.norm(loc-o,axis=1); return r.min(),r.max()
P1=PT+TH
cut=band(lambda x:min(rin(x),RLO(x))-GAP,big,-X1-6,X1+6,PB-1,P1+1,xl=sorted(set(list(np.linspace(-X1-6,X1+6,61))+XL_)))                                   # 面罩扫过的扇区：离轴 > R − 2.5 的全削
cut=cut+band(lambda x:RC1+0.5,big,X1-0.5,X1+8,PB-1,P1+1,96)+band(lambda x:RC1+0.5,big,-X1-8,-X1+0.5,PB-1,P1+1,96)   # 侧窗 / 侧框扫过的那一层
cut=cut+band(lambda x:46.0,lambda x:54.8,XC0-1.0,XC1+6,0,359.9)+band(lambda x:46.0,lambda x:54.8,-XC1-6,-XC0+1.0,0,359.9)   # 转环槽（削到耳环外径 46，转环内圈 46.7）
old=band(lambda x:60.0,big,-XS,XS,FO,P1)                                                  # 额头到头顶前半：第一步的壳整段拿掉
skin=band(lambda x:(RLO(x)-GAP-TK)*KF,lambda x:(RLO(x)-GAP)*KF,-XS,XS,FO,P1,n=int(round(NPHI*360/(P1-FO))),xl=XL_)   # 平面块：沿 x 按折线、沿 φ 分 NPHI 块（离面罩 ≥ 0.9 mm，折棱处最近）
# 封边墙：前沿（FO）、后沿（P1）、两侧（±XS）——从第一步的壳 / 内衬面接到落位皮
def edge_r(x,phi):
    rs=rshell(x,phi); rl=RLO(x)-GAP-TK
    lo_=max(rhead(x,phi-3,phi+3),min(rs[0] if rs else rl,rl)); hi_=max(rs[1] if rs else RLO(x)-GAP,RLO(x)-GAP)
    return lo_,min(hi_,RLO(x)-GAP)
wf=band(lambda x:edge_r(x,FO)[0],lambda x:RLO(x)-GAP,-78,78,FO,FO+1.2,64,41,xl=sorted(set(list(np.linspace(-78,78,41))+XL_)))
for sx in (-1,1):
    x0,x1=(78,XS) if sx>0 else (-XS,-78)
    wf=wf+band(lambda x:edge_r(x,FO+6.0)[0],lambda x:RLO(x)-GAP,x0,x1,FO+6.0,FO+7.2,64,11,xl=sorted(set(list(np.linspace(x0,x1,11))+XL_)))      # 太阳穴那段前封边墙从 19° 起（余光到 16°）
wr=band(lambda x:edge_r(x,P1)[0],lambda x:RLO(x)-GAP,-XS,XS,P1-1.2,P1+1.0,64,41,xl=sorted(set(list(np.linspace(-XS,XS,41))+XL_)))
ws=None
for sx in (-1,1):
    x0,x1=(XS-2.0,XS) if sx>0 else (-XS,-XS+2.0)
    w=None
    for q0 in np.arange(FO+6.0,P1,5.0):                                          # 侧封边墙从 19° 起（太阳穴那里余光到 16°），每 5° 一段，往下接到壳内表面
        q1=min(q0+5.0,P1); lo_=[rshell(XS,q)[0] for q in np.linspace(q0,q1,4) if rshell(XS,q)]
        lo_=max(60.0,min(lo_) if lo_ else rhead(XS,q0,q1)); seg=band(lambda x,lo_=lo_:lo_,lambda x:RLO(XS)-GAP,x0,x1,q0,q1+0.2,24)
        w=seg if w is None else w+seg
    ws=w if ws is None else ws+w
shell_new=((shell-cut)-old)+(skin+wf+wr+ws)-H.ear_drive_cut(P)
LINER=10.3                                                                                # 落位皮里面离头至少这么多（内衬 8 + 余量 2；按距离场算，留 0.3）：后沿那几块平面块里面局部削薄（最多约 0.5）
shell_new=shell_new-(HF.offset_solid(LINER)^band(lambda x:60.0,big,-XS-6,XS+6,FO-1,P1+3))
# 护杠上沿：面罩合上时罩住的地方削到 R − 0.6
chin_sub=band(lambda x:rin(x)-0.6,big,-X1-6,X1+6,PB-0.3,PB+30)
chin_add=band(lambda x:rin(x)-0.6,lambda x:rin(x)+TS+0.6,-X1,X1,PB-2.4,PB-0.3)^Manifold.hull(L('chin_bar'))   # 闭合挡边：面罩片下沿往下 0.3° 就落在上面
cb=(L('chin_bar')-chin_sub)+chin_add
# ---------- 透明面罩片热压阳模：面罩片内表面从前面看是单值的，直接做成封闭的高度场网格（片子往前 +z 取下）----------
def buck_mesh(nx=221,nu=121,margin=6.0):
    xs=np.linspace(-X1,X1,nx); us=np.linspace(0,1,nu)
    p0,p1=math.radians(PB-margin),math.radians(PW+margin)
    top=np.zeros((nx,nu,3))
    for i,x in enumerate(xs):
        r=rin(x); ph=p0+(p1-p0)*us
        top[i,:,0]=x; top[i,:,1]=Y0+r*np.sin(ph); top[i,:,2]=Z0+r*np.cos(ph)
    zb=top[:,:,2].min()-8.0; bot=top.copy(); bot[:,:,2]=zb
    V=np.vstack([top.reshape(-1,3),bot.reshape(-1,3)]); N=nx*nu; idx=lambda i,j: i*nu+j
    F=[]
    for i in range(nx-1):
        for j in range(nu-1):
            a,b,c,d=idx(i,j),idx(i+1,j),idx(i+1,j+1),idx(i,j+1)
            F+= [[a,b,c],[a,c,d],[N+a,N+c,N+b],[N+a,N+d,N+c]]
    for i in range(nx-1):                      # 前后两条边（u = 0 / 1）
        for j,sg in ((0,1),(nu-1,-1)):
            a,b=idx(i,j),idx(i+1,j)
            F+= [[a,N+b,b],[a,N+a,N+b]] if sg>0 else [[a,b,N+b],[a,N+b,N+a]]
    for j in range(nu-1):                      # 左右两头（x = ±X1）
        for i,sg in ((0,1),(nx-1,-1)):
            a,b=idx(i,j),idx(i,j+1)
            F+= [[a,b,N+b],[a,N+b,N+a]] if sg>0 else [[a,N+b,b],[a,N+a,N+b]]
    m=trimesh.Trimesh(V,np.array(F),process=True)
    if m.volume<0: m.invert()
    return m
buck_t=buck_mesh(); print('阳模 watertight',buck_t.is_watertight,'体积 %.0f cm3'%(buck_t.volume/1000))
# ---------- 导出 ----------
H.to_trimesh(shell_new).export('build/shell_plain.stl')                                  # 不带头顶安装位的外表面（turret.py 让转接板贴着它）
_bos,_hol=H.exp_bay_features(P,*H.TOP_BAY[1:]); shell_new=shell_new+_bos-_hol             # 头顶炮塔座：壳里两个 M3 凸台 + 接线孔
H.to_trimesh(shell_new).export('build/shell_noturret.stl')                                # turret.py 在它上面加头顶凹坑，写 parts/shell.stl
out={'shell':shell_new,'visor':brow,'visor_shield':shield,'chin_bar':cb,**hubs,**gears,**covers}
for f in glob.glob(f'{OUT}/*.stl'): os.remove(f)
for f in glob.glob(f'{BASE}/*.stl'):                                                     # 这一步没动的零件原样拷过去
    if os.path.basename(f)[:-4] not in out and not os.path.basename(f).startswith('tool_'): shutil.copy(f,OUT)
shutil.copy(f'{BASE}/clean_log.json',OUT)
for k,m in out.items():
    H.to_trimesh(m).export(f'{OUT}/{k}.stl'); print('%-14s %7.1f cm3'%(k,m.volume()/1000))
buck_t.export(f'{OUT}/tool_shield_buck.stl')
H.to_trimesh(chin_sub).export('build/chin_sub.stl'); H.to_trimesh(chin_add).export('build/chin_add.stl')   # fe_chin.py 用
print('面罩带内半径：中 %.0f、x40 %.0f、x80 %.0f、x110 %.0f'%(rin(0),rin(40),rin(80),rin(110)))
