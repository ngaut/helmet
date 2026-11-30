"""智能头盔参数化模型（第一步）：主壳、耳部模块、可拆下颌护杠、后脑电子舱外罩、徽章面圈、舵机仓、扩展位盖。
主壳、内衬间隙、护杠都从 headform.py 的“头外 d 毫米”等距面生成（开源头模，主壳外表面离头 18 mm）。
面罩、主壳额头 / 头顶前半、护杠上沿和面罩驱动在第二步 build.py 里做；头顶炮塔在 turret.py。

坐标（毫米）：x 向右，y 向上，z 向前（面朝 +z）；原点在两侧耳孔连线中点。
所有尺寸在 P 里；标“推测”的要在实测后替换。

依赖：pip install manifold3d trimesh numpy scipy
"""
import itertools, math
import os
import sys

import numpy as np
import trimesh
from manifold3d import Manifold, CrossSection, JoinType, FillRule, OpType

import headform as HF
HF.use_field('Dc')     # 主壳：闭运算后的头型（凹处填平，表面顺滑）
FACE = 'Dh'            # 面罩眉框、透明面罩片、下颌护板：头的凸包（前脸一整块凸面，鼻子不鼓包）
CENTERS = [(30, 0), (46, 180), (97, 180), (58, 72), (41, 123), (99, 95), (84, 143), (122, 132), (78, 0), (92, 37), (9, 159), (131, 162), (56, 21), (32, 61), (67, 114), (88, 64), (129, 67)]
MECHA = dict(                # 机甲风：整面黑脸（护杠外表面和面罩片平齐、正面不开孔）+ 头顶中脊凹板
    flush=(36.0, 48.0),      # 护杠往外挪到和面罩片外表面平齐：z 36 以后开始挪、z 48 挪满（两侧耳部模块那段不动）
    grooves=dict(inset=7.0, w=1.2, d=0.6, min_w=38.0),   # 装甲板分缝线：离板边、槽宽、槽深、内缩后短边至少多宽才刻
    spine=None,              # 头顶中脊凹板：半宽、凹深（45° 倒角边）；从额头一直到后徽章座上沿
    facets=dict(step=22.0, rows=(14, 34, 54, 74, 94, 114, 134), exc=2.5, exc_sweep=1.0, dmax=2.5,
        # 少数几块大平面（每块贴着光滑壳面的一个切点，只往外长、不往里收）。(从头顶量的角度°, 离正前方的方位角°)，方位角 ≠ 0/180 的左右各一块。
        # 切点放在要紧的地方：转轴座、耳座、扩展位、后徽章座、电子舱、耳后穿带座——这些地方折面和光滑壳面几乎重合
        centers=CENTERS),   # 整壳折面：每排一圈平面板（中线两侧各一块 → 头顶一条脊），
                             # 每块板是它那一片壳面的最佳平面，往里收到“板边离光滑壳面外表面最多凸出 exc”；面罩扫不到的后面、下面的板最深 dmax
)

P = dict(
    # ---------- 人（推测，待实测） ----------
    # ---------- 主壳 ----------
    wall=2.0,                 # 外壳、面罩、下颌等的壁厚。1 mm 体素的有限元分不出 1.8 和 2.0：改薄要靠局部加强，不能靠修正系数；收敛的有限元在 2.0 时护杠插座、耳座接缝刚好过
    shell_out=18.0,           # 主壳外表面离头 18 mm（壳内 16 mm 放 8–15 mm 内衬）；头型见 headform.py（开源头模，头宽 155、头长 185）
    visor_in=20.0,            # 面罩 / 下颌护板内表面离头 20 mm（鼻尖到面罩 20 mm）
    rim_back_y=-40.0,         # 后沿高度：仰头 50° 离脖子 ≥ 10 mm
    rim_side_y2=-50.0,        # 两侧下沿（托住耳侧徽章座，座子下沿 y -46）
    rim_blend2=(115.0, 150.0),   # 两侧 → 后沿过渡的方位角（从正前方量，度）
    fov=(105.0, 7.0, 45.0),   # 视野：水平每边 105°、往上 7°、往下 45°（摩托车头盔标准的量法，从双眼量）
    face_open=(52.0, 8.0),    # 面部开口：眼睛以下（y < 8）、z > 52 的部分全敞开（面罩 + 下颌护板盖住）
    glasses_box=(34.0, 85.0, 66.0),   # 戴眼镜：眼睛前面 y < 34、z > 85、|x| < 66 也敞开
    shield_t=(0.7, 2.0),      # 透明面罩片离眉框外表面的间隙、厚度（2 mm 烟色 PETG 热压）
    chin_y2=(-92.0, -51.6),   # 上沿 -51.6（面罩片下沿落在护杠上沿，两者外表面平齐）。下颌护板 y 范围：只到下颌线（低头 35° 不顶胸口）；上沿比面罩下沿低 1 mm
    horn=(10.0, 3.0),         # 金属圆舵盘：半径、厚（小齿轮用 2 颗 M2 固定在舵盘外面）
    pillar=(0.0, 30.0, 52.0, 0.8),   # 耳前侧柱往里加厚、z 范围、耳座一圈加强环往里加厚。FFF PAHT-CF（关卡 15.7）：顶 / 托护杠时耳座前上沿和壳的接缝 17–18 MPa，加强环 0.8 mm
    rim_band=(4.0, 9.0, -70.0, 16.0),   # 耳座下面壳外的下沿加强带：凸出、高度、z 范围（从耳后穿带座到耳部模块）  # 耳前侧柱：内表面往里加厚多少、z 范围（面部开口后沿到耳座前沿）；耳座加强环加厚
    chin_tabs=False,          # 不要耳座下面的连接耳
    mecha=MECHA,
    visor_gap=3.2,
    chin_detach=True,         # 下颌是可拆护杠（单独一件）：先戴半盔，护杠从前往后插进两侧耳部模块下面的插座，各拧 1 颗手拧螺丝。
                              # 一体下颌戴不上（佩戴模拟：头最深要压进硬壳 7.5–9.7 mm；去掉下颌 0 mm）
    detent_closed=True,       # 卡点在闭合位也有座孔：断电时低头 90° 面罩也不会被重力掀开
    pod_alpha=0.35,           # 电子舱外罩表面太阳吸收率：默认喷钛银 / 浅灰（0.35）；碳黑 0.92 夏天正午电芯会到 60 °C
    chin_in=1.4,              # 下颌护板往里加厚 1.4 mm（壁厚 3.4；3.1 时护杠两侧导轨前面手拽 60 N 有 16.6 MPa，超 PAHT-CF 关卡 15.7）：有限元下巴带 / 手抓工况 2 mm 不够（护杠本身的应力不高；顶 / 托护杠时最大应力在耳座和壳的接缝，靠 pillar[3] 的加强环）
    chin_back_z=14.0,         # 下颌护板两侧往后伸到这里（接徽章座下面的连接耳）
    rear_badge_th=0.80,       # 后徽章（原额头徽章）在后中线上的位置：从头顶量的角度（弧度）
    dome_r=(96, 118, 120),
    dome_c=(0, 34, -4),
    slot_z=2,                 # 两侧徽章座的轴线高度（z）
    ring_x=98.5, ring_out_r=46, ring_len=19,   # 徽章座：轴线 x 中点、外半径、长度
    badge=(60.0, 15.0),       # 徽章外径、厚度（按 1.85 寸圆屏成品徽章假设，到货核对后改这里）
    badge_floor_x=98.0,       # 徽章座里放徽章的凹坑底面（徽章背面贴在这里，靠 3 颗磁铁吸住）
    badge_lip=1.4,            # 旋扣面圈压住徽章外沿的宽度（屏幕 Ø55 外留 1 mm）
    # 徽章的两个扩展口都是 pin 针（弹针，位置和针数未定）。座子上做两块“接触板”的安装位：板子表面和坑面齐平，
    # 徽章装进去时针压在板上的焊盘上（背面靠磁铁吸紧，侧面靠坑壁顶着），板子背后的线进壳内。
    badge_port=dict(angles=(90.0, 270.0), w=12.0, h=7.0, axial=6.5, t=0.8),   # 边上的 pin 接口：正上、正下各一块接触板（90 = 正上、270 = 正下；0 = 正前方）、宽、高（沿徽章厚度）、中心离徽章背面、板厚（0.8 mm PCB，板后坑壁还剩 1.2 mm）
    badge_back_port=dict(d=10.0, t=1.0, hole=6.0, r=13.0, angles=(90.0, 270.0)),   # 背面 pin 接口上下各一个：Ø10 × 1.0 圆接触板（按 M5 那么大的 4 针座算：针在 Ø5 以内，每针 1–2 A），中心离轴 13 mm，沉在坑底、表面齐平，板后 Ø6 走线孔；徽章背面贴钢圈（外径 52、内径 38）
    # ---------- 面罩 ----------
    face_r=(104, 154, 128),   # 竖向半轴取大，面罩眉部始终在主壳外面
    face_c=(0, 24, -2),
    visor_y=(-45.0, 96),      # 下沿离下颌 1 mm
    front_badge=(89.0, -12.0, 15.0),            # 额头徽章（装在面罩眉部，跟面罩一起翻）：中心所在面罩高度 y、在面罩法向基础上再往下低头的角度、座子外端面离面罩外表面的高度
    pivot=(0, 2),             # 面罩转轴 = 耳环中心 (y, z)，沿 x（同心翻盖：面罩和额头 / 头顶前半都是绕这根轴的回转面）
    visor_ratio=53.0 / 9.0,   # 舵机小齿轮 r 9 直接带转环外圈齿 r 53：减速 5.89（面罩开 46° = 舵机转 271°）
    open_deg=46,              # 面罩打开 46°（贴着额头滑上去；下沿比视野最高处高 8.5°，嘴前全敞开）
    # 面罩驱动：每侧一个舵机在耳环后下方的舵机舱里，输出轴沿 x（和面罩转轴平行），轴上小齿轮直接啮合转环外圈齿——一级齿轮，没有伞齿轮、惰轮
    ear_drive=dict(phi=232.0, R=53.0, rp=9.0, top=100.5, gx=(104.5, 109.5), wall=2.2, end=(8.2, 5.2)),
                              # 小齿轮中心在转轴的 phi 方向（0 = 正前、90 = 正上）、离轴 R + rp；舵机顶面 x；齿轮 x 范围（齿宽 5）；舱壁厚；舱两端壁厚（后、前，装螺丝）
    # ---------- 摄像头舱（右侧徽章座正前方，固定不动） ----------
    cam_board=(18.2, 21.4, 15.5),  # XIAO ESP32S3 Sense 带摄像头扩展板 17.8 × 21 × 15 mm（加余量）：x 向 17.8，y 向 21（USB-C 朝下），z 向 15（镜头朝前）
    cam_x0=76.0,                   # 侧舱挪到下颌护板两侧（耳前眼睛高度那里挡 100° 以外的余光）：舱体内侧
    cam_y=-66.0,                   # 舱体中心高度（嘴角高度，低于视野下沿）
    cam_z0=40.0,                   # 舱体后壁
    plugin=dict(pattern=(14.0, 16.0), boss=(6.4, 4.0), insert=(3.2, 4.2), cable=(13.0, 5.5), envelope=(0.0, 28.0, 20.0, 50.0)),
                                              # 左舱通用插件接口：插件底板正面 4 颗 M2 热熔螺母的孔距 x × y；凸台直径、高；螺母孔径、深（M2 × 3 × 3.2 螺母）；
                                              # 底板中间过线口（JST-GH 8P 插头能穿过去）；插件能用的空间：从舱内侧 x0 往外 0 → 28 mm、上下 ±20、从底板正面往前 50 mm
    # ---------- 面罩卡点 ----------
    detent=(49.5, 254.0),          # 卡点：M4 尼龙珠弹簧柱塞装在舵机舱前端的凸台里，珠子压在转环内端面上；离面罩转轴半径、所在角度
    plunger=dict(ball=2.5, reach=0.8, f0=4.0, f1=10.0, body=4.0, gap=0.4),   # M4 弹簧柱塞（标准负载）：珠径、珠伸出量、初始/压到底的力 N、螺纹外径；柱塞体端面到被压面的间隙 gap（装配时拧到轻碰再退半圈）
    detent_seat=(1.6, 2.0),        # 卡点座孔：打印直径、装配时钻到的直径（珠子伸进去 0.4 mm、座孔口托住珠子）
    # ---------- 舵机：Feetech STS3032（23.2 × 12.1 × 28.5 mm，额定 1.5 kg·cm、堵转 4.5，25T 花键，单出轴版 ST-3032-C001）----------
    servo_body=(12.1, 23.2, 28.5),   # 宽(y) × 长(z) × 高(x，输出轴朝外)
    servo_shaft_from_end=6.0,        # 输出轴离机身一端的距离（推测，到货核对）
    # ---------- 下颌 ----------
    strap=dict(anchor=(-26.0, -56.0), chin=(-99.0, 62.0), width=20.0, gap=2.5, on='shell'),   # 下巴带：挂带环在主壳耳后下沿内表面（耳垂下前方，高度 y、前后 z），带子斜着往前下走到下巴底下 chin(y, z) 的插扣；带宽、带子从环下穿过的缝高
    # ---------- 电子舱 ----------
    pod_th=1.53,                   # 后脑电子舱中心（从头顶量起的角度）：在枕骨上，和面罩前后配平
    pod_base=(56.0, 16.0, -55.0, 9.0, 31.0, 5.0),   # 舱体在壳面上的底边（盾形）：下沿半宽、下角圆角、下沿 y、上端半宽、上端 y、上端圆角
                                   # （舱体局部坐标：x 横向，y 沿壳面向上，z 沿法线向外，原点在后中线壳外表面）
    pod_top=(36.5, -47.5, 12.0, 9.0),     # 顶面平台：半宽、下沿、上沿、圆角。平台上沿到底边上端是一条长斜坡，接后脊
    pod_h=17.0, pod_crown=300.0,   # 顶面中线离壳面的高度、横向弧面半径（顶面边缘再倒 2.5 mm 斜角）
    # ---------- 制造：自己的 FFF 打印机（2026-11-28 起；以前是嘉立创 MJF PA12）。每个零件的材料见 PART_MATERIAL ----------
    process='FFF（自己的打印机：加热机箱、硬化喷嘴、多材料）',
    density=1.06,                  # 默认材料 PAHT-CF 的密度 g/cm3；按零件取用 density_of(名字)
    bed=(350, 320, 325),           # 按 350 × 320 × 325 级的机器校验（用户：成型尺寸不是限制）
    fit_move=0.6,                  # 活动配合单边间隙（MJF 时按嘉立创 ≥ 0.6；FFF 留着不改，转环靠 PTFE 滑块定心）
    seg=180,
)

# ------------------------------------------------------------------ 材料（拓竹 TDS，打印试样；层间 = Z 方向）
# 有限元关卡按零件材料的层间（Z）抗拉强度取：反复受力 ≤ 1/3（≈ 疲劳），只要求不断 ≤ 2/3；
# 不管零件怎么摆都按最弱的层间方向算，偏保守。MJF PA12 各向基本一样（约 48 MPa），以前的 16 / 32 MPa 就是这么来的。
MATERIALS = {
    'PAHT-CF': dict(density=1.06, E_xy=3860.0, E_z=2180.0, ts_xy=88.0, ts_z=47.0, hdt=194,
                    note='PA12 + 碳纤维；只有黑色，浅灰 / 橙色件喷漆；80 °C 烘 12 h；硬化喷嘴；支撑接口用 PA/PET 专用支撑'),
    'ASA Aero': dict(density=0.78, E_xy=2010.0, E_z=1180.0, ts_xy=32.0, ts_z=21.0, hdt=85,
                     note='发泡 ASA，白色（240 °C 打约 0.78 g/cm3）；只给不受力的浅色件'),
    'ASA': dict(density=1.05, E_xy=2450.0, E_z=1965.0, ts_xy=37.0, ts_z=31.0, hdt=100, note='抗紫外线；工具件'),
    'PETG 片': dict(density=1.27, E_xy=2000.0, E_z=2000.0, ts_xy=50.0, ts_z=50.0, hdt=70, note='2 mm 烟色 PETG 片热压，不打印'),
    'MJF PA12': dict(density=1.01, E_xy=1800.0, E_z=1800.0, ts_xy=48.0, ts_z=48.0, hdt=95, note='以前的外包工艺，参考'),
}
PART_MATERIAL = dict(                      # 没写的零件都是 PAHT-CF
    pod_cover='ASA Aero',                  # 电子舱外罩要浅色（太阳吸收率 0.35）：白色发泡 ASA 不用喷漆，还隔热
    visor_shield='PETG 片',
    tool_shield_buck='ASA',
)
STRUCT = MATERIALS['PAHT-CF']               # 受力件（主壳、面罩、护杠、转环）的材料：有限元用它
PAINT = dict(t_um=40.0, density=1.3)        # 喷漆（主壳和炮塔浅灰、转环外圈信号橙）：干膜约 40 µm


def material_of(name):
    return PART_MATERIAL.get(name, 'PAHT-CF')


def density_of(name):
    return MATERIALS[material_of(name)]['density']


def fe_wall_factor(p=None):
    """体素 1 mm 分不出 1.8 和 2.0 mm 的壁（都是约 2 个体素）：壁比 2.0 mm 薄时，按薄壳弯曲把有限元的应力乘 (2/t)²、
    变形乘 (2/t)³（偏保守：护杠 3.1 mm、加强环处更厚，也一起乘）。返回 (应力系数, 变形系数)。"""
    t = (p or P)['wall']
    return max(1.0, (2.0 / t) ** 2), max(1.0, (2.0 / t) ** 3)


def fe_gates(mat=None):
    """(反复受力关卡, 只要求不断关卡) MPa：材料层间抗拉强度的 1/3、2/3。"""
    m = mat or STRUCT
    return m['ts_z'] / 3.0, m['ts_z'] * 2.0 / 3.0


# 五金孔径（按常见热熔铜螺母 / 螺丝）
M3_INSERT = 2.0   # 半径，对应 4.0 mm 孔
M3_CLEAR = 1.7
M2_SELF = 0.9     # M2 自攻底孔
M2_CLEAR = 1.2


# ------------------------------------------------------------------ 基础工具
def ell(r, c, seg):
    """椭球；中心是 P['dome_c']、半轴是 dome_r 统一加 k 时返回头型等距面（头外 shell_out + k）。"""
    if tuple(c) == tuple(P['dome_c']):
        k = [ri - di for ri, di in zip(r, P['dome_r'])]
        if max(k) - min(k) < 1e-6:
            return HF.offset_solid(P['shell_out'] + k[0])
    return Manifold.sphere(1.0, seg).scale(list(r)).translate(list(c))


def box(x0, x1, y0, y1, z0, z1):
    return Manifold.cube([x1 - x0, y1 - y0, z1 - z0]).translate([x0, y0, z0])


# ------------------------------------------------------------------ 圆边（防刮手、刮脸）


def bead(pts, r, seg=12):
    """沿一串点的圆棒（相邻两球取凸包再合并）：贴在薄壁切口上就是一道全圆边。"""
    pts = [np.asarray(q, float) for q in pts]
    pieces = []
    for a, b in zip(pts, pts[1:]):
        pieces.append(Manifold.batch_hull([Manifold.sphere(r, seg).translate(list(a)), Manifold.sphere(r, seg).translate(list(b))]))
    return Manifold.batch_boolean(pieces, OpType.Add)


def rz_rect(x0, x1, y0, y1, z0, z1, r, seg=24):
    """xy 四角倒圆 r、沿 z 拉伸的方块。"""
    return Manifold.batch_hull([Manifold.cylinder(z1 - z0, r, r, seg).translate([x, y, z0]) for x in (x0 + r, x1 - r) for y in (y0 + r, y1 - r)])


def rx_rect(x0, x1, y0, y1, z0, z1, r, seg=24):
    """yz 四角倒圆 r、沿 x 拉伸的方块。"""
    return Manifold.batch_hull([x_cyl(r, x1 - x0, (x0 + x1) / 2, y, z, seg) for y in (y0 + r, y1 - r) for z in (z0 + r, z1 - r)])


def round_box(x0, x1, y0, y1, z0, z1, r, seg=16):
    """各棱倒圆 r 的方块（8 个球的凸包）。"""
    return Manifold.batch_hull([Manifold.sphere(r, seg).translate([x, y, z]) for x in (x0 + r, x1 - r) for y in (y0 + r, y1 - r) for z in (z0 + r, z1 - r)])


def x_edge_round(R0, X, f, cy, cz, outward=True, top=True, seg=128):
    """绕 x 向轴（过 y=cy、z=cz）的圆柱棱倒圆刀：半径 R0、端面 x=X 的那圈棱倒成半径 f 的圆角。
    outward=True 倒外圆棱（r ≤ R0 的实体），False 倒内孔棱（r ≥ R0 的实体）；top=True 端面朝 +x。"""
    sx = 1 if top else -1
    if outward:
        sq = CrossSection.square([f + 2, f + 2]).translate([R0 - f, 0])
        cir = CrossSection.circle(f, 32).translate([R0 - f, 0])
    else:
        sq = CrossSection.square([f + 2, f + 2]).translate([R0 - 2, 0])
        cir = CrossSection.circle(f, 32).translate([R0 + f, 0])
    prof = (sq - cir)
    cut = Manifold.revolve(prof, seg)                        # 截面 x = 半径、y = 高度，转出来高度在 z
    cut = cut.translate([0, 0, -f]).rotate([0, 90, 0])       # 端面在高度 0；z → x
    if not top:
        cut = cut.mirror([1, 0, 0])
    return cut.translate([X, cy, cz])


def rot_to(d):
    """把 +z 转到方向 d 的 3x3 旋转矩阵。"""
    d = np.asarray(d, float)
    d = d / np.linalg.norm(d)
    z = np.array([0.0, 0.0, 1.0])
    v = np.cross(z, d)
    c = float(np.dot(z, d))
    if np.linalg.norm(v) < 1e-9:
        return np.eye(3) if c > 0 else np.diag([1.0, -1.0, -1.0])
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + vx + vx @ vx * (1 / (1 + c))


def place(m, center, d):
    R = rot_to(d)
    T = np.hstack([R, np.asarray(center, float).reshape(3, 1)])
    return m.transform(T)


def cyl_along(r, length, center, d, seg=40, r2=None):
    c = Manifold.cylinder(length, r, r if r2 is None else r2, seg).translate([0, 0, -length / 2])
    return place(c, center, d)


def x_cyl(r, length, cx, cy, cz, seg=96):
    return cyl_along(r, length, (cx, cy, cz), (1, 0, 0), seg)


def rot_x_about(m, deg, y0, z0):
    return m.translate([0, -y0, -z0]).rotate([deg, 0, 0]).translate([0, y0, z0])


def dome_point(p, th, ph, off=0.0):
    """主壳外表面（头外 shell_out）上的点与外法线；th 从头顶量起，ph=+90° 指向正前方（从 headform.CENTER 打射线）。"""
    u = np.array([-math.cos(ph) * math.sin(th), math.cos(th), math.sin(ph) * math.sin(th)])
    if faceted(p):
        q, n = facet_at(p, HF.CENTER + u)
    else:
        q, n = HF.surf_point(u, p['shell_out'])
    return q + n * off, n


def project_to_dome(p, pt, offset=0.0):
    """沿从 headform.CENTER 出发的射线把点投到主壳外表面上（再沿法线偏移）。"""
    if faceted(p):
        q, n = facet_at(p, pt)
    else:
        q, n = HF.project(pt, p['shell_out'])
    return q + n * offset, n


def dome_band(p, out_off, in_off):
    """贴着主壳的一层壳：从 (外表面+out_off) 到 (外表面+in_off)，可为负（壳内）。"""
    return shell_solid(p, out_off) - shell_solid(p, in_off)


# ------------------------------------------------------------------ 主壳
def x_sector(p, r0, r1, a0, a1, x0, x1, n=24):
    """绕徽章轴线（沿 x，过 y=0、z=slot_z）的扇环：半径 r0–r1、角度 a0–a1（度，y = r·sin a，z = r·cos a）、x0–x1。"""
    pts = []
    for i in range(n + 1):
        a = math.radians(a0 + (a1 - a0) * i / n)
        pts.append((-r1 * math.cos(a), r1 * math.sin(a)))
    for i in range(n, -1, -1):
        a = math.radians(a0 + (a1 - a0) * i / n)
        pts.append((-r0 * math.cos(a), r0 * math.sin(a)))
    cs = CrossSection([pts], FillRule.NonZero)
    return cs.extrude(x1 - x0).rotate([0, 90, 0]).translate([x0, 0, p['slot_z']])


BADGE_LUGS = (0.0, 120.0, 240.0)   # 旋扣凸耳的角度
LUG = dict(r=(39.6, 41.2), x=(106.0, 107.5), w=18.0, twist=28.0)   # 凸耳：径向、轴向、角宽；面圈拧 28° 锁住。凸耳放高，横槽下面的挡边有 1.5 mm 厚
CH = dict(r=(38.0, 41.0), x=(103.3, 108.0))   # 徽章座端面上的旋扣环槽（4.7 深：裙边下面的挡边 1.7、凸耳 1.5 厚，都 ≥ 嘉立创建议的 1.5）
MAGNETS = (60.0, 180.0, 300.0)     # 3 颗 Ø8 × 3 磁铁的角度，离轴 21 mm（让开正上、正下的两块背面接触板和正前方的走线）


def back_pads(p):
    """背面两块接触板的中心 (y, z)（坑底平面里，角度 0 = 正前方、90 = 正上）。"""
    bp = p['badge_back_port']
    return [(bp['r'] * math.sin(math.radians(a)), p['slot_z'] + bp['r'] * math.cos(math.radians(a))) for a in bp['angles']]


def side_pad_pocket(p, rp, xb, xf, ang):
    """侧面（徽章边上）接触板的安装位：坑壁内面挖一个平底窝（板子表面在中间和坑面齐平），后面开走线窗口通到座子里面；窝口朝前倒角，徽章往里推时针不会卡在窝边。"""
    bp = p['badge_port']
    a = math.radians(ang)
    u = np.array([0.0, math.sin(a), math.cos(a)])            # 径向（从轴线往外）
    tg = np.array([0.0, math.cos(a), -math.sin(a)])          # 切向
    xc = min(xb + bp['axial'], xf - bp['h'] / 2 - 1.6)       # 窝前沿到座子端面留 1.2 mm
    c = np.array([0.0, 0.0, p['slot_z']])
    def blk(r0, r1, hw, x0, x1):
        pts = []
        for rr in (r0, r1):
            for s_ in (-hw, hw):
                for xx in (x0, x1):
                    q = c + u * rr + tg * s_
                    pts.append([xx, q[1], q[2]])
        return Manifold.hull_points(pts)
    pocket = blk(rp - 1.0, rp + bp['t'], bp['w'] / 2 + 0.2, xc - bp['h'] / 2 - 0.2, xc + bp['h'] / 2 + 0.2)
    window = blk(rp, rp + p['wall'] + 1.0, bp['w'] / 2 - 2.0, xc - bp['h'] / 2 + 1.5, xc + bp['h'] / 2 - 1.5)
    lead = Manifold.batch_hull([blk(rp - 0.01, rp + 0.01, bp['w'] / 2 + 0.2, xc + bp['h'] / 2 + 0.2, xf + 1), blk(rp - 0.01, rp + 0.6, bp['w'] / 2 + 0.2, xf - 0.01, xf + 1)])
    return pocket + window + lead, (xc, u, tg)


def ring(p, sd, front=False, rear=False):
    """徽章座（原耳罩环的位置和外形）：外端面中间是放徽章的凹坑，坑底 3 颗磁铁、开出声孔；外圈一道环槽给旋扣面圈。
    座子朝里是空的，跟壳内相通（耳朵听得见徽章的声音和外面的声音）。下面伸出下颌连接耳。"""
    w, ro, L = p['wall'], p['ring_out_r'], p['ring_len']
    cx, zc = p['ring_x'], p['slot_z']
    x0, xf = cx - L / 2, cx + L / 2
    bd, bt = p['badge']
    rp = bd / 2 + 0.3                       # 凹坑半径
    xb = p['badge_floor_x']
    if front or rear:                       # 额头座 / 后徽章座：外圈只到坑底背面，后面封死；外径和面圈齐平，省重量
        L = xf - (xb - w)
        cx, x0 = xf - L / 2, xb - w
        ro = front_ro(p)
    c0, c1 = CH['r']; cx0, cx1 = CH['x']
    r = x_cyl(ro, L, cx, 0, zc) - x_cyl(ro - w, L + 1, cx, 0, zc)                              # 外圈
    r = r + (x_cyl(ro, w, xf - w / 2, 0, zc) - x_cyl(c1, w + 1, xf - w / 2, 0, zc))           # 外端面（环槽外侧）
    r = r + (x_cyl(c1 + w, xf - cx0, (cx0 + xf) / 2, 0, zc) - x_cyl(c1, 10, (cx0 + xf) / 2, 0, zc))   # 环槽外壁
    r = r + (x_cyl(c1 + w, w, cx0 - w / 2, 0, zc) - x_cyl(c0 - w, w + 1, cx0 - w / 2, 0, zc))   # 环槽底
    r = r + (x_cyl(c0, xf - cx0 + w, (cx0 - w + xf) / 2, 0, zc) - x_cyl(c0 - w, 40, cx, 0, zc))  # 环槽内壁
    r = r + (x_cyl(c0, w, xf - w / 2, 0, zc) - x_cyl(rp, w + 1, xf - w / 2, 0, zc))            # 内端面（凹坑外沿）
    r = r + (x_cyl(rp + w, xf - xb + w, (xb - w + xf) / 2, 0, zc) - x_cyl(rp, 30, cx, 0, zc))  # 凹坑侧壁
    r = r + x_cyl((ro if (front or rear) else rp + w), w, xb - w / 2, 0, zc)                               # 凹坑底（额头座的坑底一直铺到外圈，成了座子背板）
    # 边上的扩展口（pin 针，正上、正下各一个）：坑壁上接触板的安装位，线从后面的窗口进座子里面、进壳内（额头座后面是封死的，线只能留在座子里）
    for ang_ in p['badge_port']['angles']:
        r = r - side_pad_pocket(p, rp, xb, xf, ang_)[0]
    # 凸耳（在环槽外壁内侧）
    for a in BADGE_LUGS:
        r = r + x_sector(p, LUG['r'][0], c1 + 0.2, a - LUG['w'] / 2, a + LUG['w'] / 2, LUG['x'][0], LUG['x'][1])
    # 4 道加强筋：外圈 ↔ 凹坑侧壁
    for a in (45, 135, 225, 315):                                                 # 筋不往耳朵那边伸；朝耳朵的一头收成 120° 的尖（不留直角）
        r = r + Manifold.batch_hull([x_sector(p, rp + w - 0.2, ro - w + 0.2, a - 4, a + 4, xb - w + 1.0, cx0, 4),
                                     x_sector(p, rp + w - 0.2, ro - w + 0.2, a - 0.5, a + 0.5, xb - w, xb - w + 0.01, 4)])
    # 磁铁座：坑底背面的凸台，磁铁从坑底一面压进去（与坑底齐平）
    for a in MAGNETS:
        y, z = 21 * math.sin(math.radians(a)), zc + 21 * math.cos(math.radians(a))
        r = r + Manifold.cylinder(2.2, 4.4, 5.6, 32).rotate([0, 90, 0]).translate([xb - w - 2.2, y, z])   # 朝耳朵一头收成锥；磁铁底留 1.1 mm
        r = r - x_cyl(4.1, 3.2, xb - 1.5, y, z, 32)
    # 背面扩展口（pin 针，上下各一个）：坑底沉两块圆接触板（板面和坑底齐平，徽章被磁铁吸着把针压在板上；板子靠沉孔台阶托住），每块后面开走线孔
    bq = p['badge_back_port']
    for y_, z_ in back_pads(p):
        r = r + (Manifold.cylinder(1.21, bq['d'] / 2 + 0.3, bq['d'] / 2 + 1.5, 64).rotate([0, 90, 0]).translate([xb - w - 1.2, y_, z_]) - x_cyl(bq['hole'] / 2, 10, xb - w, y_, z_, 48))   # 坑底背面加一圈 1.2 mm 托环（外圈 45° 斜面，朝耳朵不留直角）
        r = r - x_cyl(bq['d'] / 2 + 0.15, 2 * bq['t'], xb, y_, z_, 64) - x_cyl(bq['hole'] / 2, 4 * w, xb - w / 2, y_, z_, 48) \
              - Manifold.cylinder(0.8, bq['hole'] / 2 + 0.8, bq['hole'] / 2, 48).rotate([0, 90, 0]).translate([xb - w - 1.2 - 0.01, y_, z_])
    if rear:                                # 后徽章座：背板封口，背板上 2 个通气孔（座子里的环形空腔通到下面的裙边、再进壳内）
        r = r - x_edge_round(ro, xf, 1.2, 0, zc) - x_edge_round(ro, x0, 1.2, 0, zc, top=False)
        for sz in (-1, 1):
            r = r - x_cyl(1.5, w + 2, x0 + w / 2, -6.0, zc + sz * 36.5, 24)
        return r
    if front:
        face, n_, up_, ex_ = front_frame(p)
        yl = (p['visor_y'][1] - 1.0 - face[1] - n_[1] * (x0 - xf)) / up_[1]       # 裙边上沿（世界 y = ycap）在局部坐标里的高度
        r = r - x_edge_round(ro, xf, 1.2, 0, zc) - (x_edge_round(ro, x0, 1.2, 0, zc, top=False) ^ box(-300, 300, yl + 1.5, 300, -300, 300))   # 背面外圈只在悬空那半圈倒圆，裙边那半圈和裙边平顺接上
        for sz in (-1, 1):                                    # 背板上 2 个 Ø3 通气孔：座子里的环形空腔通到裙边空腔，再从面罩上的排料孔出去（不留封死的空腔）
            r = r - x_cyl(1.5, w + 2, x0 + w / 2, -6.0, zc + sz * 36.5, 24)
        return r
    # 坑底出声孔：中间 Ø12，磁铁之间斜上、斜下各一个 Ø6（正前方那个让给走线）
    def hole(rr, y, z):   # 朝耳朵那面倒 1.5 mm 斜角
        return x_cyl(rr, 10, xb, y, z, 48) + Manifold.cylinder(1.5, rr + 1.5, rr, 48).rotate([0, 90, 0]).translate([xb - w - 0.9, y, z])
    r = r - hole(6.0, 0, zc)
    for a in MAGNETS:
        if (a + 60) % 360 == 0:
            continue
        aa = math.radians(a + 60)
        r = r - hole(3.0, 21 * math.sin(aa), zc + 21 * math.cos(aa))
    # 外圈下半部（露在壳外的那段）5 道进声槽，听得见环境声
    for a in (215, 245, 270, 295, 325):                                           # 槽口里外都倒 0.5（45°）
        sa, sb = x0 + 3, cx0 - 2
        r = r - x_sector(p, ro - w - 1, ro + 1, a - 3, a + 3, sa, sb)
        for rr, sg in ((ro, 1), (ro - w, -1)):
            da = math.degrees(2.0 / rr)
            r = r - Manifold.batch_hull([x_sector(p, rr - sg * 0.5 - 0.01, rr - sg * 0.5 + 0.01, a - 3, a + 3, sa, sb, 6),
                                         x_sector(p, rr + sg * 1.5 - 0.01, rr + sg * 1.5 + 0.01, a - 3 - da, a + 3 + da, sa - 2.0, sb + 2.0, 6)])
    # 圆边：外端面外圈倒 R1.2；朝里的筒口做一道全圆边（耳朵可能碰到）；坑底背面外圈（朝耳朵）倒 R0.8
    r = r - x_edge_round(ro, xf, 1.2, 0, zc)
    r = r - (x_edge_round(rp + w, xb - w, 0.8, 0, zc, top=False) - x_cyl(rp + w - 1.0, 10, xb - w, 0, zc, 96))
    r = r + bead([(x0, (ro - w / 2) * math.sin(t_), zc + (ro - w / 2) * math.cos(t_)) for t_ in np.linspace(0, 2 * math.pi, 145)], w / 2 + 0.3)
    # 下颌连接耳：徽章座底部向下伸出，两颗不同轴的螺丝固定下颌
    tab = Manifold.batch_hull([x_cyl(8, 3.0, 91.1, -66, 18, 48), x_cyl(7, 5, 91.1, -66, 18, 48), x_cyl(8, 3.0, 91.1, -66, 28, 48), x_cyl(7, 5, 91.1, -66, 28, 48),
                               round_box(88.6, 93.6, -62, 0, 10, 36, 1.5)]) \
        - x_cyl(ro - w, 30, 92, 0, zc)   # 往上接到徽章座外圈；下端两角 R8；各棱倒 1
    for (yy, zz) in CHIN_SCREWS:
        tab = tab - x_cyl(M3_CLEAR, 12, 91, yy, zz, 24)
    if p.get('chin_tabs', True):                     # 下颌和主壳一体，不要连接耳
        r = r + tab
    return r if sd > 0 else r.mirror([1, 0, 0])


CHIN_SCREWS = [(-64, 19), (-55, 29)]


def front_ro(p):
    return CH['r'][1] + p['wall'] + 0.4      # 额头座外半径 43：和旋扣面圈外径一样


def front_frame(p):
    """额头徽章座的坐标：返回 (外端面中心, 轴向 n, 面内朝上 up, 面内横向 ex)。
    中心取在面罩正中 y = front_badge[0] 处，轴向是那里的面罩法向再往下低 front_badge[1]°（几乎正对前方），外端面离面罩外表面 front_badge[2]。"""
    yc, tilt, hf = p['front_badge']
    R, C = np.array(p['face_r'], float), np.array(p['face_c'], float)
    s = math.sqrt(1 - ((yc - C[1]) / R[1]) ** 2)
    q = np.array([0.0, yc, C[2] + R[2] * s])
    g = (q - C) / R ** 2; g /= np.linalg.norm(g)
    a = math.radians(tilt)
    n = np.array([0.0, g[1] * math.cos(a) + g[2] * math.sin(a), -g[1] * math.sin(a) + g[2] * math.cos(a)])   # tilt < 0：往下低头
    up = np.cross(n, [1.0, 0, 0]); up = up if up[1] > 0 else -up
    ex = np.cross(n, up)
    return q + n * hf, n, up, ex


def pod_matrix(p):
    """电子舱局部坐标 → 世界坐标：x 横向，y 沿壳面向上，z 沿外法线，原点在后中线壳外表面上。"""
    pt, n, u, v = bay_axes(p, p['pod_th'], -math.pi / 2)
    yl = -v
    xl = np.cross(yl, n)
    return np.array([[xl[i], yl[i], n[i], pt[i]] for i in range(3)])


def pod_T(p, m):
    return m.transform(pod_matrix(p))


def pod_inv(p, m):
    """世界坐标 → 电子舱局部坐标。"""
    M = pod_matrix(p)
    R = M[:, :3]
    Ri = R.T
    t = -Ri @ M[:, 3]
    return m.transform(np.hstack([Ri, t[:, None]]))


def pod_pt(p, x, y, z):
    M = pod_matrix(p)
    return M[:, :3] @ np.array([x, y, z]) + M[:, 3]


def lbox(x0, x1, y0, y1, z0, z1):
    return Manifold.cube([x1 - x0, y1 - y0, z1 - z0]).translate([x0, y0, z0])


def rbox(hx, y0, y1, z0, z1, r, seg=32):
    """局部坐标里的圆角长方体（xy 圆角，沿 z 拉伸）。"""
    cs = CrossSection.square([2 * hx - 2 * r, y1 - y0 - 2 * r], True).offset(r, JoinType.Round, 2, seg)
    return cs.extrude(z1 - z0).translate([0, (y0 + y1) / 2, z0])


# 电子舱内部尺寸（局部坐标）
POD_BOARD = (36.0, -50.0, 12.0, -5.5, 3.1)    # 整套往外挪 4 mm，舱底离头 10 mm        # 主板腔：半宽、y 下/上、z 底/顶（舱底在壳外表面以内 10 mm）；z -0.9…0.8 是电池隔板
POD_BAT = (32.85, -46.5, 5.0, 4.8, 13.6)             # 电池仓：半宽、y 下/上、z 底/顶（805060 + 保护板，四周留 0.3 mm）
COVER_SCREWS = [(sx * 29.5, y) for sx in (-1, 1) for y in (-40.0, 4.0)]    # 外罩 4 颗 M2 × 8 圆头自攻：从壳里面（贴头那侧）穿过舱底拧进外罩的螺丝柱，外面看不到
BOARD_HOLES = [(sx * 22.0, y) for sx in (-1, 1) for y in (-46.0, -12.0)]   # 主板孔距 44 × 34（板 50 × 40，下沿 y -49.3）
BOARD_Z = (-4.1, -2.5)                              # 主板板厚范围（元件朝外）


def shield(pts, seg=32):
    """若干圆 (x, y, r) 的凸包轮廓。"""
    return CrossSection.batch_hull([CrossSection.circle(r, seg).translate([x, y]) for (x, y, r) in pts])


def pod_outer(p, d=0.0):
    """电子舱外形：底边贴着壳面（盾形，上端收窄成一条长斜坡接后脊），顶面是横向微弧的平台。d > 0 时整体往里缩 d（掏空成 2 mm 壁）。"""
    bx, br, by0, ux, uy, ur = p['pod_base']
    tx, ty0, ty1, tr = p['pod_top']
    H, Rc = p['pod_h'] - d, p['pod_crown'] - d
    R, C = p['dome_r'], p['dome_c']
    br2, ur2, tr2 = max(br - d, 0.5), max(ur - d, 0.5), max(tr - d, 0.5)
    foot = shield([(sx * (bx - br), by0 + br, br2) for sx in (-1, 1)] + [(sx * (ux - ur), uy - ur, ur2) for sx in (-1, 1)])
    base = pod_T(p, foot.extrude(36).translate([0, 0, -30])) ^ ell([r + 1.2 for r in R], C, p['seg']) ^ pod_T(p, lbox(-200, 200, -200, 200, -28, 40))   # 底边离壳面留 1.2 mm 高的竖边（不出薄刃，也是一道阴影线）
    crown = Manifold.cylinder(200, Rc, Rc, 256).rotate([90, 0, 0]).translate([0, 100, H - Rc])
    bev = 2.5
    plat = shield([(sx * (tx - tr), y, tr2) for sx in (-1, 1) for y in (ty0 + tr, ty1 - tr)])
    plat_in = shield([(sx * (tx - tr), y, max(tr2 - bev, 0.5)) for sx in (-1, 1) for y in (ty0 + tr, ty1 - tr)])
    top = (plat_in.extrude(6).translate([0, 0, H - 6]) ^ crown) + (plat.extrude(6).translate([0, 0, H - 6 - bev]) ^ crown.translate([0, 0, -bev]))
    # 腰线：平台向两侧和上方放大 6 mm、高度约一半处再加一层，侧面成外凸的两折面（下沿不放大，电池盒端盖仍和下沿齐平）
    mid_z = H * 0.42
    mid = shield([(sx * (tx + 6 - tr), y, tr2 + 2) for sx in (-1, 1) for y in (ty0 + tr, ty1 + 6 - tr)])
    top = top + (mid.extrude(1).translate([0, 0, mid_z - 1]) ^ crown.translate([0, 0, mid_z - H]))
    return Manifold.hull(base + pod_T(p, top))


def pod_board_cavity(p):
    hx, y0, y1, z0, z1 = POD_BOARD
    return rbox(hx, y0, y1, z0, z1, 4.0)


def build_pod_cover(p):
    """电子舱外罩（碳黑）：整块造型件，盖在壳面上。里面是电池仓（电芯用泡棉双面胶贴在隔板上），隔板下面是主板腔；
    下沿开 USB-C、两个按键孔和进风口，两侧斜面出风。4 根螺丝柱朝下伸到舱底，螺丝从壳里面拧上来，外面看不到螺丝。"""
    R, C, seg = p['dome_r'], p['dome_c'], p['seg']
    hx, y0, y1, z0, z1 = POD_BAT
    zt = POD_BOARD[4]
    # 外壁 1.6 mm；里面只留电池仓的侧壁（1.2）和隔板（1.7）
    sleeve = pod_T(p, lbox(-hx - 1.2, hx + 1.2, y0 - 1.2 - 6.0, y1 + 1.2, zt, 60))   # 下沿往下实填到外罩底斜面
    outer = pod_outer(p)
    # 外形是凸的：往 26 个方向各平移 1.6 再取交集 = 往里均匀缩 1.6
    hollow = outer
    for v in itertools.product((-1, 0, 1), repeat=3):
        if any(v):
            v = np.array(v, float); v /= np.linalg.norm(v)
            hollow = hollow ^ outer.translate(list(-p['wall'] * v))
    # 隔板有一部分低于壳面：壳上对应开口，隔板嵌在开口里
    cov = outer - ((ell([r + 0.15 for r in R], C, seg) + hollow) - sleeve)
    loc = pod_board_cavity(p) + lbox(-hx, hx, y0, y1, z0, z1)
    # 舱整体往外挪了 4 mm，主板腔下沿正好碰到外罩底面的斜坡，只剩 0.6 mm：腔体不许切进 1.6 mm 外壁（开口照样切穿）
    loc = loc ^ pod_inv(p, hollow + ell([r + 0.15 for r in R], C, seg))
    loc = loc + lbox(25.0, 31.0, -20.0, -14.0, zt - 1, z0 + 0.1)              # 电池线穿过隔板到主板（保护板那侧）
    # 下沿：USB-C、两个按键、进风口
    zb = BOARD_Z[1]
    loc = loc + lbox(-6.2, 6.2, -80, -40, zb + 1.6 - 3.3, zb + 1.6 + 3.3)      # USB-C：开口按插头外壳（12.4 × 6.6）留，插头能整个伸进去
    for sx in (-1, 1):
        loc = loc + Manifold.cylinder(40, 1.8, 1.8, 24).rotate([90, 0, 0]).translate([sx * 14.0, -40, zb + 1.6])
        for x in (21.0, 25.0, 29.0):
            slot = Manifold.hull(Manifold.cylinder(40, 1.0, 1.0, 16).rotate([90, 0, 0]).translate([sx * x, -40, -2.5]) +
                                 Manifold.cylinder(40, 1.0, 1.0, 16).rotate([90, 0, 0]).translate([sx * x, -40, 2.5]))
            loc = loc + slot + lbox(sx * x - 1.0, sx * x + 1.0, -80, -40, -8.0, -2.5)   # 进风槽下端开通到底边（不留 0.1 mm 的薄条）
        # 两侧斜面出风：3 道长圆槽（通主板腔）
        for y in (-32.0, -24.0, -16.0):
            x0 = 33.0 if sx > 0 else -60.0
            slot = Manifold.hull(Manifold.cylinder(27, 1.0, 1.0, 16).rotate([0, 90, 0]).translate([x0, y, -1.0]) +
                                 Manifold.cylinder(27, 1.0, 1.0, 16).rotate([0, 90, 0]).translate([x0, y, 3.0]))
            loc = loc + slot
    cov = cov - pod_T(p, loc)
    cov = cov - pod_T(p, pod_opening_chamfers(p))                                # 下沿和两侧所有开口倒 0.5
    # 4 根螺丝柱：从隔板往下伸到舱底上方 0.15 mm，底面开 M2 自攻孔
    zf = POD_BOARD[3]
    for (x, y) in COVER_SCREWS:
        post = Manifold.cylinder(zt - zf - 0.1, 2.8, 2.8, 28).translate([x, y, zf + 0.15]) - Manifold.cylinder(7.0, M2_SELF, M2_SELF, 16).translate([x, y, zf + 0.1])
        cov = cov + pod_T(p, post)
    return cov                                                                   # 顶面中线的装饰浅槽取消（0.4 mm 的直角台阶，也削薄了斜坡）


def pod_opening_chamfers(p):
    """电子舱外罩下沿（USB-C、按键、进风槽）和两侧出风槽的口部倒角刀（电子舱局部坐标）。
    沿开口轴线往外打射线找到外表面，从表面往里 0.5 mm 开始按 45° 放大。"""
    om = to_trimesh(pod_inv(p, pod_outer(p)))
    def hit(o, d):
        loc, _, _ = om.ray.intersects_location([o], [d])
        k = np.argmin(np.linalg.norm(loc - np.array(o), axis=1))
        return loc[k]
    zb = BOARD_Z[1]
    cuts = []
    dn = (0.0, -1.0, 0.0)
    # USB-C
    zc_ = zb + 1.6
    ys = max(hit((x, -40.0, z), dn)[1] for x in (-6.2, 6.2) for z in (zc_ - 3.3, zc_ + 3.3))
    cuts.append(Manifold.batch_hull([lbox(-6.2, 6.2, ys + 0.5, ys + 0.51, zc_ - 3.3, zc_ + 3.3), lbox(-8.7, 8.7, ys - 2.0, ys - 1.99, zc_ - 3.3, zc_ + 5.8)]))   # 下边贴着外罩底边，不往下倒
    for sx in (-1, 1):
        ys = hit((sx * 14.0, -40.0, zc_), dn)[1]                                    # 按键孔
        cuts.append(cyl_along(1.8, 2.5, (sx * 14.0, ys - 0.75, zc_), dn, 32, r2=4.3))
        for x in (21.0, 25.0, 29.0):                                                # 进风槽（下端开通到底边）
            cones = []
            for z in (2.5, -2.5, -6.0):
                try:
                    yh = hit((sx * x, -40.0, z), dn)[1]
                except ValueError:
                    continue
                cones.append(cyl_along(1.0, 2.5, (sx * x, yh - 0.75, z), dn, 24, r2=3.5))
            if len(cones) > 1:
                cuts.append(Manifold.batch_hull(cones))
        for y in (-32.0, -24.0, -16.0):                                             # 两侧出风槽
            d = (sx * 1.0, 0.0, 0.0)
            cones = []
            for z in (3.0, -1.0):
                xh = hit((sx * 33.0, y, z), d)[0]
                cones.append(cyl_along(1.0, 2.5, (xh + sx * 0.75, y, z), d, 24, r2=3.5))
            cuts.append(Manifold.batch_hull(cones))
    return Manifold.batch_boolean(cuts, OpType.Add)


def pod_shell_parts(p):
    """壳上的电子舱部分：舱底（把主板、电池和头隔开）、侧壁、主板支柱、外罩螺丝过孔。返回 (加的, 减的)。"""
    R, C, seg, w = p['dome_r'], p['dome_c'], p['seg'], p['wall']
    hx, y0, y1, z0, z1 = POD_BOARD
    tub = pod_T(p, Manifold.batch_hull([rbox(hx + w, y0 - w, y1 + w, z0 - w + 1.0, 3.0, 4.0 + w),
                                        rbox(hx + w - 1.0, y0 - w + 1.0, y1 + w - 1.0, z0 - w, z0 - w + 0.01, 3.0 + w)])) ^ ell(R, C, seg)   # 舱底朝头那一圈外棱倒 1 mm
    posts, holes = None, None
    for (x, y) in BOARD_HOLES:
        a = Manifold.cylinder(BOARD_Z[0] - z0 + 0.1, 2.6, 2.6, 24).translate([x, y, z0 - 0.1])
        h = Manifold.cylinder(BOARD_Z[0] - (z0 - w + 0.6) + 0.5, M2_SELF, M2_SELF, 16).translate([x, y, z0 - w + 0.6])   # 盲孔，舱底留 0.6 mm（主板用 M2 × 4）
        posts = a if posts is None else posts + a
        holes = h if holes is None else holes + h
    for (x, y) in COVER_SCREWS:
        holes = holes + Manifold.cylinder(w + 2, M2_CLEAR, M2_CLEAR, 20).translate([x, y, z0 - w - 1])   # 外罩螺丝过孔（螺丝从壳里面拧）
        # 舱底下沿那两颗：舱底在弯曲的壳壁里面，下面还压着一层壳——从里面开一个 Ø6 沉孔一直通到舱底，螺丝头和螺丝刀都进得去
        holes = holes + Manifold.cylinder(30, 3.0, 3.0, 32).translate([x, y, z0 - w - 30])
        # 沉孔口（壳内表面那一头）倒 1 mm 斜角：找到孔轴线穿出壳内表面的位置
        f_in = lambda sz: float(HF.dist(pod_pt(p, x, y, sz))[0]) - (p['shell_out'] - w)   # 壳内表面 = 头外 shell_out - w
        lo_, hi_ = z0 - w - 30, z0 - w
        if f_in(lo_) < 0 < f_in(hi_) or f_in(lo_) > 0 > f_in(hi_):
            for _ in range(40):
                m_ = (lo_ + hi_) / 2
                if (f_in(m_) < 0) == (f_in(lo_) < 0): lo_ = m_
                else: hi_ = m_
            holes = holes + Manifold.cylinder(1.6, 4.6, 3.0, 32).translate([x, y, lo_ - 1.1])
    cav = pod_board_cavity(p) - posts
    bx, by0, by1, bz0, bz1 = POD_BAT
    cav = cav + lbox(-bx - 1.25, bx + 1.25, by0 - 1.25, by1 + 1.25, z1 - 0.05, 40)
    cav = cav + Manifold.batch_hull([rz_rect(-9, 9, 0, 9, z0 - w + 0.6, z0 + 0.5, 3.0),
                                     rz_rect(-10.5, 10.5, -1.5, 10.5, z0 - w - 1.0, z0 - w - 0.9, 4.5)])   # 舱底走线孔（进壳内）：圆角，朝头那面倒斜角
    return tub, pod_T(p, cav + holes)


# 扩展位：(名称, th, ph)；避开头顶缝、面罩开合扫过的区域和电子舱
BAYS = [('top_back_l', 0.70, -math.pi / 2 - 1.0), ('top_back_r', 0.70, -math.pi / 2 + 1.0)]   # 往两边挪开，中间让给后徽章座
# 两侧通风槽（壳上直接开）
VENTS = [('side_l', 1.75, math.pi + 0.62), ('side_r', 1.75, -0.62)]
BAY_FOOT = (34, 44)
TOP_BAY = ('top_c', 0.04, math.pi / 2)   # 头顶中线的扩展位（炮塔转接板就是它的盖子）：名字、从头顶量的角度、方位


def bay_axes(p, th, ph):
    pt, n = dome_point(p, th, ph)
    if abs(n[0]) < 0.6:
        # 头顶和后脑的扩展位：盖板长边平行于后脊（全局 y-z 平面），两块盖板左右对称、不成 V 字
        ex = np.array([1.0, 0.0, 0.0])
        u = ex - n * np.dot(ex, n)
    else:
        up = np.array([0.0, 1.0, 0.0])
        u = np.cross(up, n)
        if np.linalg.norm(u) < 1e-6:
            u = np.array([1.0, 0, 0])
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    return pt, n, u, v


def exp_bay_features(p, th, ph):
    """扩展位：壳上两个螺丝凸台（内侧）+ 中间的接线孔；盖板是贴合曲面的 2 mm 板。"""
    pt, n, u, v = bay_axes(p, th, ph)
    w = p['wall']
    a, b = BAY_FOOT
    bosses, holes = None, None
    for s in (-1, 1):
        c = pt + v * s * (b / 2 - 5)
        q, nq = project_to_dome(p, c)
        boss = Manifold.batch_hull([cyl_along(5.0, 4.8, q - nq * (w + 1.6), nq, 32), cyl_along(4.0, 5.0, q - nq * (w + 2.5), nq, 32)])   # 往壳壁里多伸 0.8（折面壳内表面是平的，贴面不算连上） ^ ell([r - w + 0.3 for r in p['dome_r']], p['dome_c'], 96)   # 螺母孔外留 3 mm 壁，朝头那头倒 1 mm
        hole = cyl_along(M3_INSERT, 8, q - nq * (w + 2.0), nq, 20)
        bosses = boss if bosses is None else bosses + boss
        holes = hole if holes is None else holes + hole
    cable = place(Manifold.cube([10, 6, 12], True), pt, n)
    cable = cable + Manifold.batch_hull([place(Manifold.cube([10, 6, 0.01], True), pt - n * (w - 0.5), n),
                                         place(Manifold.cube([13, 9, 0.01], True), pt - n * (w + 1.0), n)])   # 接线孔朝里那面倒 0.5
    return bosses, holes + cable


def exp_bay_cover(p, th, ph):
    pt, n, u, v = bay_axes(p, th, ph)
    a, b = BAY_FOOT
    band = dome_band(p, 2.4, 0.4)
    R3 = np.column_stack([u, v, n])
    T = np.hstack([R3, pt.reshape(3, 1)])
    # 四边 1.2 mm 斜角：底面是完整外形，顶面每边收 1.2 mm
    def rr(wa, wb, rad, z):                                                         # 四角圆角的薄片（四个竖角也是圆的，不留直角）
        return CrossSection.square([wa - 2 * rad, wb - 2 * rad], True).offset(rad, JoinType.Round, 2, 32).extrude(0.01).translate([0, 0, z])
    foot = Manifold.batch_hull([rr(a, b, 4.0, -6), rr(a, b, 4.0, 0.4 + 0.5), rr(a - 2.4, b - 2.4, 2.8, 3.4)]).transform(T)
    cover = band ^ foot
    for s in (-1, 1):
        c = pt + v * s * (b / 2 - 5)
        q, nq = project_to_dome(p, c)
        cover = cover + (dome_band(p, 0.45, 0.05) ^ cyl_along(4.5, 12, q, nq, 32))   # 螺丝下面的垫圈：贴到壳面，沉孔底下有 1.2 mm，拧紧时盖板不被拉弯
    for s in (-1, 1):
        c = pt + v * s * (b / 2 - 5)
        q, nq = project_to_dome(p, c)
        cover = cover - cyl_along(M3_CLEAR, 10, q, nq, 20)
        cover = cover - cyl_along(3.1, 2.0, q + nq * (2.4 - 1.2 + 1.0), nq, 32)     # 沉孔 Ø6.2 深 1.2（圆头螺丝头只露 0.4 mm）
        cover = cover - cyl_along(3.1, 3.0, q + nq * (2.4 + 1.0), nq, 32, r2=6.1)   # 沉孔口倒 0.5
    for k in (-1, 0, 1):                                                            # 圆头长条通风槽
        L = a - 14
        slot = Manifold.batch_hull([Manifold.cylinder(30, 1.1, 1.1, 16, True).translate([sx * L / 2, k * 6, 0]) for sx in (-1, 1)]).transform(T)
        cover = cover - slot
        cones = []
        for sx in (-1, 1):                                                          # 槽口倒 0.5：两端各按当地曲面放一个锥，取凸包
            qe, ne = project_to_dome(p, pt + u * sx * L / 2 + v * k * 6)
            cones.append(cyl_along(1.1, 3.0, qe + ne * (2.4 + 1.0), ne, 24, r2=4.1))
        cover = cover - Manifold.batch_hull(cones)
    return cover


def cam_frame(p):
    w = p['wall']
    bx, by, bz = p['cam_board']
    x0 = p['cam_x0']
    x1 = x0 + bx + 2 * w
    y = p['cam_y']
    z0 = p['cam_z0']
    z1 = z0 + w + bz + 0.5                      # 舱口（前盖贴在这里）
    return x0, x1, y - by / 2 - w, y + by / 2 + w, z0, z1


CAM_EAR = 5.5   # 前盖螺丝耳（在舱体外侧 x1 一边）
CAM_R = 2.0     # 侧舱竖棱圆角


def cam_cover_blank(p):
    """侧舱前盖外形：和舱体、螺丝耳的轮廓一样（圆角），朝外一面四周倒 0.6 mm 斜角。"""
    w = p['wall']
    x0, x1, y0, y1, z0, z1 = cam_frame(p)
    def outline(d, h, z):
        parts = [rz_rect(x0 + d, x1 - d, y0 + d, y1 - d, z, z + h, CAM_R - d)]
        parts += [Manifold.cylinder(h, 3 - d, 3 - d, 32).translate([ex, ey, z]) for (ex, ey) in cam_ears(p)]
        return Manifold.batch_hull(parts)
    return Manifold.batch_hull([outline(0, w - 0.6, z1), outline(0.6, 0.01, z1 + w - 0.01)])


def cam_ears(p):
    x0, x1, y0, y1, z0, z1 = cam_frame(p)
    cy = (y0 + y1) / 2
    return [(x1 + CAM_EAR / 2, cy + s * 7) for s in (-1, 1)]


def plunger_parts(p, sd=1):
    """卡点柱塞（五金，用来做检查）：从舵机舱外端面伸出的柱塞体 + 完全伸出时的珠子（压在转环内端面 x = gx[0] 上）。"""
    f = ear_drive_frame(p)
    pl = p['plunger']
    y, z = f['det']
    X1 = f['pod'][1]
    xe = f['gx'][0] - pl['gap']                                    # 柱塞体端面
    body = x_cyl(pl['body'] / 2, xe - (X1 - 6.0), (X1 - 6.0 + xe) / 2, y, z, 32)
    rb = pl['ball'] / 2
    ball = Manifold.sphere(rb, 32).translate([xe + pl['reach'] - rb, y, z])
    if sd < 0:
        body, ball = body.mirror([1, 0, 0]), ball.mirror([1, 0, 0])
    return body, ball


def detent_hold(p):
    """座孔里的珠子被往闭合方向推出来要多大切向力：珠子贴着孔口爬，切向/法向 = 水平距离 / 珠心高度，弹簧力随压缩增大。返回（每侧最大保持力矩 N·m，珠子要爬的高度 mm）。"""
    pl = p['plunger']
    R = pl['ball'] / 2
    tip = pl['reach'] - pl['gap']
    h0 = R - tip
    rh = p['detent_seat'][1] / 2
    k = (pl['f1'] - pl['f0']) / pl['reach']
    best = 0.0
    for i in range(200):
        h = h0 + (R - h0) * i / 199
        x = math.sqrt(max(R * R - h * h, 0.0))
        if x > rh:
            continue
        F = pl['f0'] + k * (h - h0)
        best = max(best, F * x / h)
    return best * p['detent'][0] / 1000.0, R - h0                 # 卡点直接压在转环上：× 离面罩转轴的半径


def build_bezel(p, sd):
    """徽章旋扣面圈（信号橙）：压住徽章外沿 1.4 mm，下面的裙边插进徽章座端面的环槽，对准 3 个凸耳按下、拧 28° 锁住。
    顶面一道 1.6 mm 槽可嵌导光条。整圈是圆的（拧的时候要转），外径让开耳前侧舱。"""
    bd, bt = p['badge']
    xf = p['ring_x'] + p['ring_len'] / 2
    xb = p['badge_floor_x']
    top = xb + bt + 1.5                      # 面圈顶面（比徽章正面高 1.5 mm）
    ri_lip, rc = bd / 2 - p['badge_lip'], bd / 2 + 0.4
    ro = p['ring_out_r'] - 3.0           # 外径 86：拧的时候整圈转，要让开耳前侧舱（不能开缺口）
    zc = p['slot_z']
    c0, c1 = CH['r']; cx0, cx1 = CH['x']
    body = x_cyl(ro, top - xf, (xf + top) / 2, 0, zc, 128) - x_cyl(ri_lip, 40, xf, 0, zc, 128)
    body = body - x_cyl(rc, (xb + bt + 0.1 - xf) + 1, (xf - 1 + xb + bt + 0.1) / 2, 0, zc, 128)       # 徽章位置
    hl = top - 1.6 - xf + 1
    g0, g1 = ro - 6.4, ro - 4.8              # 顶面导光条槽（深 1.2）
    fm = p['fit_move']
    for (ra, rb) in ((rc + 1.6, c0 + fm - 0.01), (c1 - fm + 0.01, ro - 1.6)):   # 掏空（底面朝下，装上后被端面盖住；裙边那一圈留实）
        cav = x_cyl(rb, hl, (xf - 1 + top - 1.6) / 2, 0, zc, 128) - x_cyl(ra, hl + 1, (xf - 1 + top - 1.6) / 2, 0, zc, 128)
        cav = cav - (x_cyl(g1 + 1.2, 1.6 + 1.2, top - (1.6 + 1.2) / 2, 0, zc, 128) - x_cyl(g0 - 1.2, 10, top, 0, zc, 128))   # 只在槽下面那一圈把掏空压低，槽下留 1.6 mm 顶
        body = body - cav
    skirt = x_cyl(c1 - fm, xf - cx0 - 0.5 + 0.01, (cx0 + 0.5 + xf) / 2, 0, zc, 128) - x_cyl(c0 + fm, 20, xf, 0, zc, 128)   # 裙边在环槽里转：里外各留活动间隙
    for a in BADGE_LUGS:
        skirt = skirt - x_sector(p, c0 - 1, c1 + 1, a - LUG['w'] / 2 - 2, a + LUG['w'] / 2 + 2, cx0 - 1, LUG['x'][1] + 0.5)   # 竖槽：对准凸耳插进去（裙边整个开通，不留 0.4 mm 的薄皮）
        skirt = skirt - x_sector(p, c0 - 1, c1 + 1, a - LUG['w'] / 2 - 2, a + LUG['w'] / 2 + LUG['twist'] + 1, LUG['x'][0] - 0.5, LUG['x'][1] + 0.5)   # 横槽（开通）：拧过去卡住；往外拉时凸耳顶在槽下面 1.7 mm 的挡边上
    r = body + skirt
    r = r - (x_cyl(ro - 4.8, 1.2, top - 0.6, 0, zc, 128) - x_cyl(ro - 6.4, 1.4, top - 0.6, 0, zc, 128))   # 导光条槽
    r = r - x_edge_round(ro, top, 1.5, 0, zc) - x_edge_round(ri_lip, top, 0.6, 0, zc, outward=False) - x_edge_round(ro, xf, 0.6, 0, zc, top=False)   # 外圈 R1.5、压边内圈 R0.6、底边 R0.6
    r = r - (x_edge_round(g0, top, 0.4, 0, zc) ^ x_cyl(g0 + 0.8, 10, top, 0, zc, 128)) - (x_edge_round(g1, top, 0.4, 0, zc, outward=False) - x_cyl(g1 - 0.8, 10, top, 0, zc, 128))   # 导光条槽两边 R0.4（刀只管槽口那一圈）
    r = r - x_edge_round(ri_lip, xb + bt + 0.1, 0.4, 0, zc, outward=False, top=False)                          # 压边贴屏幕那一面的内棱 R0.4
    return r if sd > 0 else r.mirror([1, 0, 0])


def build_plugin_plate_l(p):
    """左舱通用插件接口的底板（选配，插件自己的外壳拧在它正面）：外形和前盖一样，2 颗 M2 拧进舱上的热熔螺母；
    正面 4 个凸台各埋一颗 M2 热熔螺母（孔距 plugin['pattern']），中间开过线口，舱里的 JST-GH 8P 线头从这里穿出来接插件。按右侧建模后镜像。"""
    w = p['wall']
    pg = p['plugin']
    x0, x1, y0, y1, z0, z1 = cam_frame(p)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    plate = cam_cover_blank(p)
    bd, bh = pg['boss']
    di, li = pg['insert']
    for sx in (-1, 1):
        for sy in (-1, 1):
            bx, by = cx + sx * pg['pattern'][0] / 2, cy + sy * pg['pattern'][1] / 2
            boss = Manifold.cylinder(bh, bd / 2, bd / 2 - 0.3, 32).translate([bx, by, z1 + w - 0.01])        # 侧面略收 0.3
            plate = plate + boss - cyl_along(di / 2, 2 * li, (bx, by, z1 + w + bh), (0, 0, 1), 24)
    cw, ch = pg['cable']
    plate = plate - rz_rect(cx - ch / 2, cx + ch / 2, cy - cw / 2, cy + cw / 2, z1 - 1, z1 + w + 1, 1.0)   # 过线口竖着开（13 高 × 5.5 宽），躲开四个凸台
    for (ex, ey) in cam_ears(p):
        plate = plate - cyl_along(M2_CLEAR, 10, (ex, ey, z1), (0, 0, 1), 16)
    return plate.mirror([1, 0, 0])


# ------------------------------------------------------------------ 面罩


GRILLE_ROWS = [(-55, 22), (-62, 23), (-69, 22), (-76, 19), (-83, 15)]   # 正面格栅：每排 (y, 半宽)，Ø4.4 圆孔、孔距 7、隔排错开半个孔距（孔间壁 ≥ 2.6）
GRILLE_HOLE = (2.2, 7.0)                                                            # 孔半径、孔距


def grille_holes(p):
    """格栅每个孔：(外表面点, 内表面点, 方向)。方向从护板曲率中心往外放射（孔壁和护板大致垂直）。"""
    C = np.array([0.0, -50.0, 40.0])                        # 护板（正面）曲率中心的近似
    r, pitch = GRILLE_HOLE
    out = []
    for k, (y, hw) in enumerate(GRILLE_ROWS):
        off = 0.0 if k % 2 == 0 else pitch / 2
        xs = np.arange(-hw + off, hw + 1e-6, pitch)
        xs = xs - (xs[0] + xs[-1]) / 2                      # 每排左右对称
        for x in xs:
            u = np.array([x, y, 130.0]) - C; u /= np.linalg.norm(u)
            qo, _ = HF.surf_point(u, p['visor_in'] + p['wall'], origin=C, field=FACE)
            qi, _ = HF.surf_point(u, p['visor_in'] - p['chin_in'], origin=C, field=FACE)
            out.append((qo, qi, u))
    return out


def chin_grille(p):
    """正面格栅切刀：Ø4 放射圆孔，孔口里外都倒 0.5 × 45°（离下巴 13 mm、手指会伸进去，不留直角棱）。"""
    r, _ = GRILLE_HOLE
    cuts = []
    for qo, qi, u in grille_holes(p):
        cuts.append(cyl_along(r, 40.0, qo, u, 24))
        # 孔口倒 0.5 × 45°：锥往壁外多伸 1 mm（等距面网格是平滑过的，和场上取的点差零点几毫米，锥短了会在孔口留一圈薄唇）
        cuts.append(cyl_along(r + 1.5, 1.6, qi - u * 0.2, u, 24, r2=r - 0.1))
        cuts.append(cyl_along(r - 0.1, 1.6, qo + u * 0.2, u, 24, r2=r + 1.5))
    return Manifold.batch_boolean(cuts, OpType.Add)


def strap_frame(p, sd=1):
    """下巴带挂带环的局部坐标：A 在下颌内表面上，n 朝里，s = 带子离开挂环的方向（贴着壁面、指向下巴底下的插扣），b = 带宽方向。"""
    st = p['strap']
    if st.get('on') == 'shell':                    # 挂在主壳耳后下沿（外表面上的穿带座，n 朝外）
        q, nn = HF.surf_point([sd, 0, 0], p['shell_out'], origin=(0, st['anchor'][0], st['anchor'][1]), field='Dc')
        if faceted(p):
            q, nn = facet_at(p, q)
        A, n = q, nn
    else:
        A, n = chin_inner_point(p, st['anchor'][0], st['anchor'][1], sd)
    B = np.array([0.0, st['chin'][0], st['chin'][1]])
    t = B - A
    sv = t - np.dot(t, n) * n; sv /= np.linalg.norm(sv)
    b = np.cross(n, sv); b /= np.linalg.norm(b)
    return A, n, sv, b, B


def strap_loop(p, sd=1):
    """下颌里面的挂带环：一根横梁架在两根短柱上，带子从横梁和下颌壁之间穿过、绕梁一圈缝死（或用日字扣）。
    横梁长度方向垂直于带子走向，所以带子是斜着往前下拉，不会横着勒脖子。"""
    A, n, sv, b, _ = strap_frame(p, sd)
    st = p['strap']
    hw = st['width'] / 2 + 2.0                    # 窗口半宽（带宽 + 两边各 2）
    g = st['gap']
    M = np.column_stack([b, sv, n])
    T = np.hstack([M, A.reshape(3, 1)])
    outer = round_box(-hw - 5, hw + 5, -4.5, 4.5, -1.6, g + 4.0, 1.5)
    win = round_box(-hw, hw, -12, 12, 0.3, g + 0.3, 0.9)
    return (outer - win).transform(T)


# ------------------------------------------------------------------ 窄桥、电子舱盖、内衬


# ------------------------------------------------------------------ 汇总
# ================================================================== 按头型的主壳、下颌护板、后徽章
# 预测试函数（点集 → 布尔）：视野、面部开口、下沿、面罩区域。圆边先在“中面”的球坐标网格上找出边界线再贴圆棒。

def _az_el(Q, eye):
    d = np.atleast_2d(Q) - eye
    az = np.degrees(np.arctan2(d[:, 0], d[:, 2]))
    el = np.degrees(np.arctan2(d[:, 1], np.hypot(d[:, 0], d[:, 2])))
    return az, el


def in_fov(p, Q, margin=0.0):
    """点是否在视野里：左右按两只眼各自量（每边 fov[0]，两眼取并集），上下按两眼中点量（往上 fov[1]、往下 fov[2]），各加 margin 度。"""
    h, up, dn = p['fov']
    Q = np.atleast_2d(Q)
    E0 = (HF.EYES[0] + HF.EYES[1]) / 2
    _, el = _az_el(Q, E0)
    side = np.zeros(len(Q), bool)
    for eye in HF.EYES:
        az, _ = _az_el(Q, eye)
        side |= np.abs(az) <= h + margin
    return side & (el <= up + margin) & (el >= -(dn + margin))


def in_face(p, Q, grow=0.0):
    z0, y0 = p['face_open']
    gy, gz, gx = p['glasses_box']
    Q = np.atleast_2d(Q)
    return (((Q[:, 2] > z0 - grow) & (Q[:, 1] < y0 + grow))
            | ((Q[:, 2] > gz - grow) & (Q[:, 1] < gy + grow) & (np.abs(Q[:, 0]) < gx + grow)))


def in_opening(p, Q, grow_deg=0.0, grow_mm=0.0):
    return (in_fov(p, Q, 3.0 + grow_deg) | in_face(p, Q, grow_mm)) & (seat_r(p, np.atleast_2d(Q)) > p['ring_out_r'] + 1.0 - grow_mm)


def rim_y(p, Q):
    """下沿高度：侧面 rim_side_y2，往后过渡到 rim_back_y。"""
    Q = np.atleast_2d(Q)
    a = np.degrees(np.abs(np.arctan2(Q[:, 0], Q[:, 2])))
    a0, a1 = p['rim_blend2']
    t = np.clip((a - a0) / (a1 - a0), 0, 1)
    t = t * t * (3 - 2 * t)
    return p['rim_side_y2'] + (p['rim_back_y'] - p['rim_side_y2']) * t


def seat_r(p, Q):
    """点到耳侧徽章座轴线（沿 x，过 y = 0、z = slot_z）的距离。"""
    Q = np.atleast_2d(Q)
    return np.hypot(Q[:, 1], Q[:, 2] - p['slot_z'])


_GRID = {}
GRID_N = (361, 721)   # 0.5° 网格


def surf_grid(d, n_th=GRID_N[0], n_ph=GRID_N[1], field=None):
    """离头 d 的等距面按 headform.CENTER 的球坐标网格采样。极轴取 +x（两个极点都落在耳侧徽章座的大孔里，壳上用不到）：
    th 从 +x 量 0–180°，ph 在 y-z 平面里从 +z 往 +y 量 −180–180°（ph = ±180° 是同一条线，接缝在正后方）。缓存到 build/cache/。"""
    field = field or HF.FIELD
    key = (round(d, 2), n_th, n_ph, field)
    if key in _GRID:
        return _GRID[key]
    fn = os.path.join(HF.CACHE, f'grid_{field}_{key[0]:g}_{n_th}x{n_ph}.npz')
    if os.path.exists(fn):
        z = np.load(fn)
        G = (z['th'], z['ph'], z['Q'])
        _GRID[key] = G
        return G
    TH = np.radians(np.linspace(0, 180, n_th)); PH = np.radians(np.linspace(-180, 180, n_ph))
    T, F = np.meshgrid(TH, PH, indexing='ij')
    U = np.stack([np.cos(T), np.sin(T) * np.sin(F), np.sin(T) * np.cos(F)], -1).reshape(-1, 3)
    step = 0.75
    ts = np.arange(0, 260, step)
    o = HF.CENTER
    best = np.full(len(U), np.nan)
    chunk = 3000
    for i in range(0, len(U), chunk):
        u = U[i:i + chunk]
        P_ = o + ts[None, :, None] * u[:, None, :]
        v = HF.dist(P_.reshape(-1, 3), field).reshape(len(u), len(ts)) - d
        cross = (v[:, :-1] < 0) & (v[:, 1:] >= 0)
        has = cross.any(1)
        idx = cross.shape[1] - 1 - np.argmax(cross[:, ::-1], 1)
        rr = np.arange(len(u))
        va, vb = v[rr, idx], v[rr, np.clip(idx + 1, 0, len(ts) - 1)]
        t = ts[idx] + step * va / (va - vb + 1e-9)
        best[i:i + chunk] = np.where(has, t, np.nan)
    Q = (o + best[:, None] * U).reshape(n_th, n_ph, 3)
    np.savez_compressed(fn, th=np.degrees(TH), ph=np.degrees(PH), Q=Q)
    G = (np.degrees(TH), np.degrees(PH), Q)
    _GRID[key] = G
    return G


def _mask_grid(d, mask_fn, blur=0.0, field=None):
    """mask 在网格上的取值；blur > 0（度）时先高斯模糊再取 0.5 等值，区域的角变圆（圆角半径约 2 × blur 度）。"""
    TH, PH, Q = surf_grid(d, field=field)
    flat = Q.reshape(-1, 3)
    ok = ~np.isnan(flat[:, 0])
    M = np.zeros(len(flat), bool)
    M[ok] = mask_fn(flat[ok])
    M = M.reshape(Q.shape[:2])
    M[:, -1] = M[:, 0]                       # ph = ±180° 是同一条线
    if blur > 0:
        from scipy.ndimage import gaussian_filter
        sig = blur / (180.0 / (Q.shape[0] - 1))
        Mf = gaussian_filter(M.astype(float), sig, mode=('nearest', 'wrap'))
        M = Mf > 0.5
        M[:, -1] = M[:, 0]
    return M


def region_edges(d, mask_fn, min_len=8, blur=0.0, field=None):
    """离头 d 的等距面上，mask_fn(点) 为真的区域的边界线（3D 折线列表）。"""
    from skimage import measure
    TH, PH, Q = surf_grid(d, field=field)
    M = _mask_grid(d, mask_fn, blur, field).astype(float)
    if blur > 0:
        from scipy.ndimage import gaussian_filter
        M = gaussian_filter(M, 1.0, mode=('nearest', 'wrap'))   # 等高线更顺
    # 接缝：两边各补一列，等高线跨过接缝时连续
    Mw = np.concatenate([M[:, -3:-1], M, M[:, 1:3]], 1)
    Qw = np.concatenate([Q[:, -3:-1], Q, Q[:, 1:3]], 1)
    lines = []
    for c in measure.find_contours(Mw, 0.5):
        i, j = c[:, 0], c[:, 1]
        keep = (j >= 2) & (j <= Mw.shape[1] - 3)
        if keep.sum() < 2:
            continue
        i, j = i[keep], j[keep]
        i0, j0 = np.clip(np.floor(i).astype(int), 0, Qw.shape[0] - 2), np.clip(np.floor(j).astype(int), 0, Qw.shape[1] - 2)
        fi, fj = (i - i0)[:, None], (j - j0)[:, None]
        pts = (Qw[i0, j0] * (1 - fi) * (1 - fj) + Qw[i0 + 1, j0] * fi * (1 - fj) + Qw[i0, j0 + 1] * (1 - fi) * fj + Qw[i0 + 1, j0 + 1] * fi * fj)
        pts = pts[~np.isnan(pts).any(1)]
        if len(pts) >= min_len:
            lines.append(pts)
    return lines


def resample(line, step=2.0):
    seg = np.linalg.norm(np.diff(line, axis=0), axis=1)
    keep = np.concatenate([[True], seg > 1e-6])
    line = line[keep]
    seg = np.linalg.norm(np.diff(line, axis=0), axis=1)
    s = np.concatenate([[0], np.cumsum(seg)])
    n = max(int(s[-1] / step), 2)
    t = np.linspace(0, s[-1], n)
    return np.stack([np.interp(t, s, line[:, k]) for k in range(3)], -1)


def solid_of(mask_fn, d0, d1, d_mask=None, blur=0.0, field=None):
    """等距面 d0–d1 之间、mask_fn 为真的那一块：按 0.5° 网格拼成的封闭网格（边界是网格台阶，之后贴圆边盖住）。
    判断 mask 用 d_mask 那层等距面上的点（默认两层中间）。"""
    TH, PH, Q0 = surf_grid(d0, field=field)
    _, _, Q1 = surf_grid(d1, field=field)
    M = _mask_grid(d_mask if d_mask is not None else (d0 + d1) / 2, mask_fn, blur, field)
    n_th, n_ph = M.shape
    W = n_ph - 1                              # 列 j 与 j + W 是同一条线
    C_ = M[:-1, :-1] & M[1:, :-1] & M[:-1, 1:] & M[1:, 1:]
    C_[0, :] = False; C_[-1, :] = False     # 极点那两圈不要
    bad = np.isnan(Q0).any(-1) | np.isnan(Q1).any(-1)
    C_ &= ~(bad[:-1, :-1] | bad[1:, :-1] | bad[:-1, 1:] | bad[1:, 1:])
    vid = lambda i, j: i * W + (j % W)
    V0 = Q0[:, :W].reshape(-1, 3); V1 = Q1[:, :W].reshape(-1, 3)
    NV = len(V0)
    V = np.vstack([V0, V1])
    F = []
    ii, jj = np.nonzero(C_)
    for i, j in zip(ii, jj):
        a, b, c, d = vid(i, j), vid(i + 1, j), vid(i + 1, j + 1), vid(i, j + 1)
        F += [(a, c, b), (a, d, c), (a + NV, b + NV, c + NV), (a + NV, c + NV, d + NV)]
    def cell(i, j):
        return 0 <= i < n_th - 1 and C_[i, j % W]
    for i, j in zip(ii, jj):
        # 四条边：没有相邻格的那条边做侧墙
        for (ni, nj, e0, e1) in ((i - 1, j, (i, j + 1), (i, j)), (i + 1, j, (i + 1, j), (i + 1, j + 1)), (i, j - 1, (i, j), (i + 1, j)), (i, j + 1, (i + 1, j + 1), (i, j + 1))):
            if not cell(ni, nj):
                p0, p1 = vid(*e0), vid(*e1)
                F += [(p0, p1, p1 + NV), (p0, p1 + NV, p0 + NV)]
    tm = trimesh.Trimesh(V, np.array(F), process=True)
    trimesh.repair.fix_normals(tm)
    if tm.volume < 0:
        tm.invert()
    return HF._to_manifold(tm)


def rim_keep(p, Q):
    Q = np.atleast_2d(Q)
    return Q[:, 1] > rim_y(p, Q)


_FACETS = {}


def facet_planes(p):
    """整壳折面的平面：(N, C)，板 k 是 N[k]·X ≤ C[k]。
    给了 fc['centers']：每块板是光滑壳外表面在一个切点上的切平面再往外 0.3（只往外长）；凹的地方（后颈）板中间最多往里收 dmax。
    没给：按排、按列撒中心点，每片壳面取最小二乘平面。"""
    fc = p['mecha']['facets']
    key = (fc['step'], tuple(fc['rows']), fc['exc'], fc['exc_sweep'], fc['dmax'], p['shell_out'], tuple(fc.get('centers') or ()))
    if key in _FACETS:
        return _FACETS[key]
    from scipy.spatial import cKDTree
    so = p['shell_out']
    S = to_trimesh(HF.offset_solid(so)).vertices
    S = S[rim_keep(p, S) & ~in_opening(p, S)]
    N, C = [], []
    if fc.get('centers'):
        Q, Nn = [], []
        for th, az in fc['centers']:
            t, a = math.radians(th), math.radians(az)
            q, n = HF.surf_point([math.sin(a) * math.sin(t), math.cos(t), math.cos(a) * math.sin(t)], so)
            n = n / np.linalg.norm(n)
            if az in (0, 180):
                n[0] = 0.0; n /= np.linalg.norm(n); q[0] = 0.0
                Q.append(q); Nn.append(n)
            else:
                Q += [q, q * [-1, 1, 1]]; Nn += [n, n * [-1, 1, 1]]
        # 面部开口上沿、两侧（面罩眉框、面罩片搭在上面的那一圈）：沿边每隔约 28 mm 再放一个切点，折面在这一圈离光滑壳面 ≤ 约 1.5 mm
        E = S[in_opening(p, S, grow_mm=fc.get('edge_w', 10.0)) & (S[:, 0] > 3.0) & (S[:, 1] > -20.0)]
        picked = []
        for q in E[np.argsort(-E[:, 1])]:
            if all(np.linalg.norm(q - r) > fc.get('edge_step', 18.0) for r in picked):
                picked.append(q)
        for q in picked:
            n = HF.normal(q[None])[0]; n = n / np.linalg.norm(n)
            Q += [q, q * [-1, 1, 1]]; Nn += [n, n * [-1, 1, 1]]
        Q, Nn = np.array(Q), np.array(Nn)
        _, lab = cKDTree(Q).query(S)
        for i in range(len(Q)):
            pts = S[lab == i]
            c = Nn[i] @ Q[i] + 0.3
            if len(pts):
                c = max(c, (pts @ Nn[i]).max() - fc['dmax'])
            N.append(Nn[i]); C.append(c)
        _FACETS[key] = (np.array(N), np.array(C))
        return _FACETS[key]
    cs = []
    for th in fc['rows']:
        n = max(2, int(round(360 * math.sin(math.radians(th)) / fc['step'] / 2)) * 2)
        d = 360.0 / n
        cs += [HF.surf_point([-math.cos(math.radians(90 + (j + 0.5) * d)) * math.sin(math.radians(th)), math.cos(math.radians(th)),
                              math.sin(math.radians(90 + (j + 0.5) * d)) * math.sin(math.radians(th))], so)[0] for j in range(n)]
    cs = np.array(cs)
    _, lab = cKDTree(cs).query(S)
    for i in range(len(cs)):
        pts = S[lab == i]
        if len(pts) < 5:
            continue
        cen = pts.mean(0)
        _, _, vt = np.linalg.svd(pts - cen, full_matrices=False)
        n = vt[2] if vt[2] @ (cen - HF.CENTER) > 0 else -vt[2]
        pr = pts @ n
        zone = (np.abs(pts[:, 0]) < 62) & (pts[:, 1] > 55) & (pts[:, 2] > -15)
        hi = pr.min() + (fc['exc_sweep'] if zone.any() else fc['exc'])
        c = min(max(pr.max() - fc['dmax'], pr.min() + 0.3), hi)
        N.append(n); C.append(c)
    _FACETS[key] = (np.array(N), np.array(C))
    return _FACETS[key]


def faceted(p):
    return bool(p.get('mecha', {}).get('facets'))


def shell_solid(p, off=0.0):
    """主壳外表面往外 off（负 = 往里）包起来的实体：折面壳是多面体，否则是头型等距面。"""
    if faceted(p):
        N, C = facet_planes(p)
        return facet_polytope(N, C, -off)
    return HF.offset_solid(p['shell_out'] + off)


def shell_outer(p, off=0.0):
    """光滑壳和折面壳里更靠外的那层（往外让位用）。"""
    m = HF.offset_solid(p['shell_out'] + off)
    if not faceted(p):
        return m
    so = p['shell_out']
    if 'reg' not in _FACETS:                           # 折面多面体往下没有底：只取主壳实际覆盖的那一片（径向厚板）
        _FACETS['reg'] = solid_of(lambda Q: rim_keep(p, Q) & ~in_opening(p, Q, grow_deg=-2.0, grow_mm=-3.0), so - 12.0, so + 60.0, d_mask=so, blur=2.0)   # 比主壳边多出 3 mm（盖住壳边的圆边珠子）
    return m + (shell_solid(p, off) ^ _FACETS['reg'])


def facet_at(p, X):
    """点 X 沿 CENTER 射线落在折面壳外表面上的点和那块板的法线。"""
    N, C = facet_planes(p)
    u = np.asarray(X, float) - HF.CENTER; u = u / np.linalg.norm(u)
    nu = N @ u
    t = np.where(nu > 1e-6, (C - N @ HF.CENTER) / np.where(nu > 1e-6, nu, 1.0), np.inf)
    k = int(np.argmin(t))
    return HF.CENTER + u * t[k], N[k].copy()


def facet_polytope(N, C, off):
    from scipy.spatial import HalfspaceIntersection, ConvexHull
    A = np.vstack([N, [[0, -1.0, 0]]]); b = np.concatenate([-(C - off), [-200.0]])
    hi = HalfspaceIntersection(np.column_stack([A, b]), HF.CENTER.astype(float))
    tm = trimesh.Trimesh(hi.intersections, ConvexHull(hi.intersections).simplices)
    trimesh.repair.fix_normals(tm)
    return HF._to_manifold(tm)


def shell_inner(p):
    """主壳“里面”（贴着壳长的零件用它切掉朝头那部分）：光滑壳内表面以内、且折面壳内表面以内（取两者里更靠里的那层），
    这样凸台、裙边、加强带都能一直长到折面壳上（折面板比光滑壳面往里收了 0–2.5 mm）。"""
    inn = HF.offset_solid(p['shell_out'] - p['wall'])
    if p.get('mecha', {}).get('facets'):
        N, C = facet_planes(p)
        inn = inn ^ facet_polytope(N, C, p['wall'])
    return inn


def facet_grooves(p):
    """装甲板分缝线：每块大平面板离板边 inset 处刻一圈浅槽（宽 gw、深 gd，槽底还剩 wall - gd）。
    只刻够大的板（内缩以后短边还 ≥ min_w）；贴壳的凸台、座子是后加上去的，会把它们脚下的槽填回去。"""
    from scipy.spatial import HalfspaceIntersection
    from shapely.geometry import Polygon
    gv = p['mecha']['grooves']
    N, C = facet_planes(p)
    A = np.vstack([N, [[0, -1.0, 0]]]); b = np.concatenate([-C, [-200.0]])
    V = HalfspaceIntersection(np.column_stack([A, b]), HF.CENTER.astype(float)).intersections
    hw, gd = gv['w'] / 2, gv['d']
    parts = []
    for i in range(len(N)):
        n = N[i]
        P_ = V[np.abs(V @ n - C[i]) < 1e-5]
        if len(P_) < 3:
            continue
        cen = P_.mean(0)
        e1 = np.cross(n, [0, 1.0, 0] if abs(n[1]) < 0.9 else [1.0, 0, 0]); e1 /= np.linalg.norm(e1); e2 = np.cross(n, e1)
        uv = np.column_stack([(P_ - cen) @ e1, (P_ - cen) @ e2])
        uv = uv[np.argsort(np.arctan2(uv[:, 1], uv[:, 0]))]
        poly = Polygon(uv).buffer(0).buffer(-gv['inset'], join_style=2)
        if poly.is_empty or poly.geom_type != 'Polygon':
            continue
        mr = poly.minimum_rotated_rectangle.exterior.coords
        if min(np.linalg.norm(np.subtract(mr[0], mr[1])), np.linalg.norm(np.subtract(mr[1], mr[2]))) < gv['min_w']:
            continue
        ring = np.asarray(poly.exterior.coords)
        for a_, b_ in zip(ring[:-1], ring[1:]):
            d_ = b_ - a_; L_ = np.linalg.norm(d_)
            if L_ < 1e-6:
                continue
            d_ /= L_; t_ = np.array([-d_[1], d_[0]])
            pts = []
            for q2 in (a_ - d_ * hw, b_ + d_ * hw):
                for sg in (-1, 1):
                    for h_ in (1.0, -gd):
                        uv_ = q2 + t_ * sg * hw
                        pts.append(tuple(cen + e1 * uv_[0] + e2 * uv_[1] + n * h_))
            parts.append(Manifold.hull_points(pts))
    return Manifold.batch_boolean(parts, OpType.Add) if parts else Manifold()


def facet_project(p, X, off):
    """把点沿 CENTER 射线挪到折面壳（外表面往里 off）上。"""
    N, C = facet_planes(p)
    X = np.atleast_2d(X)
    u = X - HF.CENTER; u = u / np.linalg.norm(u, axis=1, keepdims=True)
    nu = u @ N.T
    t = np.where(nu > 1e-6, (C[None, :] - off - (N @ HF.CENTER)[None, :]) / np.where(nu > 1e-6, nu, 1.0), np.inf)
    return HF.CENTER + u * t.min(1)[:, None]


def shell_body(p):
    """光滑主壳：头外 shell_out 的等距壳（壁厚 wall），下沿按 rim_y，前面按视野 + 面部开口切开；边缘贴全圆边。"""
    w = p['wall']
    so = p['shell_out']
    keep = lambda Q: rim_keep(p, Q) & ~in_opening(p, Q)
    er = w / 2 + 0.3
    if p.get('mecha', {}).get('facets'):              # 机甲风：整壳折面（平面板拼成，壁厚仍是 wall）
        N, C = facet_planes(p)
        shell = (facet_polytope(N, C, 0.0) - facet_polytope(N, C, w)) ^ solid_of(keep, so - w - 8.0, so + 30.0, d_mask=so - w / 2, blur=2.0)   # mask 按光滑壳中面判（和圆边珠子同一条线）
        if p['mecha'].get('grooves'):
            shell = shell - facet_grooves(p)
        for ln in region_edges(so - w / 2, keep, blur=2.0):
            shell = shell + bead(facet_project(p, resample(ln, 2.0), w / 2), er)
        return shell
    shell = HF.offset_solid(so) - HF.offset_solid(so - w)
    shell = shell ^ solid_of(keep, so - w - 1.0, so + 1.0, blur=2.0)
    for ln in region_edges(so - w / 2, keep, blur=2.0):
        shell = shell + bead(resample(ln, 2.0), er)
    return shell


def offset_solid_zshift(d, delta, z0, z1, field=None):
    """离头 d 的等距实体，但 z 越往前等距面越往外挪：z ≤ z0 不挪，z ≥ z1 挪 delta，中间 smoothstep 过渡。"""
    from skimage import measure
    D, lo, h = HF._field(field)
    zs = lo[2] + h * np.arange(D.shape[2])
    t = np.clip((zs - z0) / (z1 - z0), 0, 1)
    sh = delta * t * t * (3 - 2 * t)
    v, f, _, _ = measure.marching_cubes(D - sh[None, None, :], level=float(d), spacing=(h, h, h))
    tm = trimesh.Trimesh(v + lo, f)
    tm = max(tm.split(only_watertight=True), key=lambda c: np.prod(c.extents))
    trimesh.smoothing.filter_taubin(tm, lamb=0.5, nu=-0.53, iterations=10)
    if tm.volume < 0:
        tm.invert()
    return HF._to_manifold(tm)


def zshift_of(z, delta, z0, z1):
    t = np.clip((np.asarray(z) - z0) / (z1 - z0), 0, 1)
    return delta * t * t * (3 - 2 * t)


def chin_body(p):
    """下颌护板主体：头外 visor_in 的等距壳，y 在 chin_y2 之间、z > chin_back_z；正面格栅；两侧带侧舱和连接耳的凸台。"""
    w, vi = p['wall'], p['visor_in']
    y0, y1 = p['chin_y2']
    ci = p['chin_in']                                   # 护板往里加厚（外形、面罩片挡边不变）
    fl = p.get('mecha', {}).get('flush')
    if fl:                                              # 护杠正面整体往外挪到和面罩片外表面平齐（壁厚不变）
        g, t = p['shield_t']
        dl = g + t
        # 面罩片在两侧是贴着主壳那层走的（比贴脸那层靠外 3–4 mm）。护杠外表面用和面罩片外表面同一个并集，两侧也平齐；
        # 只在 z > side_z（插座前面）这么做，z 在 side_z … side_z + 6 之间内表面不跟着挪 = 一段实心台肩，把前后两段连起来
        zc, dco = chin_side(p)
        ys = p['mecha'].get('side_y', -78.0)             # 只到 y side_y 为止：再往下不往外挪（侧弯头时护杠下沿离肩 ≥ 5 mm），那里也留一道 6 mm 台肩
        clip = lambda z_, y_: box(-300, 300, y_, 400, z_, 400)
        outer = offset_solid_zshift(vi + w, dl, fl[0], fl[1], FACE) + (HF.offset_solid(dco) ^ clip(zc, ys))
        inner = offset_solid_zshift(vi - ci, dl, fl[0], fl[1], FACE) + (HF.offset_solid(dco - (w + ci)) ^ clip(zc + 6.0, ys + 6.0))
        body = outer - inner
    else:
        dl = 0.0
        body = HF.offset_solid(vi + w, field=FACE) - HF.offset_solid(vi - ci, field=FACE)
    m = lambda Q: (Q[:, 1] >= y0) & (Q[:, 1] <= y1) & (Q[:, 2] >= p['chin_back_z'])
    if fl:                                              # 上下沿是水平面：直接用平面切
        c = body ^ box(-300, 300, y0, y1, p['chin_back_z'], 400)
    else:
        c = body ^ solid_of(m, vi - ci - 1.0, vi + w + dl + 12.0, d_mask=vi + (w - ci) / 2, blur=3.0, field=FACE)
    er = (w + ci) / 2 + 0.25
    for ln in region_edges(vi + (w - ci) / 2, m, blur=3.0, field=FACE):
        ln = resample(ln, 2.0)
        if fl:                                          # 圆边珠子放在壁的正中（沿法线往外找到“离外表面 (w+ci)/2”的地方）
            nrm = HF.normal(ln, field=FACE); nrm[:, 1] = 0.0; nrm /= np.linalg.norm(nrm, axis=1, keepdims=True)   # 水平往外挪（留在上 / 下沿那个平面里）
            sbest = np.zeros(len(ln)); done = np.zeros(len(ln), bool)
            for s_ in np.arange(-1.0, 12.01, 0.1):       # 离内表面半个壁厚（两侧台肩那段壁更厚：保证朝脸的那条棱是圆的）
                ok_ = (chin_f(p, ln + nrm * s_)[1] >= (w + ci) / 2) & ~done
                sbest[ok_] = s_; done |= ok_
            ln = ln + nrm * sbest[:, None]
        c = c + bead(ln, er)
    return c


CHIN_SLOTS = dict(r=2.0, tops=(36.0, 46.0, 56.0), lean=-5.0, y=(-61.0, -80.0), flare=0.5)   # 护杠两颊的斜进气槽（穿透，只倒朝脸那一侧的槽口）：槽半宽、
# 每条槽上端的方位角（从正前方往两侧，°）、下端比上端往前偏多少度、上下端高度、槽口倒角。呼出的气从这里出去


def chin_side(p):
    g, t = p['shield_t']
    return p['mecha'].get('side_z', 44.0), p['shell_out'] + p.get('visor_gap', 0.6) + p['wall'] + g + t


def chin_f(p, X):
    """护杠（flush 模式）外、内表面的有符号距离（> 0 在外面）。"""
    w, vi, ci = p['wall'], p['visor_in'], p['chin_in']
    fl = p['mecha']['flush']; g, t = p['shield_t']
    zc, dco = chin_side(p)
    X = np.atleast_2d(X)
    dh = HF.dist(X, field=FACE) - zshift_of(X[:, 2], g + t, fl[0], fl[1])
    dc = HF.dist(X, field='Dc')
    ys = p['mecha'].get('side_y', -78.0)
    fo = np.maximum(dh - (vi + w), np.where((X[:, 2] > zc) & (X[:, 1] > ys), dc - dco, -1e9))
    fi = np.maximum(dh - (vi - ci), np.where((X[:, 2] > zc + 6.0) & (X[:, 1] > ys + 6.0), dc - (dco - w - ci), -1e9))
    return fo, fi


def chin_slots(p):
    cs = CHIN_SLOTS
    r, fz = cs['r'], cs['flare']
    cut = Manifold()
    ss = np.arange(-4.0, 14.01, 0.1)
    for sd in (-1, 1):
        for az in cs['tops']:
            ends = []
            for a_, y_ in ((az, cs['y'][0]), (az + cs['lean'], cs['y'][1])):
                a = math.radians(a_)
                q, n = HF.surf_point([sd * math.sin(a), 0, math.cos(a)], p['visor_in'], origin=(0, y_, 40.0), field=FACE)
                n = n / np.linalg.norm(n)
                fo, fi = chin_f(p, q + n * ss[:, None])
                ends.append((q, n, float(ss[np.argmax(fi > 0)]), float(ss[np.argmax(fo > 0)])))
            cut = cut + Manifold.batch_hull([cyl_along(r, so_ - si_ + 4.0, q + n * (si_ + so_) / 2, n, 24) for q, n, si_, so_ in ends])
            cut = cut + Manifold.batch_hull([cyl_along(r + fz, fz + 0.05, q + n * (si_ + fz / 2), n, 24, r2=r) for q, n, si_, so_ in ends])
    return cut


def rear_frame(p):
    """后徽章座：后中线上 rear_badge_th 处的壳外表面点、外法线，座子朝上的方向。"""
    q, n = dome_point(p, p['rear_badge_th'], -math.pi / 2)
    up = np.cross(n, [1.0, 0, 0]); up = up if up[1] > 0 else -up
    return q, n, up, np.cross(n, up)


def rear_T(p, lift=0.5):
    """耳侧座子局部坐标（轴向 +x、外端面 x = xf、圆心 y = 0, z = slot_z）→ 后脑：背板外表面离壳面最高处 lift。"""
    q, n, up, ex = rear_frame(p)
    xf, xb, w = p['ring_x'] + p['ring_len'] / 2, p['badge_floor_x'], p['wall']
    ro = front_ro(p)
    # 背板（座子局部 x = xb - w）放在壳外表面上方：背板外圈离壳面 lift（壳面是凸的，中间更高，这里按外圈算）
    sag = 0.0
    for t_ in np.linspace(0, 2 * math.pi, 24, endpoint=False):
        pt = q + ro * (math.cos(t_) * up + math.sin(t_) * ex)
        qq, _ = project_to_dome(p, pt)
        sag = max(sag, float(np.dot(qq - q, n)))
    if faceted(p):
        lift = -0.4                                    # 折面壳：后徽章座正下面是一整块平板，背板直接埋进板里 0.4
    face = q + n * (sag + lift + (xf - (xb - w)))
    Rm = np.column_stack([n, up, ex])
    t = face - Rm @ np.array([xf, 0.0, p['slot_z']])
    return np.hstack([Rm, t.reshape(3, 1)])


def rear_seat(p):
    """后徽章座 + 下面接到壳上的裙边。裙边里面通壳内（徽章线、通气）。"""
    w = p['wall']
    T = rear_T(p)
    q, n, up, ex = rear_frame(p)
    ro = front_ro(p)
    xb = p['badge_floor_x']
    back = (np.array(T)[:, :3] @ np.array([xb - w, 0.0, p['slot_z']])) + np.array(T)[:, 3]
    seat = ring(p, 1, rear=True).transform(T)
    skirt = cyl_along(ro, 40, back - n * 20, n, 128) - cyl_along(ro - w, 40.5, back - n * 20.2, n, 128)
    skirt = skirt - shell_inner(p)
    hole = cyl_along(ro - w, 40, back - n * 20.5, n, 128) ^ shell_outer(p, 0.5)   # 壳上开口：裙边里面通壳内
    return seat + skirt, hole, T


def seat_edge_bead(p, sd):
    """主壳上徽章座大孔的边、露在座子筒口外面那段：全圆边。"""
    w = p['wall']
    rh, x_in = p['ring_out_r'] - w, p['ring_x'] - p['ring_len'] / 2
    so = p['shell_out'] - w / 2
    pts, segs = [], []
    for t_ in np.linspace(0, 2 * math.pi, 241):
        y_, z_ = rh * math.sin(t_), p['slot_z'] + rh * math.cos(t_)
        try:
            q, _ = HF.surf_point([sd, 0, 0], so, origin=(0, y_, z_))
        except ValueError:
            q = None
        ok = q is not None and abs(q[0]) < x_in + 1.5 and rim_keep(p, q)[0] and not in_opening(p, q)[0]
        if ok:
            pts.append(q)
        elif pts:
            segs.append(pts); pts = []
    if pts: segs.append(pts)
    out = None
    for sg in segs:
        if len(sg) > 1:
            b = bead(sg, w / 2 + 0.3)
            out = b if out is None else out + b
    return out


def build_shell(p):
    """主壳（一整件）：头型等距壳 + 耳侧徽章座 + 舵机座 + 后脑电子舱舱底 + 头顶扩展位 + 后徽章座。"""
    w = p['wall']
    inner_full = HF.offset_solid(p['shell_out'] - w)
    shell = shell_body(p)
    if faceted(p):                                     # 电子舱外罩（按光滑壳面做的）脚下和四周 1.5 mm 以内用光滑壳，外面一圈实心台阶接到折面板上
        po = pod_outer(p)
        gr = lambda d: Manifold.batch_boolean([po.translate(list(d * np.array(v_))) for v_ in ((0, 0, 0), (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))], OpType.Add)
        gb, gc = gr(3.0), gr(5.5)                     # 外罩四周留一圈 3 mm 宽的沟，沟外面一圈 2.5 mm 宽的实心台阶接到折面板上
        sm_in = HF.offset_solid(p['shell_out'] - w)
        shell = (shell - gb) + ((HF.offset_solid(p['shell_out']) - sm_in) ^ gc) + ((shell_solid(p) - sm_in) ^ (gc - gb))
    tub, cav = pod_shell_parts(p)
    shell = shell + (tub - inner_full) + (tub ^ inner_full)
    shell = shell - cav
    for _, th, ph in BAYS:
        bo, ho = exp_bay_features(p, th, ph)
        shell = shell + bo - ho
    for sd in (-1, 1):
        shell = shell - x_cyl(p['ring_out_r'] - w, 46, sd * (p['ring_x'] - 8), 0, p['slot_z'])
        b = seat_edge_bead(p, sd)
        if b is not None:
            shell = shell + b
        shell = shell + ring(p, sd)
    rs, hole, _ = rear_seat(p)
    shell = shell - hole + rs
    # 下颌护板并进主壳（加过渡壁），两侧耳部模块（都是插件舱）
    if p.get('chin_detach'):
        shell = shell + side_pillars(p)                  # 下颌是可拆护杠（build_chin_bar），主壳只留两侧耳部模块下面的插座
    else:
        shell = shell + build_chin_core(p) + chin_bridge(p) + side_pillars(p)
    strap_cut = None
    if p['strap'].get('on') == 'shell':
        for sd in (-1, 1):
            a_, c_ = strap_anchor_shell(p, sd)
            shell = shell + a_
            strap_cut = c_ if strap_cut is None else strap_cut + c_
    cuts = []
    for sd in (-1, 1):
        a_, c_ = ear_pod(p, sd, camera=False)                 # 两侧都是插件舱（右耳不再放摄像头）
        shell = shell + a_
        cuts.append(c_)
    shell = shell - Manifold.batch_boolean(cuts, OpType.Add)
    if strap_cut is not None:
        shell = shell - strap_cut
    if p.get('mecha', {}).get('spine'):
        shell = shell - spine_cutter(p)
    shell = shell - shell_vents(p)
    shell = shell + ear_drive_cut(p, add=True)
    shell = shell - ear_drive_cut(p)
    # 下颌上沿圆边、主壳下沿圆边和耳部模块顶面之间会围出一条 30 mm³ 的封闭细缝（排不出粉）：封闭空腔直接填实
    return fill_voids(shell)


def spine_cutter(p):
    """头顶中脊凹板：|x| ≤ 半宽 的一条，从额头一直到后徽章座上沿，主壳外表面往下凹 depth，两边 45° 倒角（三级台阶近似）。"""
    hw, d = p['mecha']['spine']
    so = p['shell_out']
    cut = Manifold()
    for f in (1 / 3, 2 / 3, 1.0):
        cut = cut + ((HF.offset_solid(so + 3.0) - HF.offset_solid(so - d * f)) ^ box(-(hw - d * f), hw - d * f, -300, 300, -300, 300))
    q, n, up, ex = rear_frame(p)
    A = q + up * (front_ro(p) + 6.0)
    keep = box(-300, 300, -300, 300, 0, 600).transform(np.hstack([np.column_stack([np.cross(n, up), n, up]), A.reshape(3, 1)]))   # 后徽章座上沿再往上 6 mm 那个面的前面
    return cut ^ keep


def fill_voids(m):
    comps = m.decompose()
    pos = [c for c in comps if c.volume() > 0]
    return Manifold.batch_boolean(pos, OpType.Add) if len(pos) > 1 else pos[0]


# 通风：前额上方 6 道进风、后脑两侧 8 道出风（走路时前后压差把壳里的热气带出去；内衬要留前后贯通的风道）
VENTS = [(22, 15), (30, 20), (38, 25)]                       # 进风：(从头顶量的角度°, 离正前方的方位角°)，左右对称
EXHAUSTS = [(48, 40), (56, 35), (64, 30), (72, 35)]          # 出风：(角度°, 离正后方的方位角°)
VENT_R, VENT_DTH = 2.0, 4.0                                  # 槽半宽、槽沿经线方向的半长（度）


def vent_slots(p):
    out = []
    for th, dph in VENTS:
        for s_ in (-1, 1):
            out.append((th, 90 + s_ * dph))
    for th, dph in EXHAUSTS:
        for s_ in (-1, 1):
            out.append((th, -90 + s_ * dph))
    return out


def shell_vents(p):
    """主壳通风槽切刀：每道槽沿经线方向，两头各一根沿壳法向的圆棒取凸包（槽壁和壳面垂直）。"""
    cuts = []
    for th, ph in vent_slots(p):
        q1, n1 = dome_point(p, math.radians(th - VENT_DTH), math.radians(ph))
        q2, n2 = dome_point(p, math.radians(th + VENT_DTH), math.radians(ph))
        cuts.append(Manifold.batch_hull([cyl_along(VENT_R, 14, q1, n1, 20), cyl_along(VENT_R, 14, q2, n2, 20)]))
    return Manifold.batch_boolean(cuts, OpType.Add)


CHIN_SCREWS = [(-64, 19), (-55, 29)]


def chin_inner_point(p, y, z, sd=1):
    """下颌护板内表面上高度 y、前后 z 处的点和朝里的法线。"""
    q, n = HF.surf_point([sd, 0, 0], p['visor_in'] - p.get('chin_in', 0.0), origin=(0, y, z), field=FACE)
    return q, -n


# ------------------------------------------------------------------ 面罩驱动：平躺舵机 + 伞齿轮
def ear_drive_frame(p):
    """耳后舵机（右侧）：返回 dict。小齿轮 / 输出轴中心 (py, pz)，舵机机身盒子，舵机舱外框，齿轮 x 范围。
    舵机长边沿 z（输出轴在后端，离后端 servo_shaft_from_end），机身往前伸；宽 12.1 沿 y；高 28.5 沿 x，顶面在 top。"""
    ed = p['ear_drive']
    Y0, Z0 = p['pivot']
    a = math.radians(ed['phi']); rc = ed['R'] + ed['rp']
    py, pz = Y0 + rc * math.sin(a), Z0 + rc * math.cos(a)
    bw, bl, bh = p['servo_body']
    s0 = p['servo_shaft_from_end']
    body = (ed['top'] - bh, ed['top'], py - bw / 2, py + bw / 2, pz - s0, pz - s0 + bl)
    w, (er, ef) = ed['wall'], ed['end']
    x0, x1, y0, y1, z0, z1 = body
    pod = (x0 - 0.3 - w, x1 + 0.3 + w, y0 - 0.3 - w, y1 + 0.3 + w, z0 - 0.3 - er, z1 + 0.3 + ef)
    screws = [(py, z0 - 0.3 - er / 2), (py, z1 + 0.3 + ef / 2)]                 # 舵机舱盖板 2 颗 M2 自攻（拧进两端加厚的端壁）
    cover_screws = [(py, pz - 13.0), (py, pz + 13.0)]                           # 齿轮罩 2 颗 M2（拧进舱外端面）
    dr, da = p['detent']
    det = (Y0 + dr * math.sin(math.radians(da)), Z0 + dr * math.cos(math.radians(da)))
    return dict(py=py, pz=pz, body=body, pod=pod, gx=ed['gx'], screws=screws, cover_screws=cover_screws, det=det, rp=ed['rp'])


def ear_servo_pod(p):
    """耳后舵机舱（主壳的一部分，右侧）：盒子包住舵机，朝头那面敞开（舵机从壳里面装进去，盖板 2 颗 M2）；
    外端面开舵盘孔，小齿轮在外面；前端一个凸台装卡点柱塞。返回 (加, 减)。"""
    f = ear_drive_frame(p)
    x0, x1, y0, y1, z0, z1 = f['body']
    X0, X1, Y0_, Y1, Z0_, Z1 = f['pod']
    add = round_box(X0, X1, Y0_, Y1, Z0_, Z1, 3.0)
    yd, zd = f['det']
    add = add + Manifold.hull(x_cyl(4.6, X1 - 92.0, (X1 + 92.0) / 2, yd, zd, 48) + box(92.0, X1, yd - 4.6, yd + 4.6, Z1 - 4.0, Z1 - 0.5))
    cut = box(x0 - 0.3, x1 + 0.3, y0 - 0.3, y1 + 0.3, z0 - 0.3, z1 + 0.3)                     # 舵机仓
    cut = cut + box(x0 - 40.0, x0 - 0.29, y0 - 0.3, y1 + 0.3, z0 - 0.3, z1 + 0.3)            # 朝头那面敞开（穿过壳壁）
    hr, ht = p['horn']
    cut = cut + x_cyl(hr + 0.7, 10.0, x1 + 4.0, f['py'], f['pz'], 64)                         # 舵盘孔（舵盘在舱外端壁里转）
    for (yy, zz) in f['screws']:
        cut = cut + x_cyl(M2_SELF, 7.0, X0 + 3.5 - 0.01, yy, zz, 16)                        # 盖板螺丝底孔，深 7
    for (yy, zz) in f['cover_screws']:
        cut = cut + x_cyl(M2_SELF, 6.0, X1 - 3.0 + 0.01, yy, zz, 16)                         # 齿轮罩螺丝底孔，深 6
    # 卡点：M4 热熔螺母 + 柱塞螺纹孔，从舱外端面往里
    cut = cut + x_cyl(2.8, 7.0, X1 - 3.0, yd, zd, 24) + x_cyl(2.1, 4.0, X1, yd, zd, 24)
    cut = cut + Manifold.cylinder(0.8, 2.1, 2.9, 24).rotate([0, 90, 0]).translate([X1 - 0.5, yd, zd])
    return add, cut


def ear_drive_cut(p, add=False):
    """两侧耳后舵机舱（左右镜像）。add=True：舱体；否则：舱内腔、孔，再加上盖板外面让开 0.3。主壳最后一步才加 / 减，后面加的料不会填进舱里。"""
    a, c = ear_servo_pod(p)
    if add:
        return a + a.mirror([1, 0, 0])
    c = c + c.mirror([1, 0, 0])
    for sd in (-1, 1):
        dr = build_servo_door(p, sd)
        c = c + Manifold.batch_boolean([dr.translate(list(0.3 * np.array(v_))) for v_ in ((0, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))], OpType.Add)
        X0, X1, Y0_, Y1, Z0_, Z1 = ear_drive_frame(p)['pod']
        ch = box(X0 - 16.0, X0 + 0.01, Y0_ - 0.3, Y1 + 0.3, Z0_ - 0.3, Z1 + 0.3)          # 盖板和舵机从头那边装进来的通道
        c = c + (ch if sd > 0 else ch.mirror([1, 0, 0]))
    return c


def build_servo_door(p, sd):
    """耳后舵机舱盖板（朝头那面）：2 mm 平板，2 颗 M2 × 8 自攻拧进舱两端的端壁；下沿留舵机出线口。外面贴泡棉。"""
    f = ear_drive_frame(p)
    x0, x1, y0, y1, z0, z1 = f['body']
    X0, X1, Y0_, Y1, Z0_, Z1 = f['pod']
    d = round_box(X0 - 2.4, X0, Y0_, Y1, Z0_, Z1, 0.9)
    d = d - box(X0 - 3.0, X0 + 1.0, Y0_ - 1.0, y0 + 3.0, z0 + 6.0, z0 + 12.0)                # 出线口（下沿开口，舵机线从机身下沿出来）
    for (yy, zz) in f['screws']:
        d = d - x_cyl(M2_CLEAR, 10, X0 - 1.0, yy, zz, 16)
    return d if sd > 0 else d.mirror([1, 0, 0])


def flat_door(p, d, cx0, w):
    """平板盖板：只留壳内表面以内的部分，再取外侧那面（离壳近）的截面整块按 w 拉伸，边是直边（斜交的弯面会削出 0 厚的楔）。"""
    d = d ^ HF.offset_solid(p['shell_out'] - w - 0.3)
    xo_ = cx0 - 0.05
    Tm = np.array([[0, 1, 0, 0], [0, 0, 1, 0], [1, 0, 0, 0]], float)
    Ti = np.array([[0, 0, 1, 0], [1, 0, 0, 0], [0, 1, 0, 0]], float)
    cs = d.transform(Tm).slice(xo_)
    return Manifold.extrude(cs, w).translate([0, 0, cx0 - w]).transform(Ti)


# ------------------------------------------------------------------ 下颌护杠 + 耳部模块
def build_chin_core(p):
    """一体下颌（主壳的一部分）：护板 + 正面格栅 + 下巴带挂环 + 面罩片闭合挡边。没有侧舱、没有连接耳凸台。"""
    w = p['wall']
    c = chin_body(p)
    inner = HF.offset_solid(p['visor_in'] - p['chin_in'], field=FACE)
    flush = bool(p.get('mecha', {}).get('flush'))
    if not flush:
        c = c - chin_grille(p)
    else:                                               # 正面中间不开孔，两颊各 3 条斜进气槽
        c = c - chin_slots(p)
    c = c - inner
    if p['strap'].get('on') != 'shell':
        for sd in (-1, 1):
            c = c + strap_loop(p, sd)
    g, t = p['shield_t']
    d0 = p['visor_in'] + w + g
    y1 = p['chin_y2'][1]
    if flush:                                           # 护杠上沿本身和面罩片平齐，就是闭合挡边
        return c
    lip = (HF.offset_solid(d0 + t + 0.8, field=FACE) - HF.offset_solid(p['visor_in'] + w - 0.2, field=FACE)) ^ box(-300, 300, y1 - 3.0, y1 - 0.6, p['chin_back_z'] + 30, 300)
    return c + lip


STRAP_FRONT = dict(at=(-44.0, 30.0), junction=(-70.0, 5.0), width=16.0, depth=6.5)   # Y 形下巴带的前带：挂点（y, z，耳前角撑里面的 M3 热熔螺母，
# 从壳里面用 M3 × 6 盘头 + 垫片压住带头的鸡眼）、前带和主带在耳垂下前方会合的分带扣（y, z）、带宽、螺母孔深。没有前带时头盔能绕耳后挂点往后翻 34°（拆了护杠 54°）


def strap_front_point(p, sd=1):
    """前带挂点：主壳内表面（头外 shell_out - wall）上 STRAP_FRONT['at'] 处的点和朝外法线。"""
    y, z = STRAP_FRONT['at']
    q, n = HF.surf_point([sd, 0, 0], p['shell_out'] - p['wall'], origin=(0, y, z), field='Dc')
    if p.get('mecha', {}).get('facets'):                # 折面壳：内表面在平面板上——只有板比光滑壳面更靠里时才用板（否则光滑壳内表面到板之间是实的）
        N, C = facet_planes(p)
        k = int(np.argmax(q @ N.T - (C - p['wall'])))
        if q @ N[k] - (C[k] - p['wall']) > 0:
            n = N[k]
            q = q - n * (q @ n - (C[k] - p['wall']))
    return q, n


STRAP_SLOT = dict(half_w=14.0, half_s=13.0, pad=4.0, slot=(11.0, 1.6), slot_s=6.5)   # 穿带座：半宽、沿带子方向半长、凸出壳面；槽半宽、半高；两条槽离中心


def strap_anchor_shell(p, sd):
    """耳后下沿的穿带座：壳外面一块 4 mm 高的凸台，开两条 22 × 3.2 的槽；带子从壳里面穿出下面那条槽、
    绕过两槽之间 10 mm 宽、6 mm 厚的横梁（凸台 + 壳）、从上面那条槽穿回来缝死。壳里面是平的，不往头那边凸。返回 (加, 减)。"""
    A, n, sv, b, _ = strap_frame(p, sd)
    ss = STRAP_SLOT
    M = np.column_stack([b, sv, n])
    T = np.hstack([M, A.reshape(3, 1)])
    hw, hs, pad = ss['half_w'], ss['half_s'], ss['pad']
    add = round_box(-hw, hw, -hs, hs, -p['wall'] - 5.0, pad, 2.0).transform(T) - shell_inner(p)
    cut = None
    for sg in (-1, 1):
        c_ = round_box(-ss['slot'][0], ss['slot'][0], sg * ss['slot_s'] - ss['slot'][1], sg * ss['slot_s'] + ss['slot'][1], -12.0, pad + 3.0, 1.2).transform(T)
        cut = c_ if cut is None else cut + c_
    return add, cut


def side_pillars(p):
    """耳前侧柱：下颌一体以后，下巴带的拉力从下颌经耳座前面那条 2 mm 的窄壳传到上半个主壳，
    有限元在耳座前上沿算出 62 MPa（150 N/侧）。沿面部开口后沿、耳座前沿，从下颌过渡壁一直到舵机托架，内表面往里加厚。"""
    w, so = p['wall'], p['shell_out']
    d_in = p['pillar'][0]
    out = Manifold()
    if d_in > 0:
        band = HF.offset_solid(so - w + 0.3) - HF.offset_solid(so - w - d_in)
        zone = Manifold.batch_boolean([box(sd * 300 if sd < 0 else 55, 300 if sd > 0 else -55, -48.0, 36.0, p['pillar'][1], p['pillar'][2]) for sd in (-1, 1)], OpType.Add)
        out = band ^ zone
    # 耳座一圈加强环：有限元里应力沿耳座和壳的接缝一圈集中（前下、后上两处），壳内表面在耳座外圈外面 0–8 mm 那一圈往里加厚
    ro = p['ring_out_r']
    t_r = p['pillar'][3]
    ann_band = HF.offset_solid(so - w + 0.3) - HF.offset_solid(so - w - t_r)
    ann = Manifold.batch_boolean([x_cyl(ro + 8.0, 60, sd * 90, 0, p['slot_z'], 128) - x_cyl(ro - 4.0, 62, sd * 90, 0, p['slot_z'], 128) for sd in (-1, 1)], OpType.Add)
    if t_r > 0:
        out = out + (ann_band ^ ann)
    # 耳座下面的下沿加强带（壳外面，4 mm 高）：耳座开孔下沿离壳下沿只有 4–6 mm，下巴带的力沿下沿从耳后穿带座传到耳前，
    # 有限元在这条窄条上算出 27–32 MPa（150 N/侧）。在壳外面贴一条加强带（不往头那边凸，不影响戴上）
    rb = p['rim_band']
    rim = (shell_solid(p, rb[0]) - shell_solid(p, -0.3)) ^ Manifold.batch_boolean(
        [box(55 if sd > 0 else -300, 300 if sd > 0 else -55, -48.8, -48.8 + rb[1], rb[2], rb[3]) for sd in (-1, 1)], OpType.Add)   # 下沿往上 1.2 起（不往下伸出壳的下沿：戴上时头要从下沿钻过去）
    return out + rim


def chin_bridge(p):
    """下颌和主壳下沿之间的过渡壁（两侧耳前，z 从下颌后沿到面部开口）：两层等距面（主壳 Dc、下颌 Dh）各取靠外的，
    中间整块实心连上。"""
    w, so, vi, ci = p['wall'], p['shell_out'], p['visor_in'], p['chin_in']
    outer = HF.offset_solid(vi + w, field=FACE) + HF.offset_solid(so)
    inner = HF.offset_solid(vi - ci, field=FACE) + HF.offset_solid(so - w)
    zb = p['chin_back_z'] + 1.0
    zone = box(-300, 300, -57.0, -44.0, zb, 52.0)
    return (outer - inner) ^ zone


EAR = dict(
    cav=((85.5, 97.0), (-73.5, -50.5), (14.0, 36.0)),      # 主板舱内腔 x / y / z
    body=((83.5, 99.0), (-79.0, -46.0), (10.0, 38.5)),     # 舱体外形（后壁 4 mm，开 USB-C 口）（外侧面 x 99 是舱盖贴合面；前沿 z 38.5 在镜头后面、面罩片下角后面）
    lens=(102.0, -58.0, 39.0), toe=10.0, pitch=17.0,       # 镜头下移 15、往下俯 15°
                                                           # # 镜头前表面中心、往外偏的角度：在面罩片外侧（x > 96）、后面（z < 40），离耳座轴线 ≥ 46.5（不进耳座）
    lens_box=(9.6, 7.5), lens_hole=4.3,                    # 镜头模组腔（OV2640 板 8.5 方 + 余量）的边长、深；镜头孔半径
    screws=[(-76.5, 36.0), (-53.0, 13.5)],                 # 舱盖 2 颗螺丝（y, z），对角
    cover_y1=-49.5,                                        # 舱盖上沿（再往上是镜头舱的斜面）
    usb=((90.5, 97.0), (-71.0, -58.6)),                    # USB-C 开口 x / y（舱后壁，插头从耳朵后下方水平插进来；板子贴舱底放，口子离舱顶角远一点）
    cable=(-52.0, 21.0),                                   # 舱内侧壁过线孔（出来就是主壳下沿里面，沿内衬下面走到后脑电子舱）
)
DOCK = dict(                                               # 护杠插座：耳部模块往下接一块实心座子（和下颌底边一样低），内侧面开一道前面敞口的导槽
    y0=-88.0, xo=101.0, gap=0.4,                           # 座子底（比护杠底边高 5 mm：侧弯头时不顶肩）、外侧面（和舱盖外表面平）、和舱盖之间的缝
    rail_y=(-85.5, -78.5), rail_x1=86.2, rail_z0=14.5,     # 护杠导轨：y 范围、外侧面、后端
    groove_x1=86.5, clr=0.3, z_stop=14.2,                  # 导槽：槽底、每边间隙、后端（导轨顶到这里 = 装到位）
    screw=(-82.0, 26.5),                                   # 手拧螺丝（M3 × 20 滚花，从座子外侧面拧进导轨里的热熔螺母）
    neck=True,                                             # 耳部模块顶面一直长到耳座外圈：下巴带的力经护杠 → 插座 → 模块传到主壳
    gusset=(70.0, -48.5, 16.0, 39.5),                      # 耳前角撑：x 起点、下沿 y（离护杠上沿的圆边 ≥ 0.5）、z 范围
    doubler=None,                                          # 护杠两侧上沿往里加厚
    pocket=(88.5, -80.5, 13.0, 40.0),                      # 插座外半截从下面掏空（x 起点、顶 y、z 范围；朝下敞口出粉），省约 2 g / 侧
    trim=83.1,                                             # 护杠在耳部模块后面的部分切到这里（离模块内侧面 0.4）
    z1=43.0, y_front=-75.0,                                # 插座下半截往前多伸到 z 43（导槽口前面多 4.5 mm 料：往上推护杠时槽口上角 16.7 MPa）
)


def _lens_frame(p):
    L = np.array(EAR['lens'], float)
    t = math.radians(EAR['toe']); q = math.radians(EAR.get('pitch', 0.0))   # 镜头往下俯 pitch°
    a = np.array([math.sin(t) * math.cos(q), -math.sin(q), math.cos(t) * math.cos(q)])
    return L, a


def ear_pod(p, sd, camera):
    """耳部模块（右侧建模，左侧镜像）：耳座正下方的主板舱 + 耳座前下方的镜头舱（右）/ 盲舱（左），外形一样。返回 (加, 减)。
    镜头在耳座外圈前下方 45°、离耳座轴线 53 mm，往外偏 10°：不进眼睛 105° 的余光，画面不被面罩片、下颌、头挡。"""
    (cx0, cx1), (cy0, cy1), (cz0, cz1) = EAR['cav']
    (bx0, bx1), (by0, by1), (bz0, bz1) = EAR['body']
    L, a = _lens_frame(p)
    lb, ld = EAR['lens_box']
    ang = EAR['toe']
    def lens_box(half, d0, d1):
        bx_ = box(-half, half, -half, half, d0, d1).rotate([EAR.get('pitch', 0.0), 0, 0]).rotate([0, ang, 0])
        return bx_.translate(list(L))
    body = rx_rect(bx0, bx1, by0, by1, bz0, bz1, 3.0)                    # 外侧面（贴舱盖）是平面，不倒圆（倒圆的棱和舱口一切会削出 0 厚的边）
    chamber_out = lens_box(lb / 2 + 2.0, -ld - 2.0 - 1.5, 0.0)
    add = Manifold.batch_hull([body, chamber_out])
    if p.get('chin_detach') and DOCK.get('neck'):
        add = add + (rx_rect(bx0, bx1, by1 - 3.0, by1 + 24.0, bz0, bz1, 3.0) - shell_inner(p))
        # 耳前角撑：主壳下沿在耳部模块前面那一小段（x 75–83、面部开口后角）和模块之间填实。护杠受力经插座 → 模块 → 主壳，
        # 有限元在这个角上算出 42 MPa（抬护杠 60 N）
        gs = DOCK['gusset']
        add = add + (rx_rect(gs[0], bx0 + 1.0, gs[1], by1 + 6.0, gs[2], gs[3], 2.0) - shell_inner(p))
        q, n = strap_front_point(p, 1)                                                      # Y 形下巴带前带的 M3 热熔螺母（角撑里，从壳里面拧）
        sf = STRAP_FRONT['depth']
        fr_cut = cyl_along(M3_INSERT, sf + 1.0, q + n * (sf / 2 - 0.5), n, 24) + cyl_along(M3_INSERT + 0.6, 0.62, q + n * 0.3, n, 24, r2=M3_INSERT)   # 孔口倒角
    # 不进耳座里面（耳座外圈半径 46，里面有徽章座、磁铁、卡槽）
    ro = p['ring_out_r']
    add = add - x_cyl(ro - 1.5, 40, p['ring_x'], 0, p['slot_z'], 128)
    add = add - box(bx1, bx1 + 30.0, by0 - 1.0, EAR['cover_y1'] + 0.3, bz0 - 1.0, bz1 + 1.0)   # 舱盖那一层及其外面全部
    cut = box(cx0, cx1 + 0.01, cy0, cy1, cz0, cz1) + box(cx1, bx1 + 1.0, cy0, cy1, cz0, cz1)          # 主板舱（朝外开口，盖舱盖）
    if p.get('chin_detach') and DOCK.get('neck'):
        cut = cut + fr_cut
    cut = cut + lens_box(lb / 2, -ld - 1.5, -1.5)                                                       # 镜头模组腔（前壁 1.5 mm）
    cut = cut + box(91.0, 100.0, -51.0, -42.0, 26.0, 37.0)                                             # 排线通道（镜头 → 主板舱）
    if camera:
        cut = cut + Manifold.cylinder(6.0, EAR['lens_hole'], EAR['lens_hole'], 32).translate([0, 0, -3.0]).rotate([EAR.get('pitch', 0.0), 0, 0]).rotate([0, ang, 0]).translate(list(L))
        cut = cut + Manifold.cylinder(0.8, EAR['lens_hole'], EAR['lens_hole'] + 0.8, 32).translate([0, 0, -0.79]).rotate([EAR.get('pitch', 0.0), 0, 0]).rotate([0, ang, 0]).translate(list(L))   # 孔口倒角
    (ux0, ux1), (uy0, uy1) = EAR['usb']
    cut = cut + Manifold.batch_hull([cyl_along(1.2, cz0 - bz0 + 2.5, (x_, y_, (bz0 - 2.0 + cz0) / 2), (0, 0, 1), 16) for x_ in (ux0 + 1.2, ux1 - 1.2) for y_ in (uy0 + 1.2, uy1 - 1.2)])   # USB-C（插头外壳 12.4 × 6.6），舱后壁
    if p.get('chin_detach'):
        da, dc = chin_dock(p)
        add, cut = add + da, cut + dc
    yy, zz = EAR['cable']
    if p.get('chin_detach'):                                                                            # 过线孔 Ø6 从舱里斜着往上穿到主壳里面（舱内侧壁正对着护杠）
        cut = cut + cyl_along(3.0, 26.0, ((cx0 + 2.0 + 74.0) / 2, (yy + yy + 14.0) / 2, zz), (-1.0, 14.0 / (cx0 + 2.0 - 74.0), 0.0), 24)
    else:
        cut = cut + x_cyl(3.0, 12.0, bx0 - 1.0, yy, zz, 24)                                            # 过线孔 Ø6 穿过舱内壁和下颌壁
    for (sy, sz) in EAR['screws']:
        if camera:
            cut = cut + x_cyl(M2_SELF, 8.0, bx1 - 4.0, sy, sz, 16)                                         # M2 × 8 自攻（孔深 8：别钻到护杠导槽）
        else:
            cut = cut + x_cyl(p['plugin']['insert'][0] / 2, 2 * p['plugin']['insert'][1], bx1, sy, sz, 24)   # M2 热熔螺母（左舱常拆装）
    if sd < 0:
        add, cut = add.mirror([1, 0, 0]), cut.mirror([1, 0, 0])
    return add, cut


def chin_dock(p):
    """护杠插座：耳部模块往下接到 y -92 的实心座子；外侧面和舱盖外表面平（舱盖下沿留 0.4 缝）。
    内侧面开一道导槽（前面敞口、后端封死当限位），护杠的导轨从前往后插进来；外侧面一颗 M3 手拧螺丝穿过座子拧进导轨。返回 (加, 减)。"""
    (bx0, bx1), (by0, by1), (bz0, bz1) = EAR['body']
    d = DOCK
    add = rx_rect(bx0, bx1, d['y0'], by0 + 3.0, bz0, bz1, 3.0) + \
        (rx_rect(bx1 - 1.0, d['xo'], d['y0'], by0 + 3.0, bz0, bz1, 3.0) ^ box(bx1 - 1.5, d['xo'] + 1, d['y0'] - 1, by0 - d['gap'], bz0 - 1, bz1 + 1))
    (ry0, ry1), c = d['rail_y'], d['clr']
    z1 = d['z1']
    add = add + rx_rect(bx0, d['xo'], d['y0'], by0 - d['gap'], bz0, z1, 3.0) + rx_rect(bx0, bx1 - 2.0, d['y0'], d['y_front'], bz0, z1, 3.0)
    cut = box(bx0 - 1.0, d['groove_x1'], ry0 - c, ry1 + c, d['z_stop'], z1 + 1.0)
    if d.get('pocket'):
        px, py_, pz0, pz1 = d['pocket']
        cut = cut + rx_rect(px, bx1, d['y0'] - 3.0, py_, pz0, pz1, 2.0)
    cut = cut + Manifold.batch_hull([box(bx0 - 1.0, d['groove_x1'], ry0 - c, ry1 + c, z1 - 1.5, z1 - 1.49),
                                     box(bx0 - 1.0, d['groove_x1'] + 0.8, ry0 - c - 1.2, ry1 + c + 1.2, z1 + 0.01, z1 + 1.0)])   # 槽口倒角 1.2 × 1.5（好插，槽口棱不被导轨顶出应力尖）
    sy, sz = d['screw']
    cut = cut + x_cyl(1.75, d['xo'] - d['groove_x1'] + 2.0, (d['xo'] + d['groove_x1']) / 2, sy, sz, 24)
    cut = cut + Manifold.cylinder(0.8, 1.75, 2.55, 24).rotate([0, 90, 0]).translate([d['xo'] - 0.79, sy, sz])   # 孔口倒角
    return add, cut


def build_chin_bar(p):
    """可拆护杠：一体下颌那一圈（护板 + 格栅 + 面罩片闭合挡边）单独成件。两侧在耳部模块后面那段切掉（护杠从前往后插，
    不能有东西从后面挡住），下沿两侧各一条导轨（从护板外表面伸出、插进插座导槽），导轨里埋 M3 热熔螺母。"""
    vi, ci = p['visor_in'], p['chin_in']
    d = DOCK
    c = build_chin_core(p)
    inner = HF.offset_solid(vi - ci, field=FACE)
    (bx0, bx1), (by0, by1), (bz0, bz1) = EAR['body']
    if d.get('doubler'):
        t_, yb, zf = d['doubler']
        y1 = p['chin_y2'][1]
        dbl = (HF.offset_solid(vi - ci + 0.3, field=FACE) - HF.offset_solid(vi - ci - t_, field=FACE)) ^ \
            (box(40, 300, yb, y1 - 1.0, p["chin_back_z"], zf) + box(-300, -40, yb, y1 - 1.0, p["chin_back_z"], zf))   # 上边离主壳下沿 ≥ 0.4
        c = c + dbl
    sy, sz = d['screw']
    ry0, ry1 = d['rail_y']
    for sd in (-1, 1):
        trim = box(d['trim'], 300, -200, by1 + 6.0, -300, bz1 + d['gap']) + box(d['trim'], 300, -200, d['y_front'] + d['gap'], -300, d['z1'] + d['gap'])
        trim = trim + box(76.0, 300, -60.0, 0, -300, bz1 + d['gap'])      # 耳部模块旁边那段护杠上沿（被切剩一条薄边，又不受力）整段去掉
        rail = box(40.0, d['rail_x1'], ry0, ry1, d['rail_z0'], d['z1'] + 1.5) - inner
        rail = rail - x_cyl(M3_INSERT, 2 * 6.5, d['rail_x1'], sy, sz, 24) - Manifold.cylinder(0.6, M3_INSERT, M3_INSERT + 0.6, 24).rotate([0, -90, 0]).translate([d['rail_x1'] + 0.01, sy, sz])
        if sd < 0:
            trim, rail = trim.mirror([1, 0, 0]), rail.mirror([1, 0, 0])
        c = c - trim + rail
    # 后下角斜切（z 26 → 14 往上收 6 mm）：侧弯头 35° 时这个角离肩最近
    c = c - Manifold.hull_points([(x_, y_, z_) for x_ in (-300.0, 300.0) for z_, y_ in ((0.0, -100.0), (26.0, -100.0), (26.0, -92.5), (0.0, -79.5))])
    return c


def build_ear_cover(p, sd, kind):
    """耳部模块舱盖（贴在舱体外侧面 x 99）：kind = 'camera'（右，3 道散热缝）/ 'blank'（左，默认盲盖）/ 'plugin'（左，选配插件底板：
    正面 4 个凸台埋 M2 热熔螺母、中间过线口）。外沿倒 0.6。厚 2.0（不跟着壳壁减薄：外沿倒角和螺丝沉头要留够 2 道线）。"""
    w = max(p['wall'], 2.0)
    (bx0, bx1), (by0, by1), (bz0, bz1) = EAR['body']
    by1 = EAR['cover_y1']
    c = Manifold.batch_hull([rx_rect(bx1, bx1 + w - 0.6, by0, by1, bz0, bz1, 3.0), rx_rect(bx1, bx1 + w, by0 + 0.6, by1 - 0.6, bz0 + 0.6, bz1 - 0.6, 2.4)])
    for (sy, sz) in EAR['screws']:
        c = c - x_cyl(M2_CLEAR, 10, bx1, sy, sz, 16)
        c = c - x_cyl(2.0, 1.0, bx1 + w - 0.5 + 0.01, sy, sz, 24)                       # 螺丝头沉 0.5（M2 盘头 Ø3.8）
    cy_, cz_ = (EAR['cav'][1][0] + EAR['cav'][1][1]) / 2, (EAR['cav'][2][0] + EAR['cav'][2][1]) / 2
    if kind == 'camera':
        for dz in (-5.0, 0.0, 5.0):                                                       # 散热缝（ESP32S3 拍摄时发热）
            c = c - rx_rect(bx1 - 1, bx1 + w + 1, cy_ - 7.0, cy_ + 7.0, cz_ + dz - 0.9, cz_ + dz + 0.9, 0.85)
    if kind == 'plugin':
        pg = p['plugin']
        bd, bh = pg['boss']
        di, li = pg['insert']
        for s1 in (-1, 1):
            for s2 in (-1, 1):
                yy, zz = cy_ + s1 * pg['pattern'][1] / 2, cz_ + s2 * pg['pattern'][0] / 2
                c = c + x_cyl(bd / 2, bh, bx1 + w + bh / 2 - 0.01, yy, zz, 32) - x_cyl(di / 2, 2 * li, bx1 + w + bh, yy, zz, 24)
        cw, ch = pg['cable']
        c = c - rx_rect(bx1 - 1, bx1 + w + 1, cy_ - cw / 2, cy_ + cw / 2, cz_ - ch / 2, cz_ + ch / 2, 1.0)
    return c if sd > 0 else c.mirror([1, 0, 0])


def build_all(p=P):
    parts = {
        'shell': build_shell(p),
        'pod_cover': build_pod_cover(p),
        'bezel_l': build_bezel(p, -1),
        'bezel_r': build_bezel(p, 1),
        'bezel_rear': build_bezel(p, 1).transform(rear_T(p)),
        'servo_door_l': build_servo_door(p, -1),
        'servo_door_r': build_servo_door(p, 1),
        'ear_cover_r': build_ear_cover(p, 1, 'blank'),
        'ear_cover_l': build_ear_cover(p, -1, 'blank'),
    }
    if p.get('chin_detach'):
        parts['chin_bar'] = build_chin_bar(p)
    for name, th, ph in BAYS:
        parts[f'bay_cover_{name}'] = exp_bay_cover(p, th, ph)
    return {k: clean(v, name=k) for k, v in parts.items()}


CLEAN_LOG = {}   # 每个零件导出前发现的问题：封闭空腔（MJF 会把粉封在里面）、被丢掉的碎片


def clean(m, min_cm3=0.05, name=None):
    comps = m.decompose()
    voids = [round(-b.volume(), 1) for b in comps if b.volume() < -1.0]
    dropped = [round(b.volume(), 1) for b in comps if 1.0 < b.volume() < min_cm3 * 1000]
    if name is not None:
        CLEAN_LOG[name] = dict(voids=voids, dropped=dropped, bodies=sum(1 for b in comps if b.volume() / 1000 >= min_cm3))
    keep = [b for b in comps if b.volume() / 1000 >= min_cm3]
    out = keep[0]
    for b in keep[1:]:
        out = out + b
    return out


def to_trimesh(m):
    mesh = m.to_mesh()
    return trimesh.Trimesh(vertices=np.asarray(mesh.vert_properties)[:, :3], faces=np.asarray(mesh.tri_verts), process=False)


