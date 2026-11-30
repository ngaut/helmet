"""第一步：参数化主体（主壳、耳部模块、护杠、电子舱外罩、舵机门、扩展位盖……）导出到 build/base/。
面罩、主壳额头 / 头顶前半、护杠上沿在第二步 build.py 里改；一般直接跑 build.py（没有 build/base/ 会先跑这一步）。"""
import glob, json, os, time
import helmet as H
t = time.time()
OUT = 'build/base'
os.makedirs(OUT, exist_ok=True)
for f in glob.glob(f'{OUT}/*.stl'):
    os.remove(f)
parts = H.build_all(H.P)
for k, v in parts.items():
    H.to_trimesh(v).export(f'{OUT}/{k}.stl')
    print(k, round(v.volume() / 1000 * (1.27 if k == 'visor_shield' else 1.01), 1), 'g', [round(x) for x in v.bounding_box()], H.CLEAN_LOG.get(k), flush=True)
H.to_trimesh(H.clean(H.build_ear_cover(H.P, -1, 'plugin'))).export(f'{OUT}/option_plugin_cover_l.stl')
json.dump(H.CLEAN_LOG, open(f'{OUT}/clean_log.json', 'w'), default=str)
print('time', round(time.time() - t))
