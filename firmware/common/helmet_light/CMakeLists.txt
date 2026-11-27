# The reactor side lighting for the helmet ear badges (see include/helmet_light.h and README.md).
# lighting_sync, light_pixels, lighting_art, reactor_transition and assets/ come from the Sugarat
# Reactor (sugarat-hardware-kit, branch codex/reactor-standalone, commit fc1ac17), Apache-2.0.
set(HELMET_LIGHT_GROUP "1" CACHE STRING "Lighting group shared with a Sugarat Reactor and its side displays")
idf_component_register(
    SRCS "helmet_light.c" "helmet_light_draw.c" "lighting_sync.c" "light_pixels.c" "lighting_art.c"
         "reactor_transition.c"
    INCLUDE_DIRS "include"
    REQUIRES lvgl sdgoods_board esp_hw_support heap
    EMBED_FILES "assets/core_dark.rgb565" "assets/core_bright.rgb565" "assets/core_phase.bin"
                "assets/ring_dark.rgb565" "assets/ring_bright.rgb565" "assets/ring_phase.bin"
                "assets/arcs_dark.rgb565" "assets/arcs_bright.rgb565" "assets/arcs_phase.bin")
target_compile_definitions(${COMPONENT_LIB} PUBLIC SUGARAT_LIGHTING_GROUP=${HELMET_LIGHT_GROUP})
