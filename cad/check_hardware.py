"""五金件和装配过程模拟：
1. 五金件放到装配位，和所有打印件做布尔求交（舵机机身、舵盘、柱塞）；
2. 运转间隙：舵盘离舵机舱壁、小齿轮离齿轮罩和主壳 ≥ 0.5 mm；
3. 装配路径：每个件沿它的装入方向一步步移动（每 0.5 mm），扫过的体积和已经装好的件、主壳不许重叠：
   舵机（从壳里面沿 +x 推进耳后舵机舱）→ 舵盘（从外面穿过端面的孔套上）→ 盖板 → 小齿轮（从外面拧在舵盘上）→ 齿轮罩。
4. 可拆护杠。舵机按 STS3032-C001 机身 23.2 × 12.1 × 28.5（无安装耳）。
5. 炮塔供电：头顶弹簧针窗里的触点座（3 针，接炮塔底座的弹簧针）、它后面的焊脚和往后出的线，再沿壳里面走到电子舱舱底走线孔。

    PYTHONPATH=. python3 check_hardware.py      # → build/reports/check_hardware.txt（不通过返回非 0）
"""
import headform as HF
import os, sys, math, numpy as np, trimesh
from manifold3d import Manifold, Mesh, OpType
import helmet as H

P = H.P
HERE = os.path.dirname(os.path.abspath(__file__))
res, G = [], []


def say(s):
    print(s, flush=True); res.append(s)


def gate(name, value, ok, need):
    G.append((name, value, ok, need))


def load(n):
    t = trimesh.load(os.path.join(HERE, 'parts', n + '.stl'))
    return Manifold(Mesh(vert_properties=np.asarray(t.vertices, np.float32), tri_verts=np.asarray(t.faces, np.uint32)))


f = H.ear_drive_frame(P)
py, pz = f['py'], f['pz']
x0b, x1b, y0b, y1b, z0b, z1b = f['body']
horn_r, horn_t = P['horn']
Y0, Z0 = P['pivot']

# ------------------------------------------------------------------ 五金件（右侧，装配位）
servo = H.box(x0b, x1b, y0b, y1b, z0b, z1b)
horn = H.x_cyl(horn_r, horn_t, x1b + horn_t / 2, py, pz, 64)
plunger, ball = H.plunger_parts(P, 1)
servo_set = servo + horn
HW = {'舵机机身': servo, '舵盘': horn, '弹簧柱塞': plunger}

names = ['shell', 'servo_door_r', 'visor_gear_r', 'gear_cover_r', 'servo_hub_r', 'visor', 'visor_shield', 'pod_cover', 'bezel_r', 'chin_bar']
PR = {n: load(n) for n in names}
right = H.box(0, 300, -300, 300, -300, 300)

say('## 1 五金件放在装配位，和打印件的重叠（> 0.5 mm³ 算干涉；柱塞拧在螺母里、小齿轮拧在舵盘上不算）')
bad = []
allowed = {('弹簧柱塞', 'shell')}
for hn, hm in HW.items():
    for pn, pm in PR.items():
        if (hn, pn) in allowed:
            continue
        v = (hm ^ (pm ^ right)).volume()
        if v > 0.5:
            bad.append((hn, pn, round(v, 1)))
say(f'  干涉：{bad if bad else "无"}')
gate('五金件和打印件不干涉', f'{len(bad)} 处', not bad, '0')


def gap(a, b):
    return a.min_gap(b, 5.0)     # manifold3d 自带最小距离（重叠时为 0）


say('## 2 运转间隙：舵盘离舵机舱壁；小齿轮离齿轮罩、主壳、面罩')
shell_r = PR['shell'] ^ right
g_h = gap(horn, shell_r)
g_p = min(gap(PR['visor_gear_r'], PR['gear_cover_r']), gap(PR['visor_gear_r'], shell_r), gap(PR['visor_gear_r'], PR['visor'] + PR['visor_shield']))
g_m = gap(PR['visor_gear_r'], PR['servo_hub_r'])
say(f'  舵盘 {g_h:.2f} mm；小齿轮（节圆往里 0.4）离罩 / 壳 / 面罩 {g_p:.2f} mm；离转环齿（啮合处，节圆各让 0.4）{g_m:.2f} mm')
gate('舵盘、小齿轮转起来不刮', f'{min(g_h, g_p):.2f} mm', min(g_h, g_p) >= 0.5, '≥ 0.5 mm')
gate('小齿轮和转环齿啮合（不重叠、齿隙 ≤ 1 mm）', f'{g_m:.2f} mm', 0.3 <= g_m <= 1.0, '0.3–1.0 mm')
# 齿顶包络（模数 1.0：小齿轮齿顶 r 10、转环齿顶 r 54）离罩、壳、舵机舱 ≥ 0.5
gx0, gx1 = f['gx']
tip_p = H.x_cyl(f['rp'] + 1.0, gx1 - gx0, (gx0 + gx1) / 2, py, pz, 96)
tip_r = H.x_cyl(54.0, gx1 - gx0, (gx0 + gx1) / 2, Y0, Z0, 256) - H.x_cyl(51.0, gx1 - gx0 + 2, (gx0 + gx1) / 2, Y0, Z0, 256)
obst = PR['gear_cover_r'] + shell_r + PR['servo_door_r']
g_tp, g_tr = gap(tip_p, obst), gap(tip_r, obst + (PR['visor'] ^ right) + (PR['visor_shield'] ^ right))
say(f'  齿顶包络：小齿轮 {g_tp:.2f} mm；转环齿 {g_tr:.2f} mm（离罩 / 壳 / 面罩）')
gate('齿顶转起来不刮（模数 1.0）', f'{min(g_tp, g_tr):.2f} mm', min(g_tp, g_tr) >= 0.5, '≥ 0.5 mm')


def sweep(m, d, dist, step=0.5):
    d = np.asarray(d, float); d /= np.linalg.norm(d)
    return Manifold.batch_boolean([m.translate(list(d * s)) for s in np.arange(0, dist + 1e-6, step)], OpType.Add)


def path_hit(moving_final, path, obstacles, label, tol=0.5):
    """path：[(方向, 距离), ...]，从装配位倒着往回走（装入的反过程）。返回扫过体积和障碍物的重叠。"""
    cur = moving_final
    sw = moving_final
    for d, dist in path:
        s = sweep(cur, d, dist)
        sw = sw + s
        cur = cur.translate(list(np.asarray(d, float) / np.linalg.norm(d) * dist))
    v = (sw ^ obstacles).volume() - (moving_final ^ obstacles).volume()   # 装配位本身的接触不算
    say(f'  {label}：扫过的体积和障碍物重叠 {v:.1f} mm³')
    return v


say('## 3 装配路径（倒着模拟：从装配位沿装入方向的反方向退出来，扫过的地方不能碰已经装好的东西）')
shell_only = PR['shell'] ^ right
v_a = path_hit(servo, [((-1, 0, 0), 35)], shell_only, '舵机（从壳里面沿 +x 推进舵机舱）')
v_a2 = path_hit(horn, [((1, 0, 0), 15)], shell_only + servo, '舵盘（从外面穿过舱外端面的孔套上花键）')
v_b = path_hit(PR['servo_door_r'], [((-1, 0, 0), 15)], shell_only + servo_set, '舵机舱盖板')
v_c = path_hit(PR['visor_gear_r'], [((1, 0, 0), 15)], shell_only + PR['servo_hub_r'] + (PR['visor'] ^ right), '小齿轮（从外面沿 −x 套到舵盘上，转环已装）')
v_d = path_hit(PR['gear_cover_r'], [((1, 0, 0), 15)], shell_only + PR['servo_hub_r'] + PR['visor_gear_r'] + (PR['visor'] ^ right), '齿轮罩')
gate('装配路径都走得通', f'{max(v_a, v_a2, v_b, v_c, v_d):.1f} mm³', max(v_a, v_a2, v_b, v_c, v_d) <= 2.0, '每一步扫过的体积和已装件重叠 ≤ 2 mm³')

# ------------------------------------------------------------------ 5 可拆护杠
if 'chin_bar' in PR:
    say('## 4 可拆护杠：先戴半盔，护杠从前往后插进两侧插座（反过来：从装好位置沿 +z 往前退 80 mm）')
    cb = PR['chin_bar']
    head_e = HF.head_solid(ears=True)
    fixed5 = Manifold.batch_boolean([PR[n] for n in ('shell', 'bezel_r', 'pod_cover')], OpType.Add)
    vis_o = H.rot_x_about(PR['visor'] + PR['visor_shield'], -P['open_deg'], Y0, Z0)
    vis_c = PR['visor'] + PR['visor_shield']
    zone = H.box(-120, 120, -110, -30, 0, 240)                       # 护杠扫过的范围（只在这里求交，快）
    fz, voz, vcz = fixed5 ^ zone, vis_o ^ zone, vis_c ^ zone
    cbp, _ = trimesh.sample.sample_surface_even(H.to_trimesh(cb), 20000)
    worst, gmin_h, worst_c = 0.0, 1e9, 0.0
    for s_ in np.arange(0.5, 80.1, 1.0):
        m_ = cb.translate([0, 0, float(s_)])
        worst = max(worst, (m_ ^ (fz + voz)).volume())
        worst_c = max(worst_c, (m_ ^ vcz).volume())
        gmin_h = min(gmin_h, float(HF.dist(cbp + np.array([0, 0, s_]), field='D').min()))
    g_fit = cb.min_gap(fixed5, 3)
    say(f'  面罩打开时一路上和头盔重叠最大 {worst:.2f} mm³，离头（含耳朵）最近 {gmin_h:.1f} mm；装好后导轨 / 护杠离插座 {g_fit:.2f} mm')
    say(f'  面罩合着插：和面罩 / 面罩片重叠最大 {worst_c:.1f} mm³（{"也能插" if worst_c <= 0.5 else "要先打开面罩"}）')
    gate('护杠从前面插得进去（面罩打开）', f'重叠 {worst:.2f} mm³、离头 {gmin_h:.1f} mm', worst <= 0.5 and gmin_h >= 8.0, '不碰头盔、离头 ≥ 8')
    d_ = H.DOCK
    sy_, sz_ = d_['screw']
    ts = H.x_cyl(1.5, 20.0, d_['xo'] - 10.0, sy_, sz_, 24) + H.x_cyl(6.0, 2.5, d_['xo'] + 1.25 + 0.05, sy_, sz_, 48)   # M3 × 20 滚花手拧螺丝（DIN 653，头 Ø12 × 2.5）
    ins = H.x_cyl(2.3, 5.7, d_['rail_x1'] - 2.85, sy_, sz_, 24)                                             # M3 热熔螺母 Ø4.6 × 5.7
    tip = d_['xo'] - 20.0
    eng = (d_['rail_x1'] - tip) if tip < d_['rail_x1'] else 0.0
    ov_ts = (ts ^ (fixed5 + cb)).volume()
    ins_left = 1.0 - (ins - (cb + H.x_cyl(H.M3_INSERT, 13.0, d_['rail_x1'], sy_, sz_, 24))).volume() / ins.volume()   # 螺母外径（Ø4.6 滚花）有多少落在导轨料里或底孔里
    g_tip = ts.min_gap(head_e, 40)
    inner_skin = float(tip - (cb ^ H.box(60, tip, sy_ - 1, sy_ + 1, sz_ - 1, sz_ + 1)).bounding_box()[0]) if not (cb ^ H.box(60, tip, sy_ - 1, sy_ + 1, sz_ - 1, sz_ + 1)).is_empty() else 0.0
    say(f'  手拧螺丝 M3 × 20：螺纹进热熔螺母 {min(eng, 5.7):.1f} mm，螺丝尖离护杠内表面还有 {inner_skin:.1f} mm 料、离脸 {g_tip:.0f} mm；螺丝杆和孔重叠 {ov_ts:.2f} mm³；'
          f'热熔螺母埋在导轨里的比例 {100 * ins_left:.0f}%')
    gate('手拧螺丝拧得上、不顶脸', f'进螺母 {min(eng, 5.7):.1f} mm、尖后面 {inner_skin:.1f} mm', eng >= 4.0 and inner_skin >= 1.0 and ov_ts <= 0.5 and ins_left >= 0.97,
         '进螺母 ≥ 4、螺丝尖后面 ≥ 1 mm 料、杆不碰孔、螺母整个埋在导轨里')

# ------------------------------------------------------------------ 炮塔供电：触点座和线
say('## 炮塔供电：触点座和壳里的线')
_pg = os.path.join(HERE, 'parts/turret/pogo.npy')
if not os.path.exists(_pg):
    gate('炮塔供电线', '没有 parts/turret/pogo.npy', False, '先跑 turret.py')
else:
    pc, pn, pdv, pac = np.load(_pg)                       # 窗中心（炮塔座面上）、炮塔座法向、沿舵机长边（+ 朝后）、横向
    shell_m = load('shell')
    shell_t = trimesh.load(os.path.join(HERE, 'parts', 'shell.stl'))

    def pblk(a0, a1, b0, b1, z0, z1):                     # 窗坐标里的长方体：沿 pdv、pac、pn
        cc = pc + pdv * (a0 + a1) / 2 + pac * (b0 + b1) / 2 + pn * (z0 + z1) / 2
        return Manifold.cube([a1 - a0, b1 - b0, z1 - z0], True).transform(np.hstack([np.column_stack([pdv, pac, pn]), cc.reshape(3, 1)]))

    def hmin(m):
        return float(HF.dist(np.asarray(m.to_mesh().vert_properties)[:, :3]).min())

    o_ = pc + pn * 20
    hits = sorted(float(np.dot(o_ - l_, pn)) - 20 for l_ in shell_t.ray.intersects_location([o_ + pdv * 6], [-pn])[0])
    depth = hits[-1] - hits[0] if hits else 0.0             # 窗边上的料：座面到壳里面
    body = pblk(-4.4, 4.4, -2.15, 2.15, -depth, 0.3)        # 触点座本体（8.8 × 4.3，和窗一样深）
    tails = pblk(-4.4, 4.4, -2.15, 2.15, -depth - 3.4, -depth - 0.05)   # 焊脚 + 热缩管
    lead = pblk(4.4, 14.0, -2.15, 2.15, -depth - 3.0, -depth - 0.4)     # 线从焊脚往后（朝电子舱）弯出去
    ov = [(m_ ^ shell_m).volume() for m_ in (body, tails, lead)]
    hd = min(hmin(tails), hmin(lead))
    say(f'  窗 8.8 × 4.3 穿透，窗边料深 {depth:.1f} mm（触点座胶在里面）；座身 / 焊脚 / 往后出线和壳重叠 {ov[0]:.2f} / {ov[1]:.2f} / {ov[2]:.2f} mm³，离头最近 {hd:.1f} mm')
    gate('炮塔触点座装得进弹簧针窗', f'窗边料深 {depth:.1f} mm、重叠 {max(ov):.2f} mm³、离头 {hd:.1f} mm',
         depth >= 3.0 and max(ov) <= 0.5 and hd >= 10.0, '窗边料 ≥ 3 mm 可以胶，焊脚和出线不碰壳、不进贴头的 10 mm 内衬')
    # 线：从窗后面沿壳里面（窗外侧 x，让开凹坑）往后到电子舱舱底的走线孔
    hole = H.pod_pt(P, 0, 4.5, H.POD_BOARD[3] - P['wall'])
    X_ = float(pc[0] - 4.0)
    c0 = np.array([X_, 60.0, 0.0])
    a0_ = math.atan2(pc[2] - c0[2], pc[1] - c0[1])
    a1_ = math.atan2(hole[2] - c0[2], hole[1] - c0[1])
    route = []
    for a_ in np.linspace(a0_, a1_, 120):
        d_ = np.array([0.0, math.cos(a_), math.sin(a_)])
        l_ = shell_t.ray.intersects_location([c0], [d_])[0]
        if len(l_):
            route.append(l_[np.argmin(np.linalg.norm(l_ - c0, axis=1))])
    route = np.array(route + [hole])
    L_ = float(np.linalg.norm(np.diff(route, axis=0), axis=1).sum() + np.linalg.norm(route[0] - pc))
    rh = float(HF.dist(route[:-1]).min())
    say(f'  线沿壳里面（x {X_:.0f}，让开凹坑）走到电子舱舱底走线孔：{L_:.0f} mm，离头最近 {rh:.1f} mm（线贴壳，在内衬外面）；下料按 {10 * math.ceil((L_ + 60) / 10):.0f} mm')
    gate('炮塔供电线走得到电子舱', f'{L_:.0f} mm、离头 {rh:.1f} mm', rh >= 11.5 and L_ < 300, '贴壳走、离头 ≥ 11.5（内衬 10 + 线 1.5）')

fail = [g for g in G if not g[2]]
say('## 关卡')
for (n_, v_, ok_, need_) in G:
    say(f'  {"通过" if ok_ else "不通过"}  {n_}：{v_}（要求 {need_}）')
say(f'  共 {len(G)} 项，不通过 {len(fail)} 项')
open(os.path.join(HERE, 'build/reports/check_hardware.txt'), 'w', encoding='utf-8').write('\n'.join(res) + '\n')
sys.exit(1 if fail else 0)
