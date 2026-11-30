"""物理校验：面罩在各种头部姿态下会不会自己动、舵机电流和电池、面罩落下的冲击、风、下巴带走向、
电池晒太阳的温度、呼吸。读 parts/*.stl（先跑构建）。重量重心、舵机扭矩、戴上摘下、耳朵在 check_assembly.py 里。

    PYTHONPATH=. python3 check_physics.py      # → build/reports/check_physics.txt（不通过返回非 0）

单位：长度 mm、质量 g，力矩写明 N·m 或 kg·cm。舵机参数、热阻、CO2 都是估算，写在旁边。
"""
import math, os, sys, glob
import numpy as np, trimesh
import helmet as H
import headform as HF

P = H.P
HERE = os.path.dirname(os.path.abspath(__file__))
py, pz = P['pivot']
G9 = 9.81
res, G = [], []


def say(s):
    print(s, flush=True); res.append(s)


def gate(name, value, ok, need):
    G.append((name, value, ok, need))


def load(n):
    return trimesh.load(os.path.join(HERE, 'parts', n + '.stl'))


DENS = {'visor_shield': 1.27}            # PETG；其余 PA12（P['density']）

# ------------------------------------------------------------------ 1 面罩质量特性
say('## 1 面罩质量特性（眉带 + 侧框、透明面罩片、两个转环；另加胶和 PTFE 滑块约 6 g，按眉带重心算）')
items = []
for n in ('visor', 'visor_shield', 'servo_hub_l', 'servo_hub_r'):
    t = load(n); t.density = H.density_of(n) / 1000.0
    items.append((t.mass, np.array(t.center_mass), np.array(t.moment_inertia), n))
m_v = sum(i[0] for i in items) + 6.0
c_v = (sum(i[0] * i[1] for i in items) + 6.0 * items[0][1]) / m_v
dy, dz = c_v[1] - py, c_v[2] - pz
r_v = math.hypot(dy, dz)
I_v = sum(I[0, 0] + m * ((c[1] - py) ** 2 + (c[2] - pz) ** 2) for m, c, I, _ in items) + 6.0 * r_v ** 2
I_v *= 1e-9                                                                 # kg·m²
say(f'  面罩 {m_v:.0f} g，重心离转轴 {r_v:.1f} mm（转轴下 {-dy:.1f}、前 {dz:.1f}），绕转轴转动惯量 {I_v * 1e4:.2f} × 10⁻⁴ kg·m²')
mgr = m_v / 1000 * G9 * r_v / 1000
say(f'  最大重力矩（重心臂水平时）{mgr:.3f} N·m = {mgr / 0.0981:.2f} kg·cm')


def tq(a, pitch_up, gload=1.0):
    """面罩开到 a°、头往上仰 pitch_up°（低头为负）时的重力矩，N·m；正 = 往闭合方向（往下）。"""
    t = math.radians(a + pitch_up)
    # 闭合时重心在转轴前下方；面罩转 a° 往上开 = 重心绕 x 轴往上转
    yy = dy * math.cos(t) + dz * math.sin(t)
    zz = -dy * math.sin(t) + dz * math.cos(t)
    return gload * m_v / 1000 * G9 * zz / 1000


# ------------------------------------------------------------------ 2 面罩会不会自己动
say('## 2 面罩会不会自己动（舵机不出力时）')
hold1, climb = H.detent_hold(P)
hold = 2 * hold1
closed_g = [b for b in range(-90, 91) if tq(0, b) > 0]
say(f'  闭合、只靠重力：低头到 {-min(closed_g)}° 以内、仰头到 {max(closed_g)}° 以内，重力把面罩片压在下颌护板挡边上；再低头重力就往外掀')
cl = P.get('detent_closed', False)
open_tq = max(max(-tq(0, b), 0.0) for b in range(-90, 91))               # 闭合位任意头部姿态下，重力往外掀的最大力矩
cap = (hold / open_tq) if open_tq > 0 else 99.0
if cl:
    say(f'  闭合位有卡点座孔：两侧保持 {hold:.3f} N·m，任意姿态（低头到 90°）重力往外掀最多 {open_tq:.3f} N·m → 能扛 {cap:.1f} g')
gate('闭合位：断电时任意低头 / 仰头（±90°）走路 1.5 g 面罩不被掀开', f'{cap:.1f} g' if cl else f'只靠重力：低头 {-min(closed_g)}°',
     cl and cap >= 1.5, '闭合卡点保持 ≥ 1.5 × 最大掀开力矩')
say(f'  打开 {P["open_deg"]}°：卡点两侧合计 {hold:.3f} N·m（{hold / 0.0981:.2f} kg·cm），最大重力矩 {mgr:.3f} N·m，安全系数 {hold / mgr:.2f}')
worst = max(abs(tq(P['open_deg'], b)) for b in range(-60, 61))
for b in (0, -30, -45, -60):
    say(f'  打开、低头 {-b}°：卡点能扛 {hold / max(abs(tq(P["open_deg"], b)), 1e-6):.1f} g 的竖直加速度（走路脚落地 1.2–1.5 g，跑跳 2–3 g）')
gate('打开位：头在 ±60° 内任意姿态走路（1.5 g）卡点托得住', f'{hold / worst:.1f} g', hold / worst >= 1.5, '≥ 1.5 g')

# ------------------------------------------------------------------ 3 舵机电流和电池
say(f'## 3 舵机（两个，5 V；小齿轮直接带耳环转环，{P["visor_ratio"]:.2f}:1）')
V = 5.0
stall = 4.5 * V / 6.0; rated = 1.5 * V / 6.0; i_stall = 1.2 * V / 6.0
spd = 0.09 * 6.0 / V
lim = 0.60
T_open = 1.0
alpha = 4 * math.radians(P['open_deg']) / T_open ** 2
t_in = I_v * alpha
peak_g = max(abs(tq(a, 0)) for a in range(0, P['open_deg'] + 1))
peak_det = hold + abs(tq(P['open_deg'] - 3, 0))
eff = 0.9                                                                  # 伞齿轮 + 轴承效率
peak = max(peak_g + t_in, peak_det) / 2 / 0.0981 / eff / P.get('visor_ratio', 1.0)   # 舵机经小齿轮 → 转环，力矩除以减速比
say(f'  5 V：堵转 {stall:.2f}、额定 {rated:.2f} kg·cm，空载 {spd:.3f} s/60°（最快 {spd * P["open_deg"] / 60:.2f} s 开到 {P["open_deg"]}°），堵转电流约 {i_stall:.1f} A/个')
say(f'  按 {T_open:.1f} s 开合：惯性力矩 {t_in:.4f} N·m；最大重力矩 {peak_g:.3f} N·m；进出卡点 {peak_det:.3f} N·m；齿轮效率按 {eff:.0%}')
say(f'  每个舵机最大需求 {peak:.2f} kg·cm = 5 V 堵转的 {peak / stall * 100:.0f}%（扭矩限制 {lim * 100:.0f}%）')
gate('舵机：进出卡点和抬面罩都在扭矩限制以内', f'{peak:.2f} kg·cm', peak <= lim * stall, f'≤ {lim * 100:.0f}% × 5 V 堵转 {stall:.2f}')
i_lim = 2 * lim * i_stall + 0.1
i_bat = i_lim * V / 0.9 / 3.5
say(f'  扭矩限制 {lim * 100:.0f}% 时两个舵机最多约 {i_lim:.1f} A（5 V），电池侧约 {i_bat:.1f} A（3.5 V、升压效率 90%）')
gate('电池放电电流（扭矩限制 60%）', f'{i_bat:.1f} A', i_bat <= 3.0, '≤ 1C = 3 A（805060 普通软包）')
pinch = lim * stall * 2 * 0.0981 / 0.15
say(f'  夹手：面罩下沿离转轴约 150 mm，扭矩限制 {lim * 100:.0f}% 时那里最大夹紧力约 {pinch:.0f} N（固件防夹：电流超阈值 150 ms 内反向）')
gate('夹手：面罩下沿最大夹紧力', f'{pinch:.0f} N', pinch <= 50, '≤ 50 N（不夹伤手指；防夹在固件里再兜底）')

# ------------------------------------------------------------------ 4 落下、风
say('## 4 面罩被放手落下（小齿轮脱开、手一松），风')
for b in (0, -40):
    E = 0.0
    a0 = P['open_deg'] - 5
    for a in range(a0, 0, -1):                                             # 重力做功（逐度积分）
        E += max(tq(a, b), 0) * math.radians(1)
    w = math.sqrt(max(2 * E / I_v, 0))
    F_ = 2 * E / 0.003
    say(f'  头{"正着" if b == 0 else "低 40°"}从 {a0}° 落到闭合：{E:.2f} J，落座角速度 {w:.1f} rad/s，下沿速度 {w * 0.15:.1f} m/s；'
        f'按面罩片下沿弹 3 mm 算，挡边冲击力约 {F_:.0f} N（分在整条挡边上）')
gate('面罩自由落下的能量', f'{E:.2f} J', E <= 0.5, '≤ 0.5 J（PA12 挡边 + PETG 片不会裂；舵机通电时有阻尼）')
# 打开时：面罩片朝前上方，迎风投影面积按面罩片包围盒估
sh = load('visor_shield')
ext = sh.extents
A_open = ext[0] * ext[1] * 1e-6 * 0.6
arm_w = 0.07
wind_v = math.sqrt(max(hold - abs(tq(P['open_deg'], 0)), 0) / (0.5 * 1.2 * 1.2 * A_open * arm_w))
say(f'  风：打开时面罩迎风面约 {A_open:.3f} m²、力臂约 {arm_w * 1000:.0f} mm，阵风超过约 {wind_v:.0f} m/s 才吹得动卡点（舵机通电时还有舵机顶着）')
gate('打开位：阵风吹不动', f'{wind_v:.0f} m/s', wind_v >= 10, '≥ 10 m/s（5 级风；骑车 / 跑步迎风）')

# ------------------------------------------------------------------ 5 下巴带
say('## 5 下巴带')
st = P['strap']
hm = HF.head_mesh(True)
tor = HF.torso_mesh()
segs = []
for sd in (-1, 1):
    A, n_, s_, b_, B = H.strap_frame(P, sd)
    A2 = A + n_ * (st['gap'] / 2 + 0.3)
    segs.append((A2, B))
A2, B = segs[1]
pts = np.array([A2 + (B - A2) * t for t in np.linspace(0, 1, 80)])
_, dh, _ = trimesh.proximity.closest_point(hm, pts)
# 喉咙 / 脖子：躯干模型里下颌底下 8 mm 以下、在下巴后面（z < 下巴底中点）的部分；带子贴着下颌底是正常的
tv = tor.vertices
neck_pts = tv[(tv[:, 1] < -103) & (tv[:, 1] > -170) & (np.abs(tv[:, 0]) < 60)]
from scipy.spatial import cKDTree
dt = cKDTree(neck_pts).query(pts)[0]
jaw = hm.vertices[(np.abs(hm.vertices[:, 0]) < 8) & (hm.vertices[:, 2] > 40) & (hm.vertices[:, 2] < 90)][:, 1].min()
drop = A2[1] - B[1]
inside = [H.chin_inner_point(P, q[1], q[2])[0][0] > abs(q[0]) - 0.5 for q in pts[:30] if q[2] > 20]
say(f'  下巴带挂在耳后主壳的穿带座上（护杠拆不拆都不影响；y {st["anchor"][0]:.0f}、z {st["anchor"][1]:.0f}）；插扣在下巴底下（y {st["chin"][0]:.0f}，下颌底 y {jaw:.0f}，'
    f'带子垫在下颌下面 {jaw - B[1]:.0f} mm）；挂点比插扣高 {drop:.0f} mm')
say(f'  带子离脖子 / 喉咙最近 {dt.min():.0f} mm；从挂环出来先在护板里面走：{"是" if all(inside) else "否"}')
gate('下巴带：兜在下颌底下、往下拽头盔、不勒脖子',
     f'挂点高 {drop:.0f} mm、离脖子 {dt.min():.0f} mm',
     drop >= 20 and dt.min() >= 10 and all(inside) and 2 <= jaw - B[1] <= 8,
     '挂点比插扣高 ≥ 20 mm、带子离脖子 ≥ 10 mm、插扣在下颌底下 2–8 mm、出挂环先在护板里面')
say('  强度见 build/reports/fe_chin.txt（下巴带每侧 150 / 300 N）')
if hasattr(H, 'STRAP_FRONT'):                                     # Y 形下巴带的前带：耳前角撑里的螺丝 → 耳垂下前方的分带扣
    Fq, Fn = H.strap_front_point(P, 1)
    Fq = Fq - Fn * 1.0                                            # 带头压在壳内表面上（带厚约 1.5）
    jy, jz = H.STRAP_FRONT['junction']
    Jq, _ = HF.surf_point([1, 0, 0], 3.0, origin=(0, jy, jz), field='D')
    seg = np.array([Fq + (Jq - Fq) * t for t in np.linspace(0, 1, 60)])
    sd_head = trimesh.proximity.signed_distance(hm, seg)          # 正 = 在头里面
    hard = [load(n) for n in ('shell', 'chin_bar')]
    sd_hard = max(float(trimesh.proximity.signed_distance(m_, seg[3:]).max()) for m_ in hard)
    L_f = float(np.linalg.norm(Jq - Fq))
    say(f'  Y 形前带：从耳前挂点（{Fq.round(0).tolist()}）到分带扣（{Jq.round(0).tolist()}）{L_f:.0f} mm；压进头最深 {max(sd_head.max(), 0):.1f} mm、'
        f'穿进主壳 / 护杠最深 {max(sd_hard, 0):.1f} mm')
    gate('Y 形前带走得通：不穿过头和硬壳', f'头 {max(sd_head.max(), 0):.1f} mm、硬壳 {max(sd_hard, 0):.1f} mm', sd_head.max() <= 1.5 and sd_hard <= 0.0,
         '贴着脸颊（压进 ≤ 1.5 mm）、不穿过主壳和护杠')

# ------------------------------------------------------------------ 6 电池晒太阳
say('## 6 电池在太阳下的温度')
for (amb, sun, wind, alpha_, lab) in ((30, 900, 1.5, 0.92, '夏天正午、走路、碳黑外罩'), (30, 900, 1.5, 0.35, '同上、外罩喷浅色（钛银 / 浅灰）'),
                                      (30, 0, 1.5, 0.92, '同温度、阴天或室内'), (55, 0, 0.0, 0.92, '扔在车里（车内 55 °C）')):
    h_out = (4 + 4 * math.sqrt(max(wind, 0.1))) + 6.0
    R_in = 0.0125 + 0.0085 + 0.15 + 0.01 + 0.45                             # 外罩、隔板、主板腔空气、舱底、内衬 + 头发
    T_head = 35.0 if amb < 50 else amb
    q = alpha_ * sun * 0.6                                                  # 后脑外罩偏竖直，平均入射按 0.6
    Tr = (q + h_out * amb + T_head / R_in) / (h_out + 1 / R_in)
    Tc = Tr - (Tr - T_head) / R_in * 0.0125
    say(f'  {lab}：外罩 {Tr:.0f} °C，电芯约 {Tc:.0f} °C')
    if lab.startswith('同上'):
        light = Tc
    if lab.startswith('夏天'):
        dark = Tc
say('  锂电 0–45 °C 才能充，放电上限 60 °C：晒太阳时不充电；电池 NTC 由固件管（≥ 45 °C 停充，≥ 55 °C 降亮度和舵机，≥ 60 °C 关机）')
gate('夏天正午走路，电芯温度（按设计的外罩表面）', f'{light if P["pod_alpha"] < 0.5 else dark:.0f} °C（α {P["pod_alpha"]}）',
     (light if P['pod_alpha'] < 0.5 else dark) <= 55, '≤ 55 °C（离放电上限 60 °C 留 5 °C；碳黑外罩会到 60 °C，不通过）')

# ------------------------------------------------------------------ 7 呼吸
if P.get('mecha', {}).get('flush'):
    say('## 7 呼吸：护杠正面不开孔，呼出的气往下从护杠下沿和下巴之间出去')
    from shapely.geometry import Polygon, MultiPolygon
    from shapely.ops import unary_union
    def _sec(tm, y):
        s_ = tm.section(plane_origin=[0, y, 0], plane_normal=[0, 1, 0])
        if s_ is None:
            return None
        pl = [Polygon(e[:, [0, 2]]).buffer(0) for e in s_.discrete if len(e) > 3]
        return unary_union([q for q in pl if q.area > 1])
    bar = load('chin_bar')
    y_out = P['chin_y2'][0] + 4.0
    wall = _sec(bar, y_out)
    headc = _sec(hm, y_out)
    front = Polygon([(-300, 25), (300, 25), (300, 300), (-300, 300)])
    hull = wall.convex_hull.intersection(front)
    gap = hull.difference(wall.buffer(0.01)).difference(headc if headc is not None else Polygon())
    a_mouth = gap.area
    v_out = 0.5e-3 / (a_mouth * 1e-6)
    say(f'  护杠下沿往上 4 mm（y {y_out:.0f}）那一圈，护杠里面、下巴前面的出口 {a_mouth / 100:.1f} cm²；静息呼气峰值约 0.5 L/s 时出口风速 {v_out:.2f} m/s')
    say('  文献（整盔、静止）：面罩关着吸入 CO2 约 1.1–1.3%，开着约 0.8%；走路风速太低。面罩全闭合只作短时用（固件 10 分钟提醒上翻），M5 阶段在嘴前放 SCD41 实测，目标 < 0.5%')
    if hasattr(H, 'CHIN_SLOTS'):
        cs_ = H.CHIN_SLOTS
        a_slot = 2 * cs_['r'] * abs(cs_['y'][0] - cs_['y'][1]) + math.pi * cs_['r'] ** 2
        say(f"  两颊斜进气槽 {2 * len(cs_['tops'])} 条，每条约 {a_slot:.0f} mm²，共 {2 * len(cs_['tops']) * a_slot / 100:.1f} cm²（嘴两侧，呼出的热气不用先碰到面罩片）")
        gate('两颊进气槽面积（防起雾）', f"{2 * len(cs_['tops']) * a_slot / 100:.1f} cm²", 2 * len(cs_['tops']) * a_slot >= 400, '≥ 4 cm²')
    gate('呼气出口面积（护杠下沿）', f'{a_mouth / 100:.1f} cm²', a_mouth >= 250, '≥ 2.5 cm²（呼气峰值出口风速 ≤ 2 m/s）')
else:
    say('## 7 呼吸：下颌护板格栅')
    holes = H.grille_holes(P)
    r_, _ = H.GRILLE_HOLE
    a1 = math.pi * r_ ** 2
    a_front = a1 * len(holes)
    mouth_y = -62.0
    a_mouth = a1 * sum(1 for qo, qi, u in holes if abs(qo[1] - mouth_y) <= 10)
    v_out = 0.5e-3 / (a_mouth * 1e-6)
    say(f'  正面格栅 {len(holes)} 个 Ø{2 * r_:.0f} 圆孔 {a_front / 100:.1f} cm²（嘴的高度 ±10 mm 内 {a_mouth / 100:.1f} cm²）')
    gate('呼气出口面积（嘴前）', f'{a_mouth / 100:.1f} cm²', a_mouth >= 250, '≥ 2.5 cm²（呼气峰值出口风速 ≤ 2 m/s）')

# ------------------------------------------------------------------ 7b 通风
say('## 7b 通风：主壳前额上方进风、后脑两侧出风（内衬留前后贯通的风道）')
def slot_area(th, ph):
    q1, _ = H.dome_point(P, math.radians(th - H.VENT_DTH), math.radians(ph))
    q2, _ = H.dome_point(P, math.radians(th + H.VENT_DTH), math.radians(ph))
    L = float(np.linalg.norm(q1 - q2))
    return 2 * H.VENT_R * L + math.pi * H.VENT_R ** 2
A_in = sum(slot_area(th, 90 + s_ * d) for th, d in H.VENTS for s_ in (-1, 1)) * 1e-6
A_out = sum(slot_area(th, -90 + s_ * d) for th, d in H.EXHAUSTS for s_ in (-1, 1)) * 1e-6
A_eff = 1 / math.sqrt(1 / A_in ** 2 + 1 / A_out ** 2)
rho, Cd, dT = 1.2, 0.6, 5.0
for v_, lab in ((1.4, '走路 5 km/h'), (4.0, '骑车 15 km/h')):
    dp = 0.56 * 0.5 * rho * v_ ** 2                      # 前额上方（离驻点 30–40°）Cp ≈ +0.26，后脑分离区 ≈ −0.3
    Q = Cd * A_eff * math.sqrt(2 * dp / rho)
    say(f'  {lab}：前后压差 {dp:.2f} Pa，穿壳风量 {Q * 1000:.2f} L/s，壳内比外面热 {dT:.0f} °C 时带走 {rho * 1005 * Q * dT:.1f} W')
dp_s = rho * 9.81 * 0.2 * dT / 300
Qs = Cd * (A_in + A_out) * math.sqrt(2 * dp_s / rho)
say(f'  不动（只有热压：热气从顶上的槽出、从下沿和脸那边进）：{Qs * 1000:.2f} L/s，带走 {rho * 1005 * Qs * dT:.1f} W')
say(f'  进风 {A_in * 1e4:.1f} cm²、出风 {A_out * 1e4:.1f} cm²。头皮散热主要还是靠下沿和面部开口；通风槽在走路时多带走 1–2 W、骑车 3–5 W')
gate('主壳有前后贯通的通风槽', f'进 {A_in * 1e4:.1f} / 出 {A_out * 1e4:.1f} cm²', A_in >= 3e-4 and A_out >= 3e-4, '进风、出风各 ≥ 3 cm²')

fail = [g for g in G if not g[2]]
say('## 8 关卡')
for (n_, v_, ok_, need_) in G:
    say(f'  {"通过" if ok_ else "不通过"}  {n_}：{v_}（要求 {need_}）')
say(f'  共 {len(G)} 项，不通过 {len(fail)} 项')
open(os.path.join(HERE, 'build/reports/check_physics.txt'), 'w', encoding='utf-8').write('\n'.join(res) + '\n')
sys.exit(1 if fail else 0)
