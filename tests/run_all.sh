#!/bin/bash
# Every test suite: server end to end, the badge client against the server, the web simulator in
# headless Chrome (live, and on its virtual clock), the motion extension, and the firmware host tests
# (side lighting, Lua scripts, turret controller, visor status and head pose broadcasts, the helmet
# controller's visor drive and turret power, motion).
set -e -o pipefail      # a suite that fails stops the run, even behind `| tail`
cd "$(dirname "$0")/.."
python3 tests/test_e2e.py | tail -1
python3 tests/test_badge_client.py | tail -1
python3 tests/test_sim_web.py | tail -1
python3 tests/test_sim_virtual.py | tail -1
python3 tests/test_badge_tool.py | tail -1
python3 tests/test_extension.py | tail -2 | head -1
bash firmware/common/helmet_light/tests/run.sh | tail -1
bash firmware/common/badge_script/tests/run.sh | tail -1
bash firmware/ear-voice/tests/host/run_app_data_store.sh
bash firmware/common/turret_ctl/tests/run.sh | tail -1
bash firmware/ear-voice/tests/host/run_visor_status.sh | tail -1
bash firmware/helmet-controller/tests/run.sh | tail -2
(cd firmware/ear-motion && cc -O2 -Imain -I../common/motion tests/host_test.c ../common/motion/motion_fusion.c ../common/motion/motion_gesture.c main/motion_packet.c -lm -o /tmp/host_test \
  && /tmp/host_test > /tmp/ht.txt && python3 tests/check_packets.py /tmp/ht.txt | grep -c "^  ok" | sed 's/$/ motion host cases ok/')
