"""把 parts/ 的零件、头顶炮塔和头模装配成可旋转网页预览：拖面罩开合角度、炮塔偏航 / 俯仰（或自动转一圈）、爆炸视图、隐藏零件。

    PYTHONPATH=. python3 preview.py [输出.html]      # 默认 build/preview.html
"""
import base64, glob, json, os, sys
import numpy as np, trimesh
import helmet as H

GEAR = ('visor_gear_l', 'visor_gear_r')
BEZEL = ('bezel_l', 'bezel_r', 'bezel_rear')
TURRET_PITCH = ('turret_head', 'turret_lens', 'turret_laser_ring', 'turret_emitter', 'turret_led', 'turret_beam')
MOVING = ('visor', 'visor_shield', 'servo_hub_l', 'servo_hub_r')
TURRET_LABEL = '头顶炮塔（底座插在头顶凹坑里、转台、传感头、滑环；详见 TURRET.md）'


def col(n):
    if n in GEAR: return '#3a3d42'
    if n.startswith('gear_cover'): return '#22252a'
    if n == 'turret_slip': return '#c8a24a'
    if n in ('turret_ring', 'turret_laser_ring', 'servo_hub_l', 'servo_hub_r'): return '#ff4d12'
    if n in ('turret_emitter', 'turret_beam'): return '#ff2020'
    if n == 'turret_led': return '#34e0ff'
    if n == 'turret_lens': return '#050608'
    if n in ('turret_base', 'turret_stage'): return '#9aa0a8'
    if n == 'option_well_plug': return '#9aa0a8'
    if n.startswith('turret_'): return '#2c2f34'
    if n in BEZEL: return '#1b1d20'                 # 徽章面圈深色（一圈细橙线喷涂时做）
    if n == 'visor': return '#0b0c0e'
    if n == 'visor_shield': return '#06070a'
    if n in ('head', 'torso'): return '#d9b59c'
    if n in ('shell', 'pod_cover'): return '#9aa0a8'   # 哑光浅灰（电子舱外罩浅色也是散热要求，见 check_physics）
    if n == 'chin_bar': return '#08090b'                # 高光黑护杠，和深烟色面罩片连成一块黑玻璃
    return '#22252a'


NAMES = {         'turret_base': '炮塔底座柱（磁吸 + 定位销 + 7 针弹簧针；里面是偏航舵机 STS3032，360° 连续转；顶上围边里是滑环）',
         'turret_stage': '转台 + 叉架（毂里打滑离合；左臂俯仰舵机；右臂计算舱：XIAO ESP32S3 Sense + IMU + 振动马达）',
         'turret_head': '传感头（摄像头 + 激光点）', 'turret_lens': '摄像头镜头', 'turret_laser_ring': '激光口圈', 'turret_emitter': '激光出口',
         'turret_led': '状态灯（激光通电时亮）', 'turret_ring': 'PTFE 滑动圈（转台压在上面转）',
         'turret_slip': '滑环：台面上 4 圈黄铜环（5 V / 地 / 串口 / 激光使能），转台底下簧片刷压在上面', 'turret_beam': '激光示意（不是实体）',
         'shell': '主壳（一体，含耳部模块、耳后舵机舱、护杠插座、头顶炮塔凹坑、块面落位皮）', 'chin_bar': '可拆下颌护杠',
         'visor': '面罩眉带 + 侧框（同心翻盖，绕耳环转）', 'visor_shield': '透明面罩片 + 侧窗（2 mm 烟色 PETG 热压）',
         'servo_hub_l': '面罩转环（套在耳环外，外圈齿）', 'servo_hub_r': '面罩转环（套在耳环外，外圈齿）',
         'visor_gear_l': '舵机小齿轮（直接带转环）', 'visor_gear_r': '舵机小齿轮（直接带转环）',
         'gear_cover_l': '齿轮罩', 'gear_cover_r': '齿轮罩',
         'pod_cover': '后脑电子舱外罩', 'bezel_l': '耳侧徽章面圈', 'bezel_r': '耳侧徽章面圈', 'bezel_rear': '后徽章面圈',
         'servo_door_l': '耳后舵机舱盖板', 'servo_door_r': '耳后舵机舱盖板', 'ear_cover_r': '右耳插件舱盖', 'ear_cover_l': '左耳插件舱盖',
         'bay_cover_top_back_l': '扩展位盖', 'bay_cover_top_back_r': '扩展位盖', 'head': '头模（开源，成年男性中码）', 'torso': '肩颈'}

files = [(os.path.basename(f)[:-4], f) for f in sorted(glob.glob('parts/*.stl'))]
files = [(n, f) for (n, f) in files if not n.startswith(('tool_', 'option_'))] + [('option_well_plug', 'parts/option_well_plug.stl')]
files += [('turret_' + os.path.basename(f)[:-4], f) for f in sorted(glob.glob('parts/turret/*.stl'))]
files += [('head', 'head/head_preview.stl'), ('torso', 'head/torso.stl')]
parts = []
for n, f in files:
    m = trimesh.load(f)
    if len(m.faces) > 120000:
        m = m.simplify_quadric_decimation(face_count=120000)
    m = trimesh.graph.smooth_shade(m, angle=0.55)
    lab = TURRET_LABEL if n.startswith('turret_') and n != 'turret_beam' else ('头顶凹坑堵头（不装炮塔时用）' if n == 'option_well_plug' else NAMES.get(n, n))
    parts.append(dict(hidden=(n == 'option_well_plug'), gear=n.startswith('visor_gear'), tur=('pitch' if n in TURRET_PITCH else 'yaw' if n == 'turret_stage' else ''), name=n, label=lab,
                      color=col(n), moving=n in MOVING,
                      v=base64.b64encode(m.vertices.astype(np.float32).tobytes()).decode(),
                      i=base64.b64encode(m.faces.astype(np.uint32).tobytes()).decode()))
tpl = open('tools/preview_template.html', encoding='utf-8').read()
C, hc, _ = np.load('parts/turret/frame.npy')
_f = H.ear_drive_frame(H.P)
cfg = dict(pivot=H.P['pivot'], open=H.P['open_deg'], C=[float(x) for x in C], hy=float(hc[1]), gear=[_f['py'], _f['pz']], ratio=H.P['visor_ratio'])
out = tpl.replace('/*PARTS*/[]', json.dumps(parts)).replace('/*CFG*/{}', json.dumps(cfg)).replace('/*THREEJS*/', open('tools/three.min.js', encoding='utf-8').read())
dst = sys.argv[1] if len(sys.argv) > 1 else 'build/preview.html'
os.makedirs(os.path.dirname(dst) or '.', exist_ok=True)
open(dst, 'w', encoding='utf-8').write(out)
print('ok', len(parts), 'parts →', dst)
