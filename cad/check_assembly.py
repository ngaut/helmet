"""装配（干涉、面罩开合、闭合限位、舵机、卡点）+ 佩戴（真人头模的间隙、视野、低头仰头转头、戴上摘下）+ 重量重心。
零件从 parts/ 读（先跑 helmet.py）。任何一道不通过，返回非 0。"""
import math, os, sys
import numpy as np
import trimesh
from scipy.spatial import cKDTree
from manifold3d import Manifold

import helmet as H
import headform as HF

P = H.P
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'parts')
parts = {os.path.basename(f)[:-4]: HF._to_manifold(trimesh.load(os.path.join(OUT, f))) for f in sorted(os.listdir(OUT)) if f.endswith('.stl') and not f.startswith(('option_', 'tool_'))}
res, G = [], []


def say(s):
    print(s); res.append(s)


def gate(name, value, ok, need):
    G.append((name, value, bool(ok), need))


py, pz = P['pivot']
_bd, _bt = P['badge']
xb = P['badge_floor_x']
BADGE_EAR = [H.x_cyl(_bd / 2, _bt, sd * (xb + _bt / 2 + 0.05), 0, P['slot_z'], 128) for sd in (-1, 1)]
BADGE_REAR = H.x_cyl(_bd / 2, _bt, xb + _bt / 2 + 0.05, 0, P['slot_z'], 128).transform(H.rear_T(P))
BADGES = BADGE_EAR + [BADGE_REAR]
BADGE_G = 40.0
MOVING = ('visor', 'visor_shield', 'servo_hub_l', 'servo_hub_r')
fixed_names = [k for k in parts if k not in MOVING]
fixed = Manifold.batch_boolean([parts[k] for k in fixed_names], H.OpType.Add)
moving = Manifold.batch_boolean([parts[k] for k in MOVING], H.OpType.Add)

say('## 1 零件两两干涉（闭合状态，> 0.05 cm3 记为干涉；徽章按 Ø60 × 15 的成品算）')
names = list(parts); bad = 0
for i in range(len(names)):
    for j in range(i + 1, len(names)):
        v = (parts[names[i]] ^ parts[names[j]]).volume() / 1000
        if v > 0.05:
            say(f'  干涉 {names[i]} × {names[j]}: {v:.2f} cm3'); bad += 1
bb = 0.0
for b in BADGES:
    bb += (b ^ (fixed + moving)).volume()
say(f'  共 {bad} 处；三枚徽章和零件重叠 {bb:.2f} mm3')
gate('零件两两不干涉', f'{bad} 处', bad == 0, '0')
gate('三枚徽章放得进座子', f'{bb:.2f} mm3', bb < 0.5, '0')

say(f'## 2 面罩开合（绕转轴 (y {py}, z {pz}) 0→{P["open_deg"]}°，每 5°）')
worst, gmin = 0.0, 1e9
for a in range(0, P['open_deg'] + 1, 5):
    mv = H.rot_x_about(moving, -a, py, pz)
    v = (mv ^ fixed).volume()
    worst = max(worst, v)
    if a >= 5:
        gmin = min(gmin, mv.min_gap(fixed, 5))
say(f'  最大重叠 {worst:.2f} mm3；离开闭合位以后到固定件最近 {gmin:.2f} mm')
gate('面罩开合全程不碰固定件', f'{worst:.2f} mm3', worst < 0.5, '0')
gate('面罩离开闭合位后的活动间隙', f'{gmin:.2f} mm', gmin >= 0.6, '≥ 0.6')
# 闭合限位：面罩片下沿压在下颌护板挡边上
sh = parts['visor_shield']
CHIN = parts['chin_bar'] if 'chin_bar' in parts else parts['shell'] ^ H.box(-82, 82, -300, -47, 0, 300)   # 可拆护杠（装上）
g0 = sh.min_gap(CHIN, 5)
over = (H.rot_x_about(sh, 1.0, py, pz) ^ CHIN).volume()
say(f'  闭合位：面罩片离下颌护板 {g0:.2f} mm；再往下压 1° 和挡边重叠 {over:.1f} mm3（= 碰到限位）')
gate('闭合限位：面罩片落在下颌护板挡边上', f'间隙 {g0:.2f} mm、再压 1° 碰上', g0 < 1.5 and over > 0.5, '间隙 < 1.5 且再压 1° 就碰')

say('## 3 舵机和卡点')
dens = {'visor_shield': 1.27}
def mass_props(names_):
    m_tot, c_tot = 0.0, np.zeros(3)
    for n in names_:
        tm = H.to_trimesh(parts[n]); g_ = tm.volume / 1000 * H.density_of(n)
        m_tot += g_; c_tot += g_ * tm.center_mass
    return m_tot, c_tot / m_tot
mv_g, mv_c = mass_props(MOVING)
arm = math.hypot(mv_c[1] - py, mv_c[2] - pz)
tq_max = mv_g / 1000 * 9.81 * arm / 1000 / 0.0981          # kg·cm（重心臂水平时）
rated5 = 1.5 * 5.0 / 6.0
say(f'  面罩（眉带 + 侧框 + 面罩片 + 转环）{mv_g:.0f} g，重心离转轴 {arm:.0f} mm；最大重力矩 {tq_max:.2f} kg·cm，两个舵机分摊每个 {tq_max / 2:.2f}')
gate('每个舵机最大负载（5 V）', f'{tq_max / 2:.2f} kg·cm', tq_max / 2 <= rated5 * 0.7, f'≤ 5 V 额定 {rated5:.2f} 的 70%')
hold, climb = H.detent_hold(P)
hold_kgcm = 2 * hold / 0.0981
say(f'  打开位卡点保持力矩两侧合计 {2 * hold:.3f} N·m = {hold_kgcm:.2f} kg·cm')
gate('打开位卡点托得住面罩（断电也不自己合上）', f'{hold_kgcm:.2f} kg·cm', hold_kgcm >= 1.1 * tq_max, f'≥ 1.1 × 最大重力矩 {tq_max:.2f}')
body, ball = H.plunger_parts(P, 1)
bgap = body.min_gap(H.rot_x_about(parts['visor'], -P['open_deg'], py, pz), 5)
say(f'  柱塞体端面离面罩 {bgap:.2f} mm')
gate('卡点：柱塞体不碰面罩', f'{bgap:.2f} mm', bgap >= 0.3, '≥ 0.3')

say('## 4 佩戴：真人头模（开源头模，头宽 155、头长 185）的间隙')
head = HF.head_solid(ears=True)
head_ne = HF.head_solid(ears=False)
hard = Manifold.batch_boolean([parts[k] for k in parts if k not in ('visor_shield',)], H.OpType.Add)
skull = head_ne ^ H.box(-300, 300, 10, 300, -300, 300)          # 耳孔以上 10 mm 的头（内衬垫在这里）
doors = parts['servo_door_l'] + parts['servo_door_r']
hinge_zone = H.box(-300, 300, -64, -30, -58, -5)                # 耳后舵机舱
g_door = (doors + (parts['shell'] ^ hinge_zone)).min_gap(head_ne, 40)
_Ct = np.load(os.path.join(HERE, 'parts/turret/frame.npy'))[0] if os.path.exists(os.path.join(HERE, 'parts/turret/frame.npy')) else None
well_zone = H.box(_Ct[0] - 30, _Ct[0] + 30, 110, _Ct[1], _Ct[2] - 40, _Ct[2] + 22) if _Ct is not None else H.box(0, 0.1, 0, 0.1, 0, 0.1)   # 头顶炮塔凹坑
g_well = (parts['shell'] ^ well_zone).min_gap(head_ne, 40)
rest = Manifold.batch_boolean([parts[k] for k in parts if k not in ('visor_shield', 'servo_door_l', 'servo_door_r', 'shell')] + [parts['shell'] - hinge_zone - well_zone], H.OpType.Add)
g_rest = rest.min_gap(skull, 40)
say(f'  头 → 耳后舵机舱 / 盖板 {g_door:.1f} mm；头（耳孔以上）→ 其余硬件 {g_rest:.1f} mm（放 8–15 mm 内衬）')
say(f'  头 → 头顶炮塔凹坑 {g_well:.1f} mm（这一小块内衬 6 mm）')
gate('头 → 头顶炮塔凹坑', f'{g_well:.1f} mm', g_well >= 7.0, '≥ 7')
gate('头 → 耳后舵机舱', f'{g_door:.1f} mm', g_door >= 4.0, '≥ 4')
gate('头 → 其余硬件（内衬空间）', f'{g_rest:.1f} mm', g_rest >= 10.0, '≥ 10（8 mm 内衬 + 2 mm 余量）')
ears = head ^ H.box(-300, -70, -40, 40, -40, 40) + (head ^ H.box(70, 300, -40, 40, -40, 40))
g_ear = hard.min_gap(ears, 30)
say(f'  耳朵 → 硬件最近 {g_ear:.1f} mm')
gate('耳朵 → 硬件', f'{g_ear:.1f} mm', g_ear >= 3.0, '≥ 3')
face = head ^ H.box(-60, 60, -110, 40, 40, 300)
g_shield = parts['visor_shield'].min_gap(face, 40)
g_chin = CHIN.min_gap(face, 40)
say(f'  脸（含鼻尖）→ 透明面罩片 {g_shield:.1f} mm；→ 下颌护板 {g_chin:.1f} mm')
gate('鼻尖 / 脸 → 透明面罩片', f'{g_shield:.1f} mm', g_shield >= 15.0, '≥ 15')
gate('下巴 / 嘴 → 下颌护板', f'{g_chin:.1f} mm', g_chin >= 12.0, '≥ 12')
# 眼镜：镜片前表面在角膜前 12 mm、宽 52 × 高 38，镜腿沿太阳穴往后
E0 = (HF.EYES[0] + HF.EYES[1]) / 2
lens = []
for e in HF.EYES:
    s_ = 1 if e[0] > 0 else -1
    pts = [(e[0] + s_ * dx, e[1] + dy, e[2] + 21) for dx in (-22, 28) for dy in (-15, 15)]
    lens.append(Manifold.hull_points(pts + [(x, y, z - 2) for (x, y, z) in pts]))
_hm = HF.head_mesh(True)
def _side_x(y, z, s_):
    q, _ = HF.surf_point([s_, 0, 0], 1.5, origin=(0, y, z), field='D'); return abs(q[0]) - 1.5
temples = []
for s_ in (-1, 1):                                                  # 镜腿贴着太阳穴（离头 1 mm、宽 3、厚 2），从镜框外侧一直到耳朵上面
    yt = HF.EYES[0][1] + 8
    pts = []
    for z_ in np.linspace(HF.EYES[0][2], 0, 7):
        xs = _side_x(yt, z_, s_) + 1.0
        pts += [(s_ * xs, yt, z_), (s_ * (xs + 2), yt, z_), (s_ * xs, yt + 3, z_), (s_ * (xs + 2), yt + 3, z_)]
    temples += [Manifold.hull_points(pts[i:i + 8]) for i in range(0, len(pts) - 4, 4)]
    e_ = HF.EYES[1] if s_ > 0 else HF.EYES[0]
    xl = e_[0] + s_ * 28
    temples.append(Manifold.hull_points([(xl, yt, e_[2] + 21), (xl, yt + 3, e_[2] + 21), (xl, yt, e_[2] + 19), (xl, yt + 3, e_[2] + 19)] + pts[:4]))   # 镜框外角到镜腿
glasses = Manifold.batch_boolean(lens + temples, H.OpType.Add)
g_gl = (parts['visor_shield'] + parts['visor']).min_gap(glasses, 30)
g_gl_hard = hard.min_gap(glasses, 30)
say(f'  眼镜（镜片在角膜前约 10 mm）→ 面罩片 / 眉框 {g_gl:.1f} mm；眼镜腿 → 硬件 {g_gl_hard:.1f} mm')
gate('眼镜 → 面罩', f'{g_gl:.1f} mm', g_gl >= 8.0, '≥ 8')
gate('眼镜腿 → 硬件', f'{g_gl_hard:.1f} mm', g_gl_hard >= 2.0, '≥ 2（镜腿压在内衬里）')
gm = 1e9
for a in range(5, P['open_deg'] + 1, 10):
    gm = min(gm, H.rot_x_about(moving, -a, py, pz).min_gap(head + glasses, 30))
say(f'  开合全程面罩 → 头 / 眼镜 最近 {gm:.1f} mm')
gate('开合全程面罩不碰头和眼镜', f'{gm:.1f} mm', gm >= 6.0, '≥ 6')

say('## 5 佩戴：视野（从两眼打射线，透明面罩片不算挡）')
opaque = Manifold.batch_boolean([parts[k] for k in parts if k != 'visor_shield'], H.OpType.Add)
otm = H.to_trimesh(opaque)
h_, up_, dn_ = P['fov']
blocked = []
for e in HF.EYES:
    s_ = 1 if e[0] > 0 else -1
    dirs = []
    for az in np.linspace(-30, h_, 28):          # 往外（颞侧）到 105°，往里到 30°（再往里是另一只眼和鼻子）
        lo_el = -dn_ if abs(az) <= 20 else -20.0  # 正前方 ±20° 往下 45°；侧面往下 20°
        for el in np.linspace(lo_el, up_, 12):
            a_, e_ = math.radians(s_ * az), math.radians(el)
            dirs.append((math.cos(e_) * math.sin(a_), math.sin(e_), math.cos(e_) * math.cos(a_), az, el))
    D = np.array([d[:3] for d in dirs])
    O = np.repeat(e[None], len(D), 0) + D * 3
    hit = otm.ray.intersects_any(O, D)
    for k in np.nonzero(hit)[0]:
        loc, _, _ = otm.ray.intersects_location(O[k:k + 1], D[k:k + 1])
        if len(loc) and np.linalg.norm(loc[0] - e) < 400:
            blocked.append(('右眼' if s_ > 0 else '左眼', round(dirs[k][3]), round(dirs[k][4])))
say(f'  要求：每只眼往外 {h_:.0f}°、往里 30°，往上 {up_:.0f}°，正前方 ±20° 往下 {dn_:.0f}°、侧面往下 20°；被挡的方向 {len(blocked)} 条 {blocked[:6]}')
gate('视野（双眼）不被挡', f'{len(blocked)} 条', not blocked, '0')

say('## 6 佩戴：低头、仰头、侧弯、转头（肩颈模型，离脖子 / 胸口 / 肩）')
T = HF.torso_mesh()
tp, _ = trimesh.sample.sample_surface_even(T, 200000)
tp = tp[~((tp[:, 1] > -100) & (tp[:, 2] > 10))]                  # 下颌底下那片属于头，跟头一起动
tree = cKDTree(tp)
allm = H.to_trimesh(fixed + moving)
S, _ = trimesh.sample.sample_surface_even(allm, 60000)
def near(X):
    d, _ = tree.query(X); return float(d.min())
rom = {}
rom['低头 35°'] = near(HF.neck_move(S, 35))
rom['仰头 50°'] = near(HF.neck_move(S, -50))
a = math.radians(35); R = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]]); piv = np.array([0, -105, -40])
rom['侧弯 35°'] = min(near((S - piv) @ R.T + piv), near((S - piv) @ R + piv))
a = math.radians(70); R = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]]); piv = np.array([0, 0, -20])
rom['转头 70°'] = min(near((S - piv) @ R.T + piv), near((S - piv) @ R + piv))
say('  ' + '；'.join(f'{k} 最近 {v:.1f} mm' for k, v in rom.items()))
for k, v in rom.items():
    gate(f'{k} 不碰脖子 / 胸口 / 肩', f'{v:.1f} mm', v >= 5.0, '≥ 5')

say('## 7 佩戴：戴上（头从下往上钻进去；耳朵能折，用去耳头型；头皮压 2 mm 以内）' + ('——护杠先不装，戴好再插' if P.get('chin_detach') else ''))
# 压进量按"超出硬壳内表面多少"算（距离场 + 那个方向上有没有壳）——
# 后者在头整个穿过 2 mm 薄壁时会把穿过去的点当成在壳外面（压进量被低估），壳外面加了加强带以后又会突然变大。
hp, _ = trimesh.sample.sample_surface_even(H.to_trimesh(head_ne), 6000)
_so, _w = P['shell_out'], P['wall']
_vi, _ci = P['visor_in'], P['chin_in']
_keep = lambda Q: H.rim_keep(P, Q) & ~H.in_opening(P, Q)
_y0, _y1 = P['chin_y2']
_chin_m = lambda Q: (Q[:, 1] >= _y0 - 1) & (Q[:, 1] <= _y1 + 7) & (Q[:, 2] >= P['chin_back_z'])
_DETACH = bool(P.get('chin_detach'))
_FAC = H.facet_planes(P) if P.get('mecha', {}).get('facets') else None                       # 可拆护杠：先戴半盔（护杠不在），戴好再插护杠（装护杠的路径在 check_hardware 第 5 节）
_doors = [H.to_trimesh(parts[k]) for k in ('servo_door_l', 'servo_door_r')]
# 两侧耳部模块 + 护杠插座（比主壳内表面离头近、又不在距离场里）：按网格算有没有压进去
_doors += [H.to_trimesh(parts['shell'] ^ H.box(s_ * 79 if s_ > 0 else -130, 130 if s_ > 0 else -79, -100, -20, 0, 50)) for s_ in (-1, 1)]
_dbb = [d_.bounds for d_ in _doors]
from scipy.ndimage import binary_fill_holes
_INSIDE = {}
for _f in ('Dc', 'Dh'):                                    # 距离场是无符号的：在头里面的点也是正数，要先分出里外
    _D, _lo, _h = HF._field(_f)
    _INSIDE[_f] = (binary_fill_holes(_D < 1.0), _lo, _h)
def _inside(X, f):
    g, lo, h = _INSIDE[f]
    q = np.clip(np.round((X - lo) / h).astype(int), 0, np.array(g.shape) - 1)
    return g[q[:, 0], q[:, 1], q[:, 2]]
def pen(X):
    out = np.zeros(len(X))
    if _FAC is not None:                                              # 折面壳：按平面算超出内表面多少（离最“违反”的那块板的距离）
        N_, C_ = _FAC
        sd_ = X @ N_.T - (C_ - _w)[None, :]
        dmax_ = sd_.max(1)
        k = np.where(dmax_ > 0)[0]
        if len(k):
            Q = H.facet_project(P, X[k], _w / 2)
            m = _keep(Q)
            out[k[m]] = np.maximum(out[k[m]], dmax_[k][m])
    for fld, inner_d, mid, mask in ((() if _FAC is not None else (('Dc', _so - _w, _so - _w / 2, _keep),)) + (() if _DETACH else (('Dh', _vi - _ci, _vi + (_w - _ci) / 2, _chin_m),))):
        d = HF.dist(X, field=fld)
        d[_inside(X, fld)] = 0.0
        k = np.where(d > inner_d)[0]
        if len(k):
            n_ = HF.normal(X[k], field=fld)
            n_ /= np.linalg.norm(n_, axis=1, keepdims=True) + 1e-12
            Q = X[k] - n_ * (d[k] - mid)[:, None]
            m = mask(Q)
            out[k[m]] = np.maximum(out[k[m]], d[k][m] - inner_d)
    for dm, bb in zip(_doors, _dbb):                                  # 舵机仓盖板、耳部模块 + 插座（比壳内表面离头近）
        k = np.where(np.all((X > bb[0] - 3) & (X < bb[1] + 3), axis=1))[0]
        if len(k):
            sd_ = trimesh.proximity.signed_distance(dm, X[k])           # 正 = 在盖板里面
            out[k] = np.maximum(out[k], np.clip(sd_, 0, None))
    return float(out.max())
DY = list(range(-180, 1, 5)); DZ = list(range(-42, 43, 6)); TL = list(range(-35, 36, 7))   # 半盔戴上时头盔前后能晃 ±42 mm、翘 ±35°（护杠不在）
hc_ = np.array([0, 30.0, 0])
def tilt(X, deg):
    a_ = math.radians(deg); c_, s_ = math.cos(a_), math.sin(a_)
    R_ = np.array([[1, 0, 0], [0, c_, -s_], [0, s_, c_]]); return (X - hc_) @ R_.T + hc_
HPT = {t: tilt(hp, t) for t in TL}
PEN = np.array([[[pen(HPT[t] + np.array([0, dy, dz])) for t in TL] for dz in DZ] for dy in DY])
# 最省力的连续路径：每往上 5 mm，前后最多挪 6 mm、点头 / 仰头最多变 7°；路径上最深压进量最小（minimax 动态规划）；最后要正着戴好（点头 0°）
nZ, nT = len(DZ), len(TL)
best = PEN[0].copy()
for i in range(1, len(DY)):
    nb = np.full((nZ, nT), np.inf)
    for j in range(nZ):
        for k in range(nT):
            m_ = min(best[jj, kk] for jj in (j - 1, j, j + 1) for kk in (k - 1, k, k + 1) if 0 <= jj < nZ and 0 <= kk < nT)
            nb[j, k] = max(m_, PEN[i, j, k])
    best = nb
worst_path = float(best[:, TL.index(0)].min())
say(f'  头从下面 180 mm 一路往上到戴好（每往上 5 mm 前后最多挪 6 mm、翘起最多变 7°；前后 ±42 mm、翘 ±35° 以内）：一路上最深压进 {worst_path:.1f} mm')
gate('戴得上（头皮最多压 2 mm）', f'{worst_path:.1f} mm', worst_path <= 2.0, '≤ 2')

say('## 8 重量和重心')
mass = {}
for n in parts:
    mass[n] = H.to_trimesh(parts[n]).volume / 1000 * H.density_of(n)
_paint_cm2 = H.to_trimesh(parts['shell']).area / 200 + 2 * 25.0        # 主壳外表面（约总表面的一半）浅灰 + 两个转环外圈信号橙
PAINT_G = _paint_cm2 * H.PAINT['t_um'] * 1e-4 * H.PAINT['density']
hw = dict(喷漆=PAINT_G, 徽章3枚=3 * BADGE_G, 舵机2个=2 * 21.0, 电池=55.0, 主板=15.0, 磁铁和螺丝=25.0, 内衬=60.0, 下巴带=25.0, 护杠手拧螺丝和螺母=4.0, Y形前带和分带扣=8.0)
tot = sum(mass.values()) + sum(hw.values())
cg = np.zeros(3)
for n in parts:
    cg += mass[n] * H.to_trimesh(parts[n]).center_mass
pod_c = H.to_trimesh(parts['pod_cover']).center_mass
cg += 3 * 0 + BADGE_G * (np.array([110, 0, 2]) + np.array([-110, 0, 2])) + BADGE_G * np.array(H.to_trimesh(BADGE_REAR).center_mass)
cg += PAINT_G * np.array(H.to_trimesh(parts['shell']).center_mass)
cg += 2 * 21.0 * np.array([0, 58, 34]) + (55 + 15 + 25) * pod_c + 8.0 * np.array([88, -66, 50]) + 60 * np.array([0, 60, 0]) + 25 * np.array([0, -60, 20])
cg /= tot
head_cg = np.array([0.0, 30.0, 0.0])
say(f'  打印件 {sum(mass.values()):.0f} g + 五金电子约 {sum(hw.values()):.0f} g = {tot:.0f} g；重心 (x {cg[0]:.0f}, y {cg[1]:.0f}, z {cg[2]:.0f})，'
    f'离头的重心（约在耳孔上方 30 mm）往前 {cg[2] - head_cg[2]:.0f} mm、往上 {cg[1] - head_cg[1]:.0f} mm')
gate('整盔重量', f'{tot:.0f} g', tot <= 1100, "≤ 1100 g")
gate('重心前后不偏（脖子不用一直使劲）', f'{cg[2] - head_cg[2]:.0f} mm', abs(cg[2] - head_cg[2]) <= 15, '离头的重心前后 ≤ 15 mm')

fail = [g for g in G if not g[2]]
say('## 结果')
for (n_, v_, ok_, need_) in G:
    say(f'  {"通过" if ok_ else "不通过"}  {n_}：{v_}（要求 {need_}）')
say(f'  共 {len(G)} 项，不通过 {len(fail)} 项')
open(os.path.join(HERE, 'build/reports/check_assembly.txt'), 'w').write('\n'.join(res) + '\n')
sys.exit(1 if fail else 0)
