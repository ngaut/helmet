/*
 * What the Jarvis client needs from the platform. jv_port_esp.c implements it on the badge
 * (FreeRTOS, NVS, esp_random); tests/host/jv_port_host.c implements it on a PC, so the same
 * client code runs against the real Jarvis server in tests.
 * Sockets are plain BSD sockets on both (lwIP on the badge).
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

uint32_t jv_now_ms(void);
void jv_sleep_ms(uint32_t ms);
uint32_t jv_random(void);
void jv_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));

typedef struct jv_mutex jv_mutex_t;
jv_mutex_t *jv_mutex_new(void);
void jv_lock(jv_mutex_t *m);
void jv_unlock(jv_mutex_t *m);

/* The device key from pairing, kept across restarts (NVS on the badge). */
bool jv_key_load(char *buf, size_t size);
bool jv_key_save(const char *key);
void jv_key_erase(void);

/* The network is up (Wi-Fi joined, an address), so a failed discovery means no Jarvis rather
   than no Wi-Fi. */
bool jv_net_up(void);

/* Large buffers (PSRAM on the badge). */
void *jv_alloc_big(size_t size);

#ifdef __cplusplus
}
#endif
