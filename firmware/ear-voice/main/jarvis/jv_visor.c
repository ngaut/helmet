/* See jv_visor.h. SPDX-License-Identifier: Apache-2.0 */
#include "jv_visor.h"

#include <string.h>

static void put32(uint8_t *p, uint32_t v)
{
    for (int i = 0; i < 4; i++) p[i] = (uint8_t)(v >> (8 * i));
}

static uint32_t get32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

void jv_servo_encode(uint8_t out[JV_SERVO_BYTES], const jv_servo_msg_t *m)
{
    put32(out, JV_SERVO_PROTOCOL);
    put32(out + 4, m->session);
    put32(out + 8, m->sequence);
    out[12] = m->type;
    out[13] = m->position;
    out[14] = m->speed;
    out[15] = m->moving;
    out[16] = m->angle_deg;
    out[17] = m->angle_limit_deg;
    out[18] = m->channel;
    out[19] = m->light;
}

bool jv_servo_decode(jv_servo_msg_t *m, const uint8_t *d, size_t len)
{
    if (len != JV_SERVO_BYTES || get32(d) != JV_SERVO_PROTOCOL) return false;
    *m = (jv_servo_msg_t){
        .protocol = JV_SERVO_PROTOCOL, .session = get32(d + 4), .sequence = get32(d + 8),
        .type = d[12], .position = d[13], .speed = d[14], .moving = d[15], .angle_deg = d[16],
        .angle_limit_deg = d[17], .channel = d[18], .light = d[19],
    };
    return true;
}

static bool due(uint32_t now, uint32_t at)
{
    return (int32_t)(now - at) >= 0;
}

void jv_visor_init(jv_visor_t *v, uint32_t session, uint32_t now)
{
    memset(v, 0, sizeof *v);
    v->session = session;
    v->next_poll = now;
    jv_visor_set_speeds(v, JV_VISOR_OPEN_SPEED, JV_VISOR_CLOSE_SPEED);
}

static uint8_t valid_speed(uint8_t s)
{
    if (!s) return 0;
    return s < JV_SERVO_SPEED_MIN ? JV_SERVO_SPEED_MIN : s > JV_SERVO_SPEED_MAX ? JV_SERVO_SPEED_MAX : s;
}

void jv_visor_set_speeds(jv_visor_t *v, uint8_t open_speed, uint8_t close_speed)
{
    v->open_speed = valid_speed(open_speed);
    v->close_speed = valid_speed(close_speed);
}

static void send_position(jv_visor_t *v, uint32_t now);

/* The speed first (if the receiver's differs), then the move. */
static void send_speed_or_position(jv_visor_t *v, uint8_t speed, uint32_t now)
{
    if (speed && speed != v->rx_speed) {
        v->cmd = (jv_servo_msg_t){.session = v->session, .sequence = ++v->sequence,
                                  .type = JV_SERVO_SET_SPEED, .speed = speed};
        v->next_send = now;
        v->sends = 0;
    } else {
        send_position(v, now);
    }
}

static void send_position(jv_visor_t *v, uint32_t now)
{
    v->cmd = (jv_servo_msg_t){.session = v->session, .sequence = ++v->sequence,
                              .type = JV_SERVO_SET_POSITION, .position = v->want_position};
    v->next_send = now;
    v->sends = 0;
}

static void fail(jv_visor_t *v, const char *why, jv_visor_event_t *ev)
{
    if (ev) *ev = (jv_visor_event_t){.result = JV_VISOR_FAILED, .id = v->id, .error = why};
    v->busy = false;
}

void jv_visor_request(jv_visor_t *v, uint32_t id, bool open, uint32_t now, jv_visor_event_t *replaced)
{
    if (replaced) replaced->result = JV_VISOR_NONE;
    if (v->busy) fail(v, "replaced by a newer visor command", replaced);
    v->busy = true;
    v->id = id;
    v->want_position = open ? JV_SERVO_OPEN : JV_SERVO_CLOSED;
    v->started = now;
    uint8_t speed = open ? v->open_speed : v->close_speed;
    if (speed && speed < v->speed_floor) speed = v->speed_floor;
    send_speed_or_position(v, speed, now);
}

bool jv_visor_tick(jv_visor_t *v, uint32_t now, jv_servo_msg_t *out, jv_visor_event_t *ev)
{
    if (ev) ev->result = JV_VISOR_NONE;
    if (v->view.online && now - v->last_reply >= JV_VISOR_OFFLINE_MS) v->view.online = false;
    if (v->busy && now - v->started >= JV_VISOR_COMMAND_MS) {
        fail(v, v->heard ? "the visor did not confirm (no reply from its receiver)"
                         : "the visor receiver is not answering (is it powered, and paired with this badge?)", ev);
    }
    if (v->busy) {
        if (!due(now, v->next_send)) return false;
        *out = v->cmd;
        v->next_send = now + JV_VISOR_RETRY_MS;
        v->sends++;
        return true;
    }
    if (!due(now, v->next_poll)) return false;
    v->next_poll = now + JV_VISOR_POLL_MS;
    *out = (jv_servo_msg_t){.session = v->session, .sequence = ++v->sequence, .type = JV_SERVO_QUERY};
    return true;
}

bool jv_visor_receive(jv_visor_t *v, const jv_servo_msg_t *m, uint32_t now, jv_visor_event_t *ev)
{
    if (ev) ev->result = JV_VISOR_NONE;
    if (m->type != JV_SERVO_STATE || m->session != v->session || m->sequence > v->sequence ||
        m->sequence < v->last_rx || m->position > JV_SERVO_OPEN) {
        return false;
    }
    v->heard = true;
    v->last_rx = m->sequence;
    v->last_reply = now;
    v->rx_speed = m->speed;
    jv_visor_view_t was = v->view;
    v->view = (jv_visor_view_t){.online = true, .position = m->position, .moving = m->moving != 0,
                                .light = m->light <= JV_LIGHT_ON ? m->light : JV_LIGHT_UNKNOWN};
    if (v->busy && m->sequence == v->cmd.sequence && v->cmd.type == JV_SERVO_SET_SPEED) {
        if (m->speed == v->cmd.speed) {
            send_position(v, now);                     /* confirmed: now the move */
        } else if (v->cmd.speed < JV_SERVO_SPEED_STOCK_MIN && !v->speed_floor) {
            v->speed_floor = JV_SERVO_SPEED_STOCK_MIN;  /* a stock receiver: as slow as it goes */
            send_speed_or_position(v, JV_SERVO_SPEED_STOCK_MIN, now);
        } else {
            send_position(v, now);                     /* move at the receiver's own speed */
        }
    } else if (v->busy && m->sequence == v->cmd.sequence) {
        if (m->position == v->cmd.position) {
            if (ev) *ev = (jv_visor_event_t){.result = JV_VISOR_DONE, .id = v->id};
            v->busy = false;
        } else {
            fail(v, "the visor receiver refused the command (calibration mode?)", ev);
        }
        v->next_poll = now + JV_VISOR_POLL_MS / 2;     /* follow the movement closely */
    }
    return memcmp(&was, &v->view, sizeof was) != 0;
}

bool jv_visor_in_motion(const jv_visor_t *v) { return v->busy || (v->view.online && v->view.moving); }

uint32_t jv_visor_travel_ms(const jv_visor_t *v)
{
    unsigned speed = v->rx_speed;
    if (v->busy && v->cmd.type == JV_SERVO_SET_SPEED && v->cmd.speed && (!speed || v->cmd.speed < speed)) {
        speed = v->cmd.speed;
    }
    if (speed < JV_SERVO_SPEED_MIN) speed = JV_SERVO_SPEED_MIN;     /* not heard yet: the slowest */
    return 10000u / speed;
}

const char *jv_visor_state_name(const jv_visor_view_t *view)
{
    if (!view->online) return NULL;
    if (view->position == JV_SERVO_OPEN) return view->moving ? "opening" : "open";
    return view->moving ? "closing" : "closed";
}
