"""脱落模拟（类似 EN 1078 的前翻 / 后翻），Y 形下巴带。
下巴带两侧各两条腿：主带从耳后穿带座下来、前带从耳前角撑里的螺丝下来，在耳垂下前方的分带扣 J 会合，再兜到下巴底下的插扣。
假设分带扣 J 贴在下颌上不动、带子拉不长（允许 1 mm 伸长）。头盔绕任意一根平行 x 轴的线转（在 y–z 平面里扫一圈转动中心），
只要两条腿都不被拉长就算"转得动"；每 2° 算一次硬壳和头模（去耳）的重叠体积，第一次超过 200 mm³（硬壳实实在在压到头上，
不只是压内衬）或者有一条腿被拉长 1 mm，就是转到头了。所有转动中心里转得最多的那个角度就是这一侧最多能翻多少。
对照：只有耳后一条腿时，头盔能绕耳后挂点自由转。

    PYTHONPATH=. python3 check_rolloff.py      # → build/reports/check_rolloff.txt（不通过返回非 0）
"""
import os, sys, math, numpy as np, trimesh
from manifold3d import Manifold, Mesh, OpType
import helmet as H
import headform as HF

P = H.P
HERE = os.path.dirname(os.path.abspath(__file__))
STRETCH = 1.0          # 带子允许伸长（mm）
OVER = 200.0           # 硬壳压到头的重叠体积（mm³）


def load(n):
    t = trimesh.load(os.path.join(HERE, 'parts', n + '.stl'))
    return Manifold(Mesh(vert_properties=np.asarray(t.vertices, np.float32), tri_verts=np.asarray(t.faces, np.uint32)))


def rot2(pt, c, deg):
    """y–z 平面里绕 c 转 deg（和 H.rot_x_about 同号：正角让 +y 转向 +z = 头盔往前翻）。"""
    a = math.radians(deg)
    dy, dz = pt[0] - c[0], pt[1] - c[1]
    return np.array([c[0] + dy * math.cos(a) - dz * math.sin(a), c[1] + dy * math.sin(a) + dz * math.cos(a)])


def stop_angle(helm, head, c, sgn, legs, J, amax=60, step=2):
    for a in range(step, amax + 1, step):
        if legs is not None:
            st = max(np.linalg.norm(rot2(A, c, sgn * a) - J) - L for A, L in legs)
            if st > STRETCH:
                return a, '带子'
        if (H.rot_x_about(helm, sgn * a, c[0], c[1]) ^ head).volume() > OVER:
            return a, '压到头'
    return None, '没挡住'


def run():
    A, *_ = H.strap_frame(P, 1)
    Ar = np.array([A[1], A[2]], float)
    F = np.array(H.STRAP_FRONT['at'], float)
    J = np.array(H.STRAP_FRONT['junction'], float)
    legs = [(Ar, np.linalg.norm(Ar - J)), (F, np.linalg.norm(F - J))]
    py, pz = P['pivot']
    fixed0 = Manifold.batch_boolean([load(n) for n in ('shell', 'pod_cover', 'bezel_l', 'bezel_r', 'bezel_rear', 'ear_cover_r', 'ear_cover_l')], OpType.Add)
    bar = load('chin_bar') if os.path.exists(os.path.join(HERE, 'parts', 'chin_bar.stl')) else None
    vis = load('visor') + load('visor_shield')
    head = HF.head_solid(ears=False)
    centers = [J + np.array([dy, dz], float) for dy in range(-60, 61, 15) for dz in range(-60, 91, 15)] + [Ar.copy()]
    out, lines = {}, []
    states = [('面罩闭合、装护杠', 0, True), ('面罩打开、装护杠', -P['open_deg'], True), ('面罩打开、护杠拆下', -P['open_deg'], False)]
    for state, vang, with_bar in states:
        fixed = fixed0 + bar if (with_bar and bar is not None) else fixed0
        helm = fixed + H.rot_x_about(vis, vang, py, pz)
        for dname, sgn in (('往前翻（后脑抬起、脸朝下）', 1), ('往后翻（脸抬起）', -1)):
            ref, _ = stop_angle(helm, head, Ar, sgn, None, J)                 # 对照：只有耳后一条腿
            worst, wc, why = 0, None, ''
            for c in centers:
                a, r = stop_angle(helm, head, c, sgn, legs, J)
                a = 999 if a is None else a
                if a > worst:
                    worst, wc, why = a, c, r
            out[(state, dname)] = worst
            s_ = (f'  {state} {dname}：最多转 {worst}°（转动中心 y {wc[0]:.0f}、z {wc[1]:.0f}，被{why}挡住）；'
                  f'对照：只有耳后一条腿时绕耳后挂点转 {ref if ref is not None else ">60"}°')
            print(s_, flush=True)
            lines.append(s_)
    return out, lines, (Ar, F, J)


if __name__ == '__main__':
    r, lines, (Ar, F, J) = run()
    bad = [k for k, v in r.items() if v > 30]
    rep = [f'## 脱落模拟（Y 形下巴带：耳后挂点 y {Ar[0]:.0f} z {Ar[1]:.0f}、耳前挂点 y {F[0]:.0f} z {F[1]:.0f}、分带扣 y {J[0]:.0f} z {J[1]:.0f}；'
           f'扫 {9 * 11 + 1} 个转动中心，带子伸长 ≤ {STRETCH:.0f} mm，硬壳和头重叠 > {OVER:.0f} mm³ 算压到头）'] + lines + \
          ['## 关卡', f'  {"通过" if not bad else "不通过"}  前翻 / 后翻 30° 以内被挡住：最大 {max(r.values())}°（要求 ≤ 30°）',
           f'  共 1 项，不通过 {1 if bad else 0} 项']
    open(os.path.join(HERE, 'build/reports/check_rolloff.txt'), 'w', encoding='utf-8').write('\n'.join(rep) + '\n')
    print('\n'.join(rep))
    sys.exit(1 if bad else 0)
