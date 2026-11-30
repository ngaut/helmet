#pragma once
#include "lvgl.h"
#define SDG_UI_SAFE_X 60
#define SDG_UI_SAFE_Y 60
#define SDG_UI_SAFE_W 240
#define SDG_UI_W 360
#define SDG_UI_H 360
#define SDG_UI_SAFE_H 240
static inline void sdgoods_app_shell_bind(lv_obj_t *s) { (void)s; }
static inline void sdgoods_lvgl_fast_loop(bool on) { (void)on; }    /* (the page steps the screen every frame) */
static inline void sdgoods_app_shell_set_exit_cb(void (*cb)(void)) { (void)cb; }
