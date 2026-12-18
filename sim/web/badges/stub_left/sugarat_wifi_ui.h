#pragma once
#include "lvgl.h"
#include "sugarat_wifi.h"
typedef void (*sugarat_wifi_ui_connected_cb_t)(lv_obj_t *setup_screen, const sugarat_wifi_event_t *event, void *user_data);
typedef struct { sugarat_wifi_ui_connected_cb_t on_connected; void *user_data; bool notify_current_connection; } sugarat_wifi_ui_config_t;
static inline sugarat_wifi_ui_config_t sugarat_wifi_ui_default_config(void) { sugarat_wifi_ui_config_t c = {0}; return c; }
/* Preview: Wi-Fi is "already connected", so the app goes straight to its face screen. */
static inline lv_obj_t *sugarat_wifi_ui_create_with_config(sugarat_wifi_t *w, const sugarat_wifi_ui_config_t *c)
{
    sugarat_wifi_event_t e = {0, "home", "192.168.1.50"};
    c->on_connected(NULL, &e, c->user_data);
    return lv_scr_act();
}
