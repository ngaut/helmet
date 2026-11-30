"""装上头顶炮塔以后：模拟佩戴（姿态间隙）+ 物理（重量重心、颈部力矩、转动惯量、磁吸保持、炮塔自身反作用）。"""
import numpy as np, trimesh, math, os, headform as HF, helmet as H
from scipy.spatial import cKDTree
P=H.P; g=9.81
OUT='parts'
def mesh_items(skip=()):
    it=[]
    for f in sorted(os.listdir(OUT)):
        n=f[:-4]
        if not f.endswith('.stl') or n.startswith(('option_','tool_')) or n in skip: continue
        it.append((n,trimesh.load(os.path.join(OUT,f)),H.density_of(n)))
    return it
def inertia_of(items, ref):
    """items: (名字, trimesh 或 点, 质量 g 或 密度)。返回 总质量 kg, 重心 mm, 绕 ref 的惯量张量 kg·m²"""
    M=0; S=np.zeros(3); I=np.zeros((3,3))
    for n,o,q in items:
        if isinstance(o,trimesh.Trimesh):
            m=o.volume/1000*q/1000; c=o.center_mass; Ic=o.moment_inertia/o.volume*m*1e-6    # trimesh 惯量按单位密度、mm⁵
        else:
            m=q/1000; c=np.asarray(o,float); Ic=np.zeros((3,3))
        d=(c-ref)/1000; I+=Ic+m*(np.dot(d,d)*np.eye(3)-np.outer(d,d)); M+=m; S+=m*c
    return M,S/M,I
bez_rear=trimesh.load(f'{OUT}/bezel_rear.stl').center_mass; pod=trimesh.load(f'{OUT}/pod_cover.stl').center_mass
hw=[('徽章 左',[110,0,2],40),('徽章 右',[-110,0,2],40),('徽章 后',bez_rear,40),('舵机 左',[85,58,34],21),('舵机 右',[-85,58,34],21),
    ('电池+主板+磁铁螺丝',pod,95),('内衬',[0,60,0],60),('下巴带等',[0,-60,20],37),
    ('喷漆（主壳浅灰、转环橙）',trimesh.load(f'{OUT}/shell.stl').center_mass,(trimesh.load(f'{OUT}/shell.stl').area/200+50)*H.PAINT['t_um']*1e-4*H.PAINT['density'])]
base_items=mesh_items()+[(n,p,m) for n,p,m in hw]
C,hcg,_=np.load('parts/turret/frame.npy'); hc=hcg-C
name,th,ph='top_c',0.04,math.pi/2
pt,n,u,v=H.bay_axes(P,th,ph)
tur_print=[(k,trimesh.load(f'parts/turret/{k}.stl'),H.density_of('turret_'+k)) for k in ('base','stage','head')]
tur_hw=[('偏航舵机 STS3032',C+np.array([0,-14,-8]),20.6),('俯仰舵机',C+np.array([-28,hc[1],-6]),13.1),('XIAO+IMU',C+np.array([24,11,-4]),7.0),
        ('相机+激光',C+np.array([0,hc[1],8]),3.0),('磁铁×3',pt+n*4.5,3.4),('弹簧针×7+线',pt+n*12,5.0),('振动马达（估）',C+np.array([24,11,-12]),1.0),('PTFE 圈 + 黄铜滑环 4 圈 + 簧片刷（估）',C+np.array([0,3,0]),1.6),
        ('喷漆（底座、转台浅灰）',C,sum(trimesh.load(f'parts/turret/{k}.stl').area for k in ('base','stage'))/200*H.PAINT['t_um']*1e-4*H.PAINT['density'])]
with_items=mesh_items()+[(n_,p_,m_) for n_,p_,m_ in hw]+tur_print+tur_hw
lo=np.array([0,-105.0,-40.0]); headcg=np.array([0,30.0,0])
M0,c0,I0=inertia_of(base_items,lo); M1,c1,I1=inertia_of(with_items,lo)
print('## 1 重量、重心')
print(f'  不装：{M0*1000:.0f} g，重心 {np.round(c0,1)}；装炮塔：{M1*1000:.0f} g，重心 {np.round(c1,1)}')
print(f'  装炮塔后离头重心：前后 {c1[2]-headcg[2]:+.1f} mm（关卡 ±15）、左右 {c1[0]:+.1f} mm、上下 {c1[1]-headcg[1]:+.1f} mm；重量关卡 1100 g：{"过" if M1*1000<=1100 else "不过"}')
# 头（假设 4.5 kg，均匀椭球 155 × 230 × 185，重心 (0,30,0)）
mh=4.5; a,b_,cz=0.155/2,0.23/2,0.185/2
Ih=mh/5*np.diag([b_**2+cz**2, a**2+cz**2, a**2+b_**2]); d=(headcg-lo)/1000; Ih=Ih+mh*(np.dot(d,d)*np.eye(3)-np.outer(d,d))
print('## 2 颈部静力矩（绕颈根，重力 × 水平力臂；头按 4.5 kg 算作对比）')
def posture(X,kind,deg):
    X=np.atleast_2d(X)
    if kind=='nod': return HF.neck_move(X,deg)
    a_=math.radians(deg)
    R=np.array([[math.cos(a_),-math.sin(a_),0],[math.sin(a_),math.cos(a_),0],[0,0,1]]) if kind=='side' else np.array([[math.cos(a_),0,math.sin(a_)],[0,1,0],[-math.sin(a_),0,math.cos(a_)]])
    piv=lo if kind=='side' else np.array([0,0,-20.0])
    return (X-piv)@R.T+piv
for lab,kind,deg in (('正常站立','nod',0),('低头 35°','nod',35),('仰头 50°','nod',-50),('往炮塔那侧歪 35°','side',-35)):
    out=[]
    for M_,c_ in ((M0,c0),(M1,c1)):
        cc=posture(c_,kind,deg)[0]; hh=posture(headcg,kind,deg)[0]
        arm=np.array([cc[0]-lo[0],cc[2]-lo[2]]); harm=np.array([hh[0]-lo[0],hh[2]-lo[2]])
        out.append((np.linalg.norm(M_*g*arm/1000), np.linalg.norm((M_*g*arm+mh*g*harm)/1000)))
    print(f'  {lab}：头盔自身 {out[0][0]:.2f} → {out[1][0]:.2f} N·m；头 + 头盔合计 {out[0][1]:.2f} → {out[1][1]:.2f} N·m（{100*(out[1][1]/out[0][1]-1):+.1f}%）')
print('## 3 转动惯量（绕颈根；含头）')
for k,lab in ((0,'点头（绕左右轴）'),(2,'歪头（绕前后轴）'),(1,'转头（绕竖直轴）')):
    a0,a1=I0[k,k]+Ih[k,k],I1[k,k]+Ih[k,k]
    print(f'  {lab}：{a0*1000:.1f} → {a1*1000:.1f} g·m²（{100*(a1/a0-1):+.1f}%）')
alpha=2*math.pi*(math.pi/2)/0.5**2
dI=I1[1,1]-I0[1,1]
print(f'  快速转头（0.5 s 转 90°，峰值角加速度 {alpha:.0f} rad/s²）：炮塔多出的力矩 {dI*alpha:.3f} N·m')
print('## 4 磁吸会不会自己掉（目标总吸力 90 N）')
tM,tc,_=inertia_of(tur_print[:3]+tur_hw[:4]+tur_hw[5:],lo)
h=(tc-pt)@n; print(f'  炮塔本体 {tM*1000:.0f} g，重心离扩展位面 {h:.1f} mm')
Fm=90.0; r_piv=13.0; Mhold=Fm*r_piv/1000
for lab,acc in (('走路 1.5 g（含重力）',1.5*g),('跑跳 3 g',3*g),('跑跳 3 g + 快速转头',3*g+(5.0**2)*0.25+alpha*0.25)):
    Mt=tM*acc*h/1000; Fp=tM*acc
    print(f'  {lab}：翻倒力矩 {Mt:.3f} N·m（保持 {Mhold:.2f}，余量 ×{Mhold/Mt:.0f}）；直接拉开 {Fp:.1f} N（吸力 {Fm:.0f}）')
print('## 5 炮塔自己转的反作用')
mov=[(k,trimesh.load(f'parts/turret/{k}.stl'),H.density_of('turret_'+k)) for k in ('stage','head')]+tur_hw[1:4]
_,_,Ip=inertia_of(mov,C); Iyy=Ip[1,1]
for lab,al in (('正常转（0.03 s 加到 10 rad/s）',10/0.03),):
    print(f'  {lab}：转动部分绕偏航轴 {Iyy*1e6:.1f} kg·mm²，反作用 {Iyy*al*1000:.1f} mN·m')
Tst=0.3                                  # 偏航没有硬限位（360° 连续转）；突然卡住时毂里的打滑离合约 0.3 N·m 封顶
print(f'  偏航突然卡住（打滑离合 {Tst:.1f} N·m 封顶）：头 + 头盔转头惯量 {(I1[1,1]+Ih[1,1])*1000:.0f} g·m² → 头被拧的角加速度 {Tst/(I1[1,1]+Ih[1,1]):.1f} rad/s²')
