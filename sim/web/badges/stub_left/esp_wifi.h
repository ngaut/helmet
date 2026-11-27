#pragma once
/* Web simulator: no modem, no power save. */
typedef enum { WIFI_PS_NONE = 0, WIFI_PS_MIN_MODEM, WIFI_PS_MAX_MODEM } wifi_ps_type_t;
static inline int esp_wifi_set_ps(wifi_ps_type_t t) { (void)t; return 0; }
