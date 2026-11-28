/*
 * Jarvis <-> visor receiver: takes visor_set commands from the Jarvis client, drives jv_visor,
 * acks when the receiver confirms, and keeps Jarvis's "visor" state and caps up to date.
 * Portable; the radio is behind send(). Thread-safe: commands arrive on the network task,
 * tick/packet run on the radio task.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "jv_client.h"
#include "jv_port.h"
#include "jv_visor.h"
#include "jv_visor_status.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    jv_client_t *client;
    const char *base_caps;        /* JSON array items without the visor, e.g. "\"face\",\"battery\"" */
    jv_mutex_t *mu;
    jv_visor_t visor;
    const char *reported;         /* last "visor" state sent to Jarvis ("" = none yet) */
    bool caps_visor;              /* "visor" currently in the caps sent to Jarvis */
    jv_visor_status_tx_t status;  /* the visor status broadcast (radio task) */
} jv_visor_link_t;

typedef void (*jv_visor_send_fn)(const jv_servo_msg_t *m, void *user);

void jv_visor_link_init(jv_visor_link_t *l, jv_client_t *client, const char *base_caps, uint32_t session);

/* From jv_config_t.on_command. True when the command is a visor command (now owned by the link). */
bool jv_visor_link_command(jv_visor_link_t *l, uint32_t id, const char *name, const char *args_json);

/* Radio task, every ~10 ms. */
void jv_visor_link_tick(jv_visor_link_t *l, uint32_t now, jv_visor_send_fn send, void *user);

/* Radio task: a packet that arrived from the receiver's MAC. */
void jv_visor_link_packet(jv_visor_link_t *l, const uint8_t *data, size_t len, uint32_t now);

/* Radio task, after jv_visor_link_tick: true and `out` filled when the visor status broadcast
   (jv_visor_status.h, for the turret's interlock) should go out now. */
bool jv_visor_link_status(jv_visor_link_t *l, uint32_t now, uint8_t out[JV_VISOR_STATUS_BYTES]);

/* A copy of what the receiver last reported (for the screen and the lighting). */
jv_visor_view_t jv_visor_link_view(jv_visor_link_t *l);

#ifdef __cplusplus
}
#endif
