#!/bin/bash
# 从头构建全部零件、跑全部校验。报告在 build/reports/，汇总在 build/reports/summary.txt。
# 用法：bash run_checks.sh            # 构建 + 全部校验（有限元那几个要一个多小时）
#       bash run_checks.sh --no-fe    # 跳过有限元
cd "$(dirname "$0")"; export PYTHONPATH=.
mkdir -p build/reports; S=build/reports/summary.txt; : > $S
python3 build.py   > build/reports/build.txt  2>&1 || { echo "build.py 失败" | tee -a $S; exit 1; }
python3 turret.py  > build/reports/turret.txt 2>&1 || { echo "turret.py 失败" | tee -a $S; exit 1; }
CHECKS="check_assembly check_physics check_hardware check_rolloff check_mfg"
[ "$1" != "--no-fe" ] && CHECKS="$CHECKS fe_visor fe_chin fe_panels"
for c in $CHECKS; do
  python3 $c.py > build/reports/$c.log 2>&1
  echo "$c: $(grep -h '共 .* 项' build/reports/$c.log | tail -1)" | tee -a $S
done
for c in check_turret turret_physics wear_sim wear_rom eye_view; do
  python3 $c.py > build/reports/$c.txt 2>&1 && echo "$c: 完成" | tee -a $S || echo "$c: 出错" | tee -a $S
done
python3 eye_view_plot.py && python3 preview.py build/preview.html >> $S && python3 sim_model.py >> $S   # the simulator's helmet
