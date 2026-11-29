# Head-orientation fusion and nod / shake detection, shared by both ear badges (plain C, also
# built on a PC by firmware/ear-motion/tests/host_test.c and in the web simulator).
idf_component_register(SRCS "motion_fusion.c" "motion_gesture.c" INCLUDE_DIRS ".")
