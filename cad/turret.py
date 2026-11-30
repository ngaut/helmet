"""头顶传感炮塔（摄像头 + 自动瞄准激光点）：转接板 + 底座柱（偏航舵机）+ 转台 / 叉架（俯仰舵机、计算舱）+ 传感头。
主壳头顶中线有一个扩展位（壳里两个 M3 凸台 + 接线孔），转接板就是这个扩展位的盖子。
偏航舵机沉进主壳里：底座下面伸出一截“插头”（包着偏航舵机下半截），插进主壳头顶的一个凹坑（坑是主壳的一部分，2 mm 壁、离头 ≥ 7 mm）。
插头和坑的形状一样，炮塔放上去自己就对正了（不要定位销）；坑的形状是插头往 8 个方向翻倒 0…60° 扫出来的，磕到时炮塔能整个翻出来脱开。
炮塔本体靠 4 颗 Ø8 × 3 磁铁吸在转接板上，7 针弹簧针（2 排）供电 / 通信。外壳 1.6 mm 壁。
偏航舵机 STS3032（360° 连续转，滑环过电），俯仰舵机 SCS0009（−35°…+60°）。
用法：PYTHONPATH=. python3 turret.py        # 先跑 build.py；读 build/shell_noturret.stl，写 parts/shell.stl（加上头顶凹坑）和 parts/turret/*.stl"""
import math, os, numpy as np, trimesh, helmet as H, headform as HF
from scipy.spatial.transform import Rotation
from manifold3d import Manifold, CrossSection, JoinType, OpType
P=H.P; out='parts/turret/'; os.makedirs(out,exist_ok=True)
PSI,TH=0.0,0.0                                  # 导出姿态：偏航 0、俯仰 0
W=1.6; SA=5.8                                   # 壁厚；出轴离机身一端（俯仰舵机 SCS0009）
PL,PW2,PH,PSA=32.0,6.0,27.5,10.0                # 偏航舵机 STS3032：32 × 12 × 27.5（含安装耳），出轴离一端 10 mm（图纸没拿到，按含耳总长估）
name,th,ph=H.TOP_BAY                             # 头顶中线，扩展位中心 z +4.6
pt,n,u,v=H.bay_axes(P,th,ph); up=np.array([0,1.0,0]); a_,b_=H.BAY_FOOT
def box(x0,x1,y0,y1,z0,z1): return Manifold.cube([x1-x0,y1-y0,z1-z0]).translate([x0,y0,z0])
def rnd(x0,x1,y0,y1,z0,z1,r): return Manifold.batch_hull([Manifold.sphere(r,16).translate([x,y,z]) for x in (x0+r,x1-r) for y in (y0+r,y1-r) for z in (z0+r,z1-r)])
def cylY(r,y0,y1,x,z,seg=48): return Manifold.cylinder(y1-y0,r,r,seg).rotate([-90,0,0]).translate([x,y0,z])
def cylZ(r,z0,z1,x,y,seg=40): return Manifold.cylinder(z1-z0,r,r,seg).translate([x,y,z0])
Rb=np.column_stack([u,v,n]); Tb=np.hstack([Rb,pt.reshape(3,1)])
shT=trimesh.load('build/shell_plain.stl')
_gx=np.arange(pt[0]-40,pt[0]+40.1,2.0); _gz=np.arange(pt[2]-40,pt[2]+40.1,2.0)
_O=np.array([[x+.01,400,z+.01] for x in _gx for z in _gz]); _loc,_ri,_=shT.ray.intersects_location(_O,np.tile([0,-1,0],(len(_O),1)),multiple_hits=False)
_HP=[(o[0],l[1],o[2]) for o,l in zip(_O[_ri],_loc)]
def below_real(off): return Manifold.hull_points([(x,y+off,z) for x,y,z in _HP]+[(x,0.0,z) for x in (_gx[0],_gx[-1]) for z in (_gz[0],_gz[-1])])   # 头顶实际外表面（含面板、分缝）往外 off
SO=lambda off: H.shell_outer(P,off)+below_real(off)
keep=SO(2.6+W)
# ---- 偏航舵机：机身沿哪个方向伸出去（出轴在台面中心），找最低的台面 ----
def pan_env(C,d,g=0.3):        # d: 机身从轴往哪边伸（水平单位向量）
    e=np.array(d,float); o=np.array([-e[2],0,e[0]])
    pts=[C+e*t+o*sgn*(PW2+g)+up*h for t in (-PSA-g, PL-PSA+g) for sgn in (-1,1) for h in (-PH-0.5-g, 0.0)]
    return Manifold.hull_points([tuple(p) for p in pts])
best=None
for d in ([0,0,-1],[0,0,1],[-1,0,0],[1,0,0],[-0.707,0,-0.707],[0.707,0,-0.707]):
    for a in np.arange(4,24,2.0):
        for b in np.arange(4,24,1.0):
            C=pt+n*a+up*b
            if (pan_env(C,d,0.3+W)^keep).volume()<0.5:
                if best is None or C[1]<best[0][1]: best=(C,d,a,b)
                break
C0,dpan,aa,bb=best                               # 偏航舵机整个在壳外面时能放的最低台面
# ---- 沉进主壳：插头 + 凹坑 ----
dv=np.array(dpan,float); ac=np.cross(n,dv); ac/=np.linalg.norm(ac); dv=np.cross(ac,n)      # 扩展位平面里：沿舵机长边 dv、横向 ac
foot_pts=[pt+u*sx_*((a_-8)/2+3)+v*sy_*((b_-8)/2+3) for sx_ in (-1,1) for sy_ in (-1,1)]
def tilt_poses(Cs,step=5.0,amax=60.0):
    """底座往 8 个方向翻倒（绕扩展位面上脚印最外沿那条线转）0…amax° 的变换（3 × 4）。"""
    env=pan_env(Cs,dpan,0.3+W)
    ps=[np.array(q) for q in env.to_mesh().vert_properties[:,:3]]+foot_pts
    Ts=[]
    for k in range(8):
        dd=math.cos(k*math.pi/4)*dv+math.sin(k*math.pi/4)*ac
        e=max(float(np.dot(q-pt,dd)) for q in ps); piv=pt+dd*e; ax=np.cross(n,dd)
        for t_ in np.arange(step,amax+1e-6,step):
            R=Rotation.from_rotvec(ax*math.radians(t_)).as_matrix()
            if np.dot(R@(n*50.0),dd)<0: R=R.T
            Ts.append(np.hstack([R,(piv-R@piv).reshape(3,1)]))
    return Ts
def well_of(Cs,g):
    m=pan_env(Cs,dpan,0.3+W+g)
    return Manifold.batch_boolean([m]+[m.transform(T) for T in tilt_poses(Cs)],OpType.Add)
SINK=0.0
for S in np.arange(0.0,20.01,0.5):                 # 往下沉到坑底离头 ≥ 7 mm（那一小块内衬 6 mm）为止
    cup0=pan_env(C0-up*S,dpan,0.3+W+0.6+2.0)
    q=trimesh.sample.sample_surface_even(H.to_trimesh(cup0),4000,seed=0)[0]
    if HF.dist(q).min()<8.0: break
    SINK=S
C=C0-up*SINK
well=well_of(C,0.6); cup=well_of(C,0.6+2.0)
q=trimesh.sample.sample_surface_even(H.to_trimesh(cup^SO(0.0)),20000,seed=0)[0]
print('偏航舵机沉进主壳 %.1f mm；凹坑离头最近 %.1f mm'%(SINK,HF.dist(q).min()))
# ---- 转接板 ----
_ad=H.exp_bay_cover(P,th,ph)
_sw=Manifold.batch_boolean([_ad.translate(list(n*k)) for k in np.arange(-4,4.1,0.5)],OpType.Add)   # 扩展位盖沿法向扫 ±4：有料的地方才留料，孔 / 槽 / 窗穿透
def at(al,cr): return pt+dv*al+ac*cr                 # 扩展位平面上的位置：沿舵机长边 al、横向 cr（相对扩展位中心）
_al0=float(np.dot(C-pt,dv))
MAG=[at(_al0+a2,c2) for a2 in (-5.0,17.0) for c2 in (-12.0,12.0)]                  # 4 颗磁铁：插头两侧各 2 颗
POGO=at(_al0+6.0,12.0)                                                              # 7 针弹簧针（2 排，11 × 6.5 窗）：插头一侧两颗磁铁之间
def win(c,l,w_,h=20.0): return Manifold.cube([l,w_,h],True).transform(np.hstack([np.column_stack([dv,ac,n]),c.reshape(3,1)]))
adapter=((Manifold.batch_hull([_ad.translate(list(n*k)) for k in (-4.0,4.0)]) ^ (below_real(2.4)-below_real(0.0))) ^ _sw) - win(POGO,11.0,6.5) - well   # 贴实际壳面；弹簧针窗；凹坑口
# 扩展位盖并进主壳（不再单独一件）：主壳 + 盖 + 凹坑壁 − 凹坑；盖上 4 个钢片窝（Ø8.2 × 1.2，钢片胶进去，底座的磁铁吸在上面）
shell_in=H.HF._to_manifold(trimesh.load('build/shell_noturret.stl'))
shell_out=((shell_in+adapter+((cup^SO(0.0))-well))-well)-win(POGO,11.0,6.5)
for q in MAG:
    qq,nq=H.project_to_dome(P,q); shell_out=shell_out-H.cyl_along(4.1,2.4,qq+nq*2.4,nq,32)
shell_out=H.clean(shell_out,name='shell'); H.to_trimesh(shell_out).export('parts/shell.stl')
# ---- 底座柱（不转，掏空）----
foot_o=CrossSection.square([a_-8,b_-8],True).offset(3,JoinType.Round,2,24).extrude(0.01).translate([0,0,2.0]).transform(Tb)
foot_i=CrossSection.square([a_-8-2*W,b_-8-2*W],True).offset(3,JoinType.Round,2,24).extrude(0.01).translate([0,0,2.0+W]).transform(Tb)
pe=pan_env(C,dpan,0.3+W)
top_o=cylY(15.0,C[1]-4.0,C[1],C[0],C[2]); top_i=cylY(15.0-W,C[1]-4.0,C[1]-W,C[0],C[2])
base_o=(Manifold.batch_hull([foot_o,top_o,pe]) - SO(2.6)) + pe                 # 底座 + 往下伸进凹坑的插头
base_i=(Manifold.batch_hull([foot_i,top_i,pan_env(C,dpan,0.3)]) - SO(2.6+W)) + pan_env(C,dpan,0.3)
base=(base_o-base_i) - cylY(4.6,C[1]-W-1,C[1]+1,C[0],C[2])               # 台面中心让出轴 / 舵盘
q_mag=[]
for q in MAG:                                                               # 4 颗磁铁座（底面里，Ø8.2 × 3.2，沿扩展位法向）
    qq,nq=H.project_to_dome(P,q); q_mag.append(qq)
    base=base+((H.cyl_along(5.8,4.8,qq+nq*(2.6+2.4),nq,32)) - SO(2.6) - pan_env(C,dpan,0.3)) - H.cyl_along(4.1,5.0,qq+nq*(0.8+2.5),nq,32)   # 磁铁孔通到底面，磁铁从下面压入 + 胶（封闭腔在 MJF 里是粉）
qq,nq=H.project_to_dome(P,POGO)
base=base+((win(qq+nq*4.0,14.0,9.5,6.0)-SO(2.6))-pan_env(C,dpan,0.3))-win(qq,11.0,6.5,12.0)   # 弹簧针座
RIM=3.0; PT=0.5
rim=cylY(15.0,C[1],C[1]+RIM,C[0],C[2]) - cylY(13.4,C[1]-0.1,C[1]+RIM+0.1,C[0],C[2])     # 围边：里面是滑环
base=base+rim
base=base-box(C[0]-2.0,C[0]+2.0, C[1]-W-0.5, C[1]+0.1, C[2]-12.4, C[2]-9.6)        # 台面后部走线口 4 × 2.8（从底座柱里上到滑环）
ptfe=cylY(15.0,C[1]+RIM,C[1]+RIM+PT,C[0],C[2]) - cylY(13.4,C[1]+RIM-0.1,C[1]+RIM+PT+0.1,C[0],C[2])
horn=cylY(7.0,C[1]-0.3,C[1]+2.2,C[0],C[2])                                          # 舵盘包络 Ø14 × 2.5（只做检查）
ring=ptfe                                                                            # 橙色细线 = PTFE 滑动圈（看得见的一圈缝）
# ---- 转台 + 叉架（局部：原点 = 台面中心，y 向上，z 朝前）----
y0=RIM+PT+0.1; hc=y0+3.0+11.5; w=26.0                 # 转台底面、俯仰轴高度、传感头宽
ts=(25.25, 12.1, 23.2)                                     # 俯仰舵机：出轴沿 x（长 25.25），机身往后伸
sx0=-w/2-2.5-ts[0]; sx1=-w/2-2.5
servo_t=box(sx0-0.2,sx1-0.2, hc-6.05,hc+6.05, -(23.2-SA), SA)
armL_o=rnd(sx0-W-0.6, -w/2-1.0, y0+1.0, hc+6.05+W+0.6, -(23.2-SA)-W-0.6, SA+W+0.6+3.0, 2.0)
armL_i=rnd(sx0-0.6, -w/2-1.0-W, y0+1.0+W, hc+6.05+0.6, -(23.2-SA)-0.6, SA+0.6+3.0, 0.5)
xiao=box(w/2+2.8, w/2+2.8+15.0, y0+3.5, y0+3.5+17.8, -10.5, 10.5)
vib=cylZ(5.0,-14.0,-11.3, w/2+2.8+7.5, y0+3.5+8.9)                                      # 扁平振动马达 Ø10 × 2.7（提示转头）
armR_o=rnd(w/2+1.0, w/2+2.8+15.0+W+0.6, y0+1.0, y0+3.5+17.8+W+0.6, -19.6, 10.5+W+0.6, 2.0)      # 往后加长到和左臂齐（计算舱多出来的地方放 IMU）
armR_i=rnd(w/2+1.0+W, w/2+2.8+15.0+0.6, y0+1.0+W, y0+3.5+17.8+0.6, -19.6+W, 10.5+0.6, 0.5)
XL, XR = sx0-W-0.6, w/2+2.8+15.0+W+0.6
plate = cylY(7.5,2.3,y0+3.0,0,0)                         # 毂往下伸到舵盘上（毂里是打滑离合：弹簧压摩擦片，约 0.3 N·m 打滑）
plate = plate + box(-3,3, y0,y0+3.0, -17.5,0) + rnd(XL+0.5,XR-0.5, y0,y0+6.0, -19.6,-13.0, 1.5)   # 后横梁加高到 6 mm，两头并进两臂   # 中间只留舵盘毂 + 一根辐条 + 后面一道横梁：传感头底下空出来给俯仰
plate = plate + box(XL+0.5,-w/2-1.0, y0,y0+3.0, -19.6, 10.0) + box(w/2+1.0,XR-0.5, y0,y0+3.0, -19.6, 10.0)
BVL,BVR=7.0,3.0                                  # 两臂下外沿 45° 倒角（左臂长）；内腔跟着倒，壁厚不变
def bev(xo,sxg,off=0.0):
    BV=BVL if sxg<0 else BVR
    c=Manifold.hull_points([(xo+sxg*1.0,y0-1.0,zz) for zz in (-40,40)]+[(xo-sxg*BV,y0-1.0,zz) for zz in (-40,40)]+[(xo+sxg*1.0,y0+1.0+BV+1.0,zz) for zz in (-40,40)])
    return c.translate([-sxg*off*0.7071,off*0.7071,0])
cutL,cutR=bev(XL,-1),bev(XR,1)
stage=(plate+armL_o+armR_o)-cutL-cutR
stage=stage-(armL_i-bev(XL,-1,W))-(armR_i-bev(XR,1,W))
armL_i=armL_i-bev(XL,-1,W); armR_i=armR_i-bev(XR,1,W)
def cylX2(r,x0,x1,y,z,seg=40): return Manifold.cylinder(x1-x0,r,r,seg).rotate([0,90,0]).translate([x0,y,z])
stage=stage-cylX2(5.2,-w/2-1.0-W-0.5,-w/2-0.5,hc,0)-cylX2(4.3,w/2+0.5,w/2+1.0+W+0.5,hc,0)   # 左臂：舵盘 / 联轴器孔；右臂：传感头转轴孔（衬套）
for k in range(3):
    stage=stage-box(w/2+2.8+15.0, w/2+2.8+15.0+W+1.0, y0+6+k*4.5, y0+7.6+k*4.5, -7, 7)     # 计算舱散热槽
cring=cylY(15.0,y0,y0+2.0,0,0) - cylY(12.0,y0-0.1,y0+2.1,0,0)
cring=cring - Manifold.hull_points([(0,y0-1,0)]+[(40*math.sin(math.radians(a)),yy,40*math.cos(math.radians(a))) for a in (-60,60) for yy in (y0-1,y0+3)]+[(0,y0+3,0)])   # C 形圈：前面 ±60° 空出来给传感头往下俯
stage=stage+cring
# 360° 连续转：台面上黄铜滑环，转台辐条底下簧片刷
RR=[(8.4,9.2),(9.7,10.5),(11.0,11.8),(12.3,13.1)]     # 4 圈（5 V / 地 / 串口 / 激光使能）；偏航舵机在不转的底座里，由主板经弹簧针直接驱动，不过滑环
slip=Manifold.batch_boolean([cylY(b_,0.0,0.5,0,0,64)-cylY(a_,-0.1,0.6,0,0,64) for a_,b_ in RR],OpType.Add)       # 局部（台面中心原点）
brush=Manifold.batch_boolean([box(-0.6,0.6,0.5,y0,-(a_+b_)/2-0.6,-(a_+b_)/2+0.6) for a_,b_ in RR],OpType.Add)      # 从辐条（y0）伸下来压在环上
stage=stage+brush
# ---- 传感头（只放摄像头模组 + 激光）----
def cylX(r,x0,x1,y,z,seg=48): return Manifold.cylinder(x1-x0,r,r,seg).rotate([0,90,0]).translate([x0,y,z])
def headshape(g):   # 下半个是绕俯仰轴的圆柱（俯仰时外形不变），上前方是放镜头的方块
    return Manifold.batch_hull([cylX(10.5-g,-w/2+g,w/2-g,hc,0), rnd(-w/2+g,w/2-g, hc-4.5+g,hc+9.0-g, -6.0+g,15.0-g, 3.0 if g==0 else 0.6)])   # 内腔圆角 0.6，前下角放得下相机模组
head_o=headshape(0.0)
head_o=head_o-Manifold.hull_points([(sx*(w/2+1),hc+9.1,zz) for sx in (-1,1) for zz in (15.1,8.0)]+[(sx*(w/2+1),hc+5.0,15.1) for sx in (-1,1)])
hin=headshape(W)
head=head_o-hin
head=head+cylX(4.0,-w/2-1.8,-w/2+0.5,hc,0)+cylX(4.0,w/2-0.5,w/2+1.8,hc,0)   # 两侧转轴凸台：左边接舵盘（20T 花键），右边插进衬套
zf=15.0; cam=(-5.5,hc+1.8); las=(6.5,hc+1.5)
head=head-cylZ(5.4,zf-3.0,zf+1,*cam)-cylZ(3.6,zf-3.0,zf+1,*las)
lens=cylZ(5.0,zf-3.0,zf-0.8,*cam); lring=cylZ(3.5,zf-2.6,zf-0.2,*las)-cylZ(1.6,zf-4,zf+1,*las); emit=cylZ(1.6,zf-2.6,zf-1.0,*las)
led=cylZ(0.9,zf-1.0,zf+0.3,0.5,hc+5.5); head=head-cylZ(1.0,zf-1.0,zf+1,0.5,hc+5.5)
cam_mod=box(-9.75,-1.25, hc-2.45,hc+6.05, zf-1.6-6.0,zf-1.6); las_mod=cylZ(3.0,zf-1.6-13.0,zf-1.6,*las)
beam=cylZ(0.55,zf,zf+420,*las,16)
hcp=np.array([0,hc,0.0])
def pitch(m): return m.translate(-hcp).rotate([-TH,0,0]).translate(hcp)
def place(m): return m.rotate([0,PSI,0]).translate(list(C))
# ---- 不装炮塔时的堵头（option_well_plug）：插头一样插进凹坑，上面一块 2.4 mm 盖板贴着壳面，盖住凹坑口和弹簧针窗；4 颗 Ø8 × 1 薄磁铁吸在同样的钢片上 ----
cap=Manifold.batch_hull([foot_o.translate(list(n*k)) for k in (-12.0,12.0)]) ^ (SO(2.6+2.4)-SO(2.5))   # 盖板边沿着扩展位法向直上直下（不留羽边）；和插头搭 0.1 mm，并成一个实体（贴面并集会留 0.02 mm 的缝）
blank=cap+((pe^SO(2.6))-(pan_env(C,dpan,0.3)^SO(1.2)))
for q in MAG:
    qq,nq=H.project_to_dome(P,q); blank=blank-H.cyl_along(4.1,2.4,qq+nq*2.6,nq,32)        # 磁铁窝 Ø8.2 × 1.2（从底面压入 + 胶，上面留 1.2）
blank=H.clean(blank,name='option_well_plug')
H.to_trimesh(blank).export('parts/option_well_plug.stl')
print('堵头 %.1f g；和主壳 %.1f mm3；%d 块'%(blank.volume()/1000*1.01,(blank^shell_out).volume(),len(blank.decompose())))
parts=dict(base=base, ring=ring, slip=slip.translate(list(C)), stage=place(stage), head=place(pitch(head)), lens=place(pitch(lens)),
           laser_ring=place(pitch(lring)), emitter=place(pitch(emit)), led=place(pitch(led)), beam=place(pitch(beam)))
for k,m in parts.items(): H.to_trimesh(m).export(out+k+'.stl')
np.save(out+'frame.npy', np.array([C, C+hcp, C+np.array([las[0],las[1],zf])]))
# ---- 自检 ----
sh=shell_out
print('主壳 %d 块；底座 %d 块'%(len(sh.decompose()),len(base.decompose())))
print('台面中心 C', np.round(C,1), '偏航舵机机身朝', dpan, '（台面 y %.1f）'%C[1])
print('偏航舵机在底座内腔外 %.1f mm3；和主壳 %.1f'%((pan_env(C,dpan,0.0)-base_i).volume(), (pan_env(C,dpan,0.0)^sh).volume()))
sl=slip.translate(list(C))
print('滑环：碰舵盘 %.1f、碰底座（台面以外）%.1f mm3；簧片刷在任何偏航角碰底座 / 舵盘 %.1f / %.1f mm3；振动马达在计算舱外 %.1f'%((sl^horn).volume(),(sl^(base-cylY(15,C[1]-W,C[1],C[0],C[2]))).volume(),max((brush.rotate([0,a_,0]).translate(list(C))^base).volume() for a_ in range(0,360,15)),max((brush.rotate([0,a_,0]).translate(list(C))^horn).volume() for a_ in range(0,360,15)),(vib-armR_i).volume()))
print('转台整圈（每 15°）碰底座：',[a_ for a_ in range(0,360,15) if (stage.rotate([0,a_,0]).translate(list(C))^base).volume()>0.5])
print('俯仰舵机在左臂内腔外 %.1f；XIAO 在计算舱内腔外 %.1f；相机 / 激光模组在传感头内腔外 %.1f / %.1f；两者重叠 %.1f'%((servo_t-armL_i).volume(),(xiao-armR_i).volume(),(cam_mod-hin).volume(),(las_mod-hin).volume(),(cam_mod^las_mod).volume()))
# 俯仰范围：传感头扫过 -45..+60 时碰不碰叉架 / 转台
bad=[]
for t_ in range(-35,61,5):
    hh=head_o.translate(-hcp).rotate([-t_,0,0]).translate(hcp)
    if (hh^stage).volume()>0.5: bad.append(t_)
print('传感头俯仰时碰叉架的角度：', bad)
for k in ('base','stage','head'): print(k,'和主壳 %.1f mm3；体积 %.1f cm3（%.1f g）'%((parts[k]^sh).volume(),parts[k].volume()/1000,parts[k].volume()/1000*1.01))
allp=[H.to_trimesh(parts[k]) for k in ('base','stage','head')]
print('翻倒 0…60°（8 个方向）插头碰主壳最多 %.2f mm3'%max((pe.transform(T)^sh).volume() for T in tilt_poses(C,10.0)))
print('最高点 y %.1f（主壳 151.0）；x 范围 %.1f … %.1f（主壳 ±108.7）'%(max(m.bounds[1][1] for m in allp), min(m.bounds[0][0] for m in allp), max(m.bounds[1][0] for m in allp)))
