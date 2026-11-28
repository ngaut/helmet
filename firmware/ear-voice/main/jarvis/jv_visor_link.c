/* See jv_visor_link.h. SPDX-License-Identifier: Apache-2.0 */
#include "jv_visor_link.h"

#include <stdio.h>
#include <string.h>

#include "cJSON.h"

void jv_visor_link_init(jv_visor_link_t *l, jv_client_t *client, const char *base_caps, uint32_t session)
{
    memset(l, 0, sizeof *l);
    l->client = client;
    l->base_caps = base_caps;
    l->mu = jv_mutex_new();
    l->reported = "";
    jv_visor_init(&l->visor, session, jv_now_ms());
    jv_visor_status_tx_init(&l->status, session ^ 0x5a5a5a5au);
}

static void finish(jv_visor_link_t *l, const jv_visor_event_t *ev)
{
    if (ev->result == JV_VISOR_DONE) {
        const char *state = jv_visor_state_name(&l->visor.view);
        char result[48];
        snprintf(result, sizeof result, "{\"visor\":\"%s\"}", state ? state : "unknown");
        jv_client_ack(l->client, ev->id, true, result, NULL);
        jv_log("visor: command %u confirmed (%s)", (unsigned)ev->id, state ? state : "?");
    } else if (ev->result == JV_VISOR_FAILED) {
        jv_client_ack(l->client, ev->id, false, NULL, ev->error);
        jv_log("visor: command %u failed: %s", (unsigned)ev->id, ev->error);
    }
}

bool jv_visor_link_command(jv_visor_link_t *l, uint32_t id, const char *name, const char *args_json)
{
    if (strcmp(name, "visor_set") != 0) return false;
    cJSON *args = cJSON_Parse(args_json);
    const cJSON *open = cJSON_GetObjectItem(args, "open");
    if (!cJSON_IsBool(open)) {
        cJSON_Delete(args);
        jv_client_ack(l->client, id, false, NULL, "visor_set needs open: true or false");
        return true;
    }
    jv_visor_event_t replaced;
    jv_lock(l->mu);
    jv_visor_request(&l->visor, id, cJSON_IsTrue(open), jv_now_ms(), &replaced);
    finish(l, &replaced);
    jv_unlock(l->mu);
    jv_log("visor: command %u: %s", (unsigned)id, cJSON_IsTrue(open) ? "open" : "close");
    cJSON_Delete(args);
    return true;
}

/* Jarvis sees the visor only while its receiver answers. Called with the lock held. */
static void report(jv_visor_link_t *l)
{
    const char *state = jv_visor_state_name(&l->visor.view);
    bool online = state != NULL;
    if (online != l->caps_visor) {
        char caps[128];
        if (online) {
            snprintf(caps, sizeof caps, "[%s%s\"visor\"]", l->base_caps, l->base_caps[0] ? "," : "");
        } else {
            snprintf(caps, sizeof caps, "[%s]", l->base_caps);
        }
        jv_client_caps(l->client, caps);
        l->caps_visor = online;
        jv_log("visor: receiver %s", online ? "answering" : "gone");
    }
    if (state && strcmp(state, l->reported) != 0) {
        char value[16];
        snprintf(value, sizeof value, "\"%s\"", state);
        jv_client_state(l->client, "visor", value);
        l->reported = state;
    }
}

void jv_visor_link_tick(jv_visor_link_t *l, uint32_t now, jv_visor_send_fn send, void *user)
{
    jv_servo_msg_t out;
    jv_visor_event_t ev;
    jv_lock(l->mu);
    bool go = jv_visor_tick(&l->visor, now, &out, &ev);
    finish(l, &ev);
    report(l);
    jv_unlock(l->mu);
    if (go) send(&out, user);
}

void jv_visor_link_packet(jv_visor_link_t *l, const uint8_t *data, size_t len, uint32_t now)
{
    jv_servo_msg_t m;
    if (!jv_servo_decode(&m, data, len)) return;
    jv_visor_event_t ev;
    jv_lock(l->mu);
    jv_visor_receive(&l->visor, &m, now, &ev);
    finish(l, &ev);
    report(l);
    jv_unlock(l->mu);
}

bool jv_visor_link_status(jv_visor_link_t *l, uint32_t now, uint8_t out[JV_VISOR_STATUS_BYTES])
{
    jv_lock(l->mu);
    const jv_visor_t *v = &l->visor;
    bool go = jv_visor_status_tx_tick(&l->status, now, v->view.online, v->busy ? v->want_position == JV_SERVO_OPEN
                                                                                 : v->view.position == JV_SERVO_OPEN,
                                      jv_visor_in_motion(v), jv_visor_travel_ms(v), out);
    jv_unlock(l->mu);
    return go;
}

jv_visor_view_t jv_visor_link_view(jv_visor_link_t *l)
{
    jv_lock(l->mu);
    jv_visor_view_t v = l->visor.view;
    jv_unlock(l->mu);
    return v;
}
