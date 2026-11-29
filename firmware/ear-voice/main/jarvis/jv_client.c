/* See jv_client.h. SPDX-License-Identifier: Apache-2.0 */
#include "jv_client.h"

#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>

#include "cJSON.h"
#include "jv_crypto.h"
#include "jv_port.h"
#include "jv_ws.h"

#define RATE 16000
#define FRAME 320                    /* 20 ms of samples per uplink frame */
#define RING (RATE * 3)              /* 3 s of microphone history */
#define EVENTS 24                    /* a script's sends and requests waiting for the network task */
#define RX_CAP (64 * 1024)                 /* one frame: a script (32 KB of Lua, escaped) fits */
#define KEY_MAX 128
#define MAX_HOSTS 4
#define DEVICE_LEN 12                /* hex id from pairing */
#define SECRET_LEN 64                /* hex key from pairing */
#define STATE_KEYS 8
#define ACKS 4

typedef enum { S_DONE, S_UNREACHABLE, S_UNKNOWN, S_IMPOSTOR, S_REPLACED } session_end_t;

struct jv_client {
    jv_config_t c;
    jv_mutex_t *mu;
    /* microphone ring: written by the mic task, read by the network task */
    int16_t *ring;
    uint64_t wr, rd;                 /* sample counters, rd only meaningful while talking */
    bool want_talk, talking, forget;
    struct { char key[16]; char value[96]; bool dirty; } state[STATE_KEYS];
    char caps[128];
    bool caps_dirty;
    struct { uint32_t id; bool ok; char *text; bool used; } acks[ACKS];   /* text: heap (a picture is ~40 KB) */
    char typed[512];                 /* text typed for Jarvis (jv_client_text), "" if none */
    char gesture[16];                /* a head gesture for Jarvis (jv_client_gesture), "" if none */
    /* script_event (call 0) or script_call (call = its id, name = the op); heap data; name "" = free */
    struct { char name[48]; char *data; int call; } events[EVENTS];
    char script_hash[65];            /* of the running script, "" = none (hello) */
    char *files;                     /* {name: hash} of the files kept (hello), heap; NULL = none yet */
    char *apps;                      /* {name: manifest hash} of the apps kept (hello), heap */
    char script_note[96];            /* why none runs, for Jarvis (hello "script_note"), "" = nothing */
    char cnonce[33], snonce[33];     /* this connection's handshake: script signatures name them */
    /* Commands taken by on_command and not yet answered, with the connection they came on: an
       answer for an earlier connection is dropped (the server numbers commands per connection). */
    struct { uint32_t tag, id, conn; bool used; } taken[ACKS];
    uint32_t conn;                   /* connection count */
    uint32_t next_tag;               /* handed to on_command instead of the server's id */
    bool online;
    bool replaced;                   /* Jarvis said another connection of this node took over */
    /* network task only */
    char device[DEVICE_LEN + 1];     /* from pairing; "" = not paired */
    char key[SECRET_LEN + 1];
    char hosts[MAX_HOSTS][48];       /* every Jarvis that answered discovery */
    uint16_t ports[MAX_HOSTS];
    int nhosts;
    char host[48];
    uint16_t port;
    jv_ws_t ws;
    uint32_t backoff_ms;
    uint32_t run_until;              /* host test: 0 = forever */
};

static int send_json(jv_client_t *c, cJSON *j);

static void report(jv_client_t *c, jv_link_t l, const char *detail)
{
    if (c->c.on_link) c->c.on_link(l, detail ? detail : "", c->c.user);
}

jv_client_t *jv_client_new(const jv_config_t *config)
{
    jv_client_t *c = calloc(1, sizeof *c);
    if (!c) return NULL;
    c->c = *config;
    snprintf(c->caps, sizeof c->caps, "%s", config->caps_json ? config->caps_json : "[]");
    if (!c->c.preroll_ms) c->c.preroll_ms = 300;
    if (!c->c.discovery_port) c->c.discovery_port = 8766;
    c->mu = jv_mutex_new();
    c->ring = jv_alloc_big(RING * sizeof(int16_t));
    c->ws.fd = -1;
    if (!c->mu || !c->ring) {
        free(c);
        return NULL;
    }
    return c;
}

void jv_client_mic(jv_client_t *c, const int16_t *s, size_t n)
{
    jv_lock(c->mu);
    for (size_t i = 0; i < n; i++) {
        c->ring[(c->wr + i) % RING] = s[i];
    }
    c->wr += n;
    if (c->talking && c->wr - c->rd > RING) {
        c->rd = c->wr - RING;          /* the network fell behind by 3 s: drop the oldest */
    }
    jv_unlock(c->mu);
}

void jv_client_talk(jv_client_t *c, bool down)
{
    jv_lock(c->mu);
    c->want_talk = down;
    jv_unlock(c->mu);
}

void jv_client_state(jv_client_t *c, const char *key, const char *value)
{
    jv_lock(c->mu);
    int slot = -1;
    for (int i = 0; i < STATE_KEYS && slot < 0; i++) {
        if (strcmp(c->state[i].key, key) == 0) slot = i;
    }
    for (int i = 0; i < STATE_KEYS && slot < 0; i++) {
        if (!c->state[i].key[0]) slot = i;
    }
    if (slot >= 0) {
        snprintf(c->state[slot].key, sizeof c->state[slot].key, "%s", key);
        snprintf(c->state[slot].value, sizeof c->state[slot].value, "%s", value);
        c->state[slot].dirty = true;
    }
    jv_unlock(c->mu);
}

void jv_client_caps(jv_client_t *c, const char *caps_json)
{
    jv_lock(c->mu);
    if (strcmp(c->caps, caps_json) != 0) {
        snprintf(c->caps, sizeof c->caps, "%s", caps_json);
        c->caps_dirty = true;
    }
    jv_unlock(c->mu);
}

void jv_client_ack(jv_client_t *c, uint32_t tag, bool ok, const char *result_json, const char *error)
{
    jv_lock(c->mu);
    bool current = false;
    uint32_t id = 0;
    for (int i = 0; i < ACKS; i++) {
        if (c->taken[i].used && c->taken[i].tag == tag) {
            current = c->taken[i].conn == c->conn;
            id = c->taken[i].id;
            c->taken[i].used = false;
        }
    }
    const char *text = ok ? (result_json ? result_json : "{}") : (error ? error : "failed");
    for (int i = 0; i < ACKS && current; i++) {
        if (!c->acks[i].used) {
            size_t n = strlen(text) + 1;
            char *copy = n > 256 ? jv_alloc_big(n) : malloc(n);
            if (!copy) {                       /* say so rather than drop the answer */
                copy = malloc(32);
                if (!copy) break;
                ok = false;
                snprintf(copy, 32, "out of memory");
            } else {
                memcpy(copy, text, n);
            }
            c->acks[i].used = true;
            c->acks[i].id = id;
            c->acks[i].ok = ok;
            c->acks[i].text = copy;
            break;
        }
    }
    jv_unlock(c->mu);
}

void jv_client_script_hash(jv_client_t *c, const char *hex)
{
    jv_lock(c->mu);
    snprintf(c->script_hash, sizeof c->script_hash, "%s", hex ? hex : "");
    jv_unlock(c->mu);
}

void jv_client_files(jv_client_t *c, const char *manifest_json)
{
    char *copy = manifest_json ? strdup(manifest_json) : NULL;
    jv_lock(c->mu);
    free(c->files);
    c->files = copy;
    jv_unlock(c->mu);
}

void jv_client_apps(jv_client_t *c, const char *apps_json)
{
    char *copy = apps_json ? strdup(apps_json) : NULL;
    jv_lock(c->mu);
    free(c->apps);
    c->apps = copy;
    jv_unlock(c->mu);
}

void jv_client_script_note(jv_client_t *c, const char *note)
{
    jv_lock(c->mu);
    snprintf(c->script_note, sizeof c->script_note, "%s", note ? note : "");
    jv_unlock(c->mu);
}

static bool queue_event(jv_client_t *c, const char *name, const char *data_json, int call);

bool jv_client_event(jv_client_t *c, const char *name, const char *data_json)
{
    return queue_event(c, name, data_json, 0);
}

bool jv_client_script_call(jv_client_t *c, int id, const char *op, const char *args_json)
{
    return c->online && id > 0 && queue_event(c, op, args_json, id);     /* offline: no one would answer */
}

static bool queue_event(jv_client_t *c, const char *name, const char *data_json, int call)
{
    bool queued = false;
    jv_lock(c->mu);
    for (int i = 0; i < EVENTS && !queued; i++) {
        if (c->events[i].name[0]) continue;
        const char *d = data_json && *data_json ? data_json : "null";
        size_t n = strlen(d) + 1;
        c->events[i].data = n > 256 ? jv_alloc_big(n) : malloc(n);     /* up to 4 KB: PSRAM */
        if (!c->events[i].data) break;
        memcpy(c->events[i].data, d, n);
        snprintf(c->events[i].name, sizeof c->events[i].name, "%s", name);
        c->events[i].call = call;
        queued = true;
    }
    jv_unlock(c->mu);
    return queued;
}

void jv_client_text(jv_client_t *c, const char *text)
{
    jv_lock(c->mu);
    snprintf(c->typed, sizeof c->typed, "%s", text ? text : "");
    jv_unlock(c->mu);
}

void jv_client_gesture(jv_client_t *c, const char *name)
{
    jv_lock(c->mu);
    snprintf(c->gesture, sizeof c->gesture, "%s", name ? name : "");
    jv_unlock(c->mu);
}

static cJSON *msg_new(const char *type);
static int send_json(jv_client_t *c, cJSON *j);

/* Network task: the pending state fields and acks as messages. all = every field (after connect). */
static int flush_outbox(jv_client_t *c, bool all)
{
    static char buf[1600];                 /* network task only; 8 keys of 16 + 96 bytes and the caps fit */
    int n = snprintf(buf, sizeof buf, "{\"v\":1,\"type\":\"state\"");
    bool any = false;
    cJSON *acks[ACKS] = {0};
    jv_lock(c->mu);
    for (int i = 0; i < STATE_KEYS; i++) {
        if (c->state[i].key[0] && (all || c->state[i].dirty) && n < (int)sizeof buf - 80) {
            n += snprintf(buf + n, sizeof buf - (size_t)n, ",\"%s\":%s", c->state[i].key, c->state[i].value);
            any = true;
        }
        c->state[i].dirty = false;
    }
    if (c->caps_dirty || all) {
        if (c->caps_dirty && n < (int)sizeof buf - 160) {
            n += snprintf(buf + n, sizeof buf - (size_t)n, ",\"caps\":%s", c->caps);
            any = true;
        }
        c->caps_dirty = false;
    }
    for (int i = 0; i < ACKS; i++) {
        if (!c->acks[i].used) continue;
        cJSON *a = cJSON_CreateObject();
        cJSON_AddNumberToObject(a, "v", 1);
        cJSON_AddStringToObject(a, "type", "ack");
        cJSON_AddNumberToObject(a, "id", c->acks[i].id);
        cJSON_AddBoolToObject(a, "ok", c->acks[i].ok);
        if (c->acks[i].ok) {
            cJSON *r = cJSON_Parse(c->acks[i].text);
            cJSON_AddItemToObject(a, "result", r ? r : cJSON_CreateObject());
        } else {
            cJSON_AddStringToObject(a, "error", c->acks[i].text);
        }
        acks[i] = a;
        c->acks[i].used = false;
        free(c->acks[i].text);
        c->acks[i].text = NULL;
    }
    char typed[sizeof c->typed], gesture[sizeof c->gesture];
    snprintf(typed, sizeof typed, "%s", c->typed);
    c->typed[0] = 0;
    snprintf(gesture, sizeof gesture, "%s", c->online ? c->gesture : "");   /* (offline: dropped, not kept) */
    c->gesture[0] = 0;
    cJSON *events[EVENTS] = {0};
    for (int i = 0; i < EVENTS; i++) {
        if (!c->events[i].name[0]) continue;
        cJSON *e = cJSON_CreateObject();
        cJSON_AddNumberToObject(e, "v", 1);
        cJSON *d = cJSON_Parse(c->events[i].data);
        if (c->events[i].call) {
            cJSON_AddStringToObject(e, "type", "script_call");
            cJSON_AddNumberToObject(e, "id", c->events[i].call);
            cJSON_AddStringToObject(e, "op", c->events[i].name);
            cJSON_AddItemToObject(e, "args", d ? d : cJSON_CreateObject());
        } else {
            cJSON_AddStringToObject(e, "type", "script_event");
            cJSON_AddStringToObject(e, "name", c->events[i].name);
            cJSON_AddItemToObject(e, "data", d ? d : cJSON_CreateNull());
        }
        events[i] = e;
        free(c->events[i].data);
        c->events[i].data = NULL;
        c->events[i].name[0] = 0;
    }
    jv_unlock(c->mu);
    int r = 0;
    if (any) {
        snprintf(buf + n, sizeof buf - (size_t)n, "}");
        r = jv_ws_send(&c->ws, JV_WS_TEXT, buf, strlen(buf));
    }
    for (int i = 0; i < ACKS; i++) {
        if (!acks[i]) continue;
        if (r < 0) {
            cJSON_Delete(acks[i]);                 /* the connection is gone; Jarvis times out */
        } else if (send_json(c, acks[i]) < 0) {    /* send_json frees what it sends */
            r = -1;
        }
    }
    if (gesture[0] && r >= 0) {
        cJSON *g = msg_new("gesture");
        cJSON_AddStringToObject(g, "name", gesture);
        if (send_json(c, g) < 0) r = -1;
    }
    if (typed[0] && r >= 0) {
        cJSON *t = msg_new("text");
        cJSON_AddStringToObject(t, "text", typed);
        if (send_json(c, t) < 0) r = -1;
    }
    for (int i = 0; i < EVENTS; i++) {
        if (!events[i]) continue;
        if (r < 0) cJSON_Delete(events[i]);
        else if (send_json(c, events[i]) < 0) r = -1;
    }
    return r < 0 ? -1 : 0;
}

void jv_client_forget(jv_client_t *c)
{
    jv_lock(c->mu);
    c->forget = true;
    jv_unlock(c->mu);
}

bool jv_client_online(jv_client_t *c)
{
    return c->online;
}

/* ------------------------------------------------------------------ discovery */
/* Every host that answers within the window: a device that merely answers discovery cannot
   pass the handshake (it cannot prove the key), so the badge tries each until one does. */
static bool discover(jv_client_t *c)
{
    c->nhosts = 0;
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0) return false;
    int one = 1;
    setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &one, sizeof one);
    struct sockaddr_in to = {.sin_family = AF_INET, .sin_port = htons(c->c.discovery_port)};
    inet_pton(AF_INET, c->c.discovery_addr, &to.sin_addr);
    char msg[128];
    int n = snprintf(msg, sizeof msg, "{\"v\":1,\"type\":\"discover\",\"node\":\"%s\"}", c->c.node);
    for (int attempt = 0; attempt < 3 && !c->nhosts; attempt++) {
        sendto(fd, msg, (size_t)n, 0, (struct sockaddr *)&to, sizeof to);
        uint32_t until = jv_now_ms() + 700;
        while ((int32_t)(until - jv_now_ms()) > 0 && c->nhosts < MAX_HOSTS) {
            fd_set set;
            FD_ZERO(&set);
            FD_SET(fd, &set);
            struct timeval tv = {0, 100000};
            if (select(fd + 1, &set, NULL, NULL, &tv) <= 0) continue;
            char buf[256];
            struct sockaddr_in from;
            socklen_t fl = sizeof from;
            ssize_t r = recvfrom(fd, buf, sizeof buf - 1, 0, (struct sockaddr *)&from, &fl);
            if (r <= 0) continue;
            buf[r] = 0;
            cJSON *j = cJSON_Parse(buf);
            const cJSON *t = cJSON_GetObjectItem(j, "type"), *p = cJSON_GetObjectItem(j, "port");
            if (cJSON_IsString(t) && strcmp(t->valuestring, "here") == 0 && cJSON_IsNumber(p)
                && p->valueint > 0 && p->valueint < 65536) {
                char ip[48];
                inet_ntop(AF_INET, &from.sin_addr, ip, sizeof ip);
                bool seen = false;
                for (int i = 0; i < c->nhosts; i++) {
                    seen |= strcmp(c->hosts[i], ip) == 0 && c->ports[i] == (uint16_t)p->valueint;
                }
                if (!seen) {
                    snprintf(c->hosts[c->nhosts], sizeof c->hosts[0], "%s", ip);
                    c->ports[c->nhosts++] = (uint16_t)p->valueint;
                    if (c->nhosts == 1) until = jv_now_ms() + 300;       /* a little longer for others */
                }
            }
            cJSON_Delete(j);
        }
    }
    close(fd);
    return c->nhosts > 0;
}

/* Stored as "<device>:<key>" in one NVS entry. */
static void load_key(jv_client_t *c)
{
    char buf[KEY_MAX];
    c->device[0] = c->key[0] = 0;
    if (!jv_key_load(buf, sizeof buf)) return;
    char *colon = strchr(buf, ':');
    if (!colon || colon - buf != DEVICE_LEN || strlen(colon + 1) != SECRET_LEN) return;   /* old or damaged */
    memcpy(c->device, buf, DEVICE_LEN);
    c->device[DEVICE_LEN] = 0;
    snprintf(c->key, sizeof c->key, "%s", colon + 1);
}

static bool save_key(jv_client_t *c, const char *device, const char *key)
{
    if (strlen(device) != DEVICE_LEN || strlen(key) != SECRET_LEN) return false;
    char buf[KEY_MAX];
    snprintf(buf, sizeof buf, "%s:%s", device, key);
    if (!jv_key_save(buf)) return false;
    snprintf(c->device, sizeof c->device, "%s", device);
    snprintf(c->key, sizeof c->key, "%s", key);
    return true;
}

/* ------------------------------------------------------------------ sending */
static int send_json(jv_client_t *c, cJSON *j)
{
    char *s = cJSON_PrintUnformatted(j);
    cJSON_Delete(j);
    if (!s) return -1;
    int r = jv_ws_send(&c->ws, JV_WS_TEXT, s, strlen(s));
    free(s);
    return r;
}

static cJSON *msg_new(const char *type)
{
    cJSON *j = cJSON_CreateObject();
    cJSON_AddNumberToObject(j, "v", 1);
    cJSON_AddStringToObject(j, "type", type);
    return j;
}

static int send_turn(jv_client_t *c, const char *action)
{
    cJSON *j = msg_new("turn");
    cJSON_AddStringToObject(j, "action", action);
    return send_json(c, j);
}

/* Send whatever microphone audio is due, in 20 ms frames (the last partial frame on release). */
static int pump_mic(jv_client_t *c, bool flush_partial)
{
    uint8_t frame[1 + FRAME * 2];
    frame[0] = 0x01;
    for (;;) {
        size_t n;
        jv_lock(c->mu);
        uint64_t have = c->wr - c->rd;
        n = have >= FRAME ? FRAME : (flush_partial ? (size_t)have : 0);
        for (size_t i = 0; i < n; i++) {
            int16_t v = c->ring[(c->rd + i) % RING];
            frame[1 + 2 * i] = (uint8_t)(v & 0xFF);          /* little-endian on the wire */
            frame[2 + 2 * i] = (uint8_t)((uint16_t)v >> 8);
        }
        c->rd += n;
        jv_unlock(c->mu);
        if (!n) return 0;
        if (jv_ws_send(&c->ws, JV_WS_BINARY, frame, 1 + n * 2) < 0) return -1;
        if (n < FRAME) return 0;
    }
}

/* ------------------------------------------------------------------ receiving */
static int on_cmd(jv_client_t *c, const cJSON *j)
{
    const cJSON *id = cJSON_GetObjectItem(j, "id"), *name = cJSON_GetObjectItem(j, "name");
    const cJSON *args = cJSON_GetObjectItem(j, "args");
    cJSON *a = msg_new("ack");
    cJSON_AddItemToObject(a, "id", cJSON_Duplicate(id, 0));
    if (cJSON_IsString(name) && strcmp(name->valuestring, "badge_face") == 0) {
        const cJSON *mood = cJSON_GetObjectItem(args, "mood");
        bool ok = cJSON_IsString(mood) && c->c.on_face && c->c.on_face(mood->valuestring, c->c.user);
        cJSON_AddBoolToObject(a, "ok", ok);
        if (ok) {
            cJSON *r = cJSON_AddObjectToObject(a, "result");
            cJSON_AddStringToObject(r, "mood", mood->valuestring);
        } else {
            cJSON_AddStringToObject(a, "error", "unknown mood");
        }
    } else {
        char *args_json = args ? cJSON_PrintUnformatted(args) : NULL;
        bool taken = false;
        if (cJSON_IsString(name) && cJSON_IsNumber(id) && c->c.on_command) {
            jv_lock(c->mu);                        /* noted first: the answer may come at once */
            int slot = 0;                          /* a free slot, else one from an earlier connection */
            for (int i = ACKS - 1; i >= 0; i--) {
                if (!c->taken[i].used || c->taken[i].conn != c->conn) slot = i;
            }
            for (int i = 0; i < ACKS; i++) {
                if (!c->taken[i].used) {
                    slot = i;
                    break;
                }
            }
            uint32_t tag = ++c->next_tag;
            c->taken[slot].tag = tag;
            c->taken[slot].id = (uint32_t)id->valuedouble;
            c->taken[slot].conn = c->conn;
            c->taken[slot].used = true;
            jv_unlock(c->mu);
            taken = c->c.on_command(tag, name->valuestring, args_json ? args_json : "{}", c->c.user);
            if (!taken) {
                jv_lock(c->mu);
                c->taken[slot].used = false;
                jv_unlock(c->mu);
            }
        }
        free(args_json);
        if (taken) {
            cJSON_Delete(a);                       /* answered later with jv_client_ack */
            return 0;
        }
        cJSON_AddBoolToObject(a, "ok", false);
        cJSON_AddStringToObject(a, "error", "not available on this badge");
    }
    return send_json(c, a);
}

static const char *str_of(const cJSON *j, const char *name);

/* A script from Jarvis: signed with this badge's key over this connection's nonces and the code's
   hash (PROTOCOL.md "script"), so only the Jarvis that proved itself in the handshake can send one,
   and an old message cannot be replayed on a later connection. */
static int on_script(jv_client_t *c, const cJSON *j)
{
    const char *name = str_of(j, "name"), *code = str_of(j, "code"), *sig = str_of(j, "sig");
    uint8_t h[32];
    char hash[65], msg[256], mac[65];
    jv_sha256((const uint8_t *)code, strlen(code), h);
    for (int i = 0; i < 32; i++) snprintf(hash + 2 * i, 3, "%02x", h[i]);
    snprintf(msg, sizeof msg, "jarvis-script:%s:%s:%s:%s", c->snonce, c->cnonce, name, hash);
    jv_hmac_hex(c->key, msg, mac);
    const char *err = NULL;
    if (!*name || strlen(name) > 31) err = "bad script name";
    else if (!jv_equal(mac, sig)) err = "bad signature";
    else if (!c->c.on_script) err = "this badge runs no scripts";
    else err = c->c.on_script(name, code, c->c.user);
    if (!err) jv_client_script_note(c, NULL);
    jv_log("jarvis: script %s (%u bytes) %s", name, (unsigned)strlen(code), err ? err : "running");
    cJSON *a = msg_new("script_status");
    cJSON_AddStringToObject(a, "name", name);
    cJSON_AddBoolToObject(a, "ok", err == NULL);
    if (err) cJSON_AddStringToObject(a, "error", err);
    jv_lock(c->mu);
    cJSON_AddStringToObject(a, "hash", c->script_hash);
    jv_unlock(c->mu);
    return send_json(c, a);
}

static bool valid_file_name(const char *s)
{
    size_t n = strlen(s);
    if (!n || n > 24 || s[0] < 'a' || s[0] > 'z') return false;
    for (; *s; s++)
        if (!((*s >= 'a' && *s <= 'z') || (*s >= '0' && *s <= '9') || *s == '_')) return false;
    return true;
}

static int b64v(int ch)
{
    return ch >= 'A' && ch <= 'Z' ? ch - 'A' : ch >= 'a' && ch <= 'z' ? ch - 'a' + 26 : ch >= '0' && ch <= '9' ? ch - '0' + 52
           : ch == '+' ? 62 : ch == '/' ? 63 : -1;
}

/* A file from Jarvis (PROTOCOL.md "file"): {name, data (text) or b64 (bytes), sig}, signed like a
   script over "file:<name>" and the bytes' SHA-256, with this connection's nonces. */
static int on_file(jv_client_t *c, const cJSON *j)
{
    const char *name = str_of(j, "name"), *sig = str_of(j, "sig");
    const cJSON *d = cJSON_GetObjectItem(j, "data"), *b = cJSON_GetObjectItem(j, "b64");
    char *bytes = NULL;
    size_t len = 0;
    const char *err = NULL;
    if (cJSON_IsString(b)) {                       /* binary: decode into PSRAM */
        size_t n = strlen(b->valuestring);
        bytes = jv_alloc_big(n / 4 * 3 + 4);
        if (bytes) {
            uint32_t acc = 0;
            int bits = 0;
            for (const char *p = b->valuestring; *p; p++) {
                int v = b64v((unsigned char)*p);
                if (v < 0) continue;
                acc = acc << 6 | (uint32_t)v;
                bits += 6;
                if (bits >= 8) {
                    bits -= 8;
                    bytes[len++] = (char)(acc >> bits);
                }
            }
            bytes[len] = 0;
        } else {
            err = "no memory for the file";
        }
    } else if (cJSON_IsString(d)) {
        len = strlen(d->valuestring);
    }
    const char *data = bytes ? bytes : cJSON_IsString(d) ? d->valuestring : "";
    uint8_t h[32];
    char hash[65], msg[256], mac[65];
    jv_sha256((const uint8_t *)data, len, h);
    for (int i = 0; i < 32; i++) snprintf(hash + 2 * i, 3, "%02x", h[i]);
    snprintf(msg, sizeof msg, "jarvis-script:%s:%s:file:%s:%s", c->snonce, c->cnonce, name, hash);
    jv_hmac_hex(c->key, msg, mac);
    if (err) {
    } else if (!valid_file_name(name)) err = "bad file name";
    else if (!jv_equal(mac, sig)) err = "bad signature";
    else if (!c->c.on_file) err = "this badge keeps no files";
    else err = c->c.on_file(name, data, len, c->c.user);
    free(bytes);
    jv_log("jarvis: file %s (%u bytes) %s", name, (unsigned)len, err ? err : "kept");
    cJSON *a = msg_new("file_status");
    cJSON_AddStringToObject(a, "name", name);
    cJSON_AddBoolToObject(a, "ok", err == NULL);
    if (err) cJSON_AddStringToObject(a, "error", err);
    else cJSON_AddStringToObject(a, "hash", len ? hash : "");
    return send_json(c, a);
}

/* An app (PROTOCOL.md "app"): {name, manifest, sig}, signed like a script over "app:<name>" and the
   manifest's SHA-256. Its files then come as app_data {name, sha, offset, b64}: each file is checked
   against its SHA-256 in the signed manifest before the app uses it, so the pieces need no signature. */
static int send_text(jv_client_t *c, char *reply)
{
    if (!reply) return 0;
    int r = jv_ws_send(&c->ws, JV_WS_TEXT, reply, strlen(reply));
    free(reply);
    return r;
}

static char *app_refusal(const char *name, const char *error)
{
    cJSON *a = msg_new("app_status");
    cJSON_AddStringToObject(a, "name", name);
    cJSON_AddBoolToObject(a, "ok", false);
    cJSON_AddStringToObject(a, "error", error);
    char *s = cJSON_PrintUnformatted(a);
    cJSON_Delete(a);
    return s;
}

static int on_app(jv_client_t *c, const cJSON *j)
{
    const char *name = str_of(j, "name"), *manifest = str_of(j, "manifest"), *sig = str_of(j, "sig");
    uint8_t h[32];
    char hash[65], msg[256], mac[65];
    jv_sha256((const uint8_t *)manifest, strlen(manifest), h);
    jv_sha256_hex(h, hash);
    snprintf(msg, sizeof msg, "jarvis-script:%s:%s:app:%s:%s", c->snonce, c->cnonce, name, hash);
    jv_hmac_hex(c->key, msg, mac);
    jv_log("jarvis: app %s (%u bytes of manifest)", name, (unsigned)strlen(manifest));
    if (!valid_file_name(name)) return send_text(c, app_refusal(name, "bad app name"));
    if (!jv_equal(mac, sig)) return send_text(c, app_refusal(name, "bad signature"));
    if (!c->c.on_app) return send_text(c, app_refusal(name, "this badge takes no apps"));
    return send_text(c, c->c.on_app(name, manifest, c->c.user));
}

static int on_app_data(jv_client_t *c, const cJSON *j)
{
    const char *name = str_of(j, "name"), *sha = str_of(j, "sha"), *b = str_of(j, "b64");
    const cJSON *off = cJSON_GetObjectItem(j, "offset");
    if (!c->c.on_app_data || !cJSON_IsNumber(off) || off->valuedouble < 0)
        return send_text(c, app_refusal(name, "bad app_data"));
    size_t n = strlen(b), len = 0;
    uint8_t *bytes = jv_alloc_big(n / 4 * 3 + 4);
    if (!bytes) return send_text(c, app_refusal(name, "no memory for app_data"));
    uint32_t acc = 0;
    int bits = 0;
    for (const char *p = b; *p; p++) {
        int v = b64v((unsigned char)*p);
        if (v < 0) continue;
        acc = acc << 6 | (uint32_t)v;
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            bytes[len++] = (uint8_t)(acc >> bits);
        }
    }
    char *reply = c->c.on_app_data(name, sha, (size_t)off->valuedouble, bytes, len, c->c.user);
    free(bytes);
    return send_text(c, reply);
}

static int handle_text(jv_client_t *c, const char *text)
{
    cJSON *j = cJSON_Parse(text);
    if (!j) return 0;
    const cJSON *t = cJSON_GetObjectItem(j, "type");
    int r = 0;
    if (cJSON_IsString(t)) {
        const char *type = t->valuestring;
        if (strcmp(type, "status") == 0) {
            const cJSON *p = cJSON_GetObjectItem(j, "phase");
            if (cJSON_IsString(p) && c->c.on_phase) c->c.on_phase(p->valuestring, c->c.user);
        } else if (strcmp(type, "audio_flush") == 0) {
            if (c->c.on_flush) c->c.on_flush(c->c.user);
        } else if (strcmp(type, "cmd") == 0) {
            r = on_cmd(c, j);
        } else if (strcmp(type, "script") == 0) {
            r = on_script(c, j) < 0 ? -1 : 0;
        } else if (strcmp(type, "file") == 0) {
            r = on_file(c, j) < 0 ? -1 : 0;
        } else if (strcmp(type, "app") == 0) {
            r = on_app(c, j) < 0 ? -1 : 0;
        } else if (strcmp(type, "app_data") == 0) {
            r = on_app_data(c, j) < 0 ? -1 : 0;
        } else if (strcmp(type, "script_reply") == 0) {
            const cJSON *id = cJSON_GetObjectItem(j, "id"), *ok = cJSON_GetObjectItem(j, "ok");
            const cJSON *d = cJSON_IsTrue(ok) ? cJSON_GetObjectItem(j, "result") : cJSON_GetObjectItem(j, "error");
            char *dj = d ? cJSON_PrintUnformatted(d) : NULL;
            if (c->c.on_script_reply && cJSON_IsNumber(id))
                c->c.on_script_reply(id->valueint, cJSON_IsTrue(ok), dj ? dj : "null", c->c.user);
            free(dj);
        } else if (strcmp(type, "script_picture") == 0) {     /* a picture for the script's screen */
            const cJSON *w = cJSON_GetObjectItem(j, "w"), *h = cJSON_GetObjectItem(j, "h"), *d = cJSON_GetObjectItem(j, "data");
            if (c->c.on_script_picture && cJSON_IsNumber(w) && cJSON_IsNumber(h) && cJSON_IsString(d))
                c->c.on_script_picture(w->valueint, h->valueint, d->valuestring, c->c.user);
        } else if (strcmp(type, "script_invoke") == 0) {      /* Jarvis runs one of the script's commands */
            const cJSON *id = cJSON_GetObjectItem(j, "id"), *nm = cJSON_GetObjectItem(j, "name");
            const cJSON *d = cJSON_GetObjectItem(j, "args");
            char *dj = d ? cJSON_PrintUnformatted(d) : NULL;
            if (c->c.on_script_invoke && cJSON_IsNumber(id) && cJSON_IsString(nm))
                c->c.on_script_invoke(id->valueint, nm->valuestring, dj ? dj : "null", c->c.user);
            free(dj);
        } else if (strcmp(type, "script_msg") == 0) {
            const cJSON *d = cJSON_GetObjectItem(j, "data");
            char *dj = d ? cJSON_PrintUnformatted(d) : NULL;
            if (c->c.on_script_msg) c->c.on_script_msg(dj ? dj : "null", c->c.user);
            free(dj);
        } else if (strcmp(type, "transcript") == 0 || strcmp(type, "reply") == 0) {
            const cJSON *s = cJSON_GetObjectItem(j, "text");
            if (cJSON_IsString(s) && c->c.on_text) c->c.on_text(type, s->valuestring, c->c.user);
        } else if (strcmp(type, "error") == 0) {
            const cJSON *s = cJSON_GetObjectItem(j, "message");
            jv_log("jarvis: error %s", cJSON_IsString(s) ? s->valuestring : "?");
            if (cJSON_IsString(s) && strncmp(s->valuestring, "replaced", 8) == 0) {
                c->replaced = true;           /* the connection closes next */
                r = -1;
            }
        }
    }
    cJSON_Delete(j);
    return r;
}

static void handle_audio(jv_client_t *c, const uint8_t *d, size_t len)
{
    if (len < 3 || d[0] != 0x02 || !c->c.on_audio) return;
    int16_t pcm[FRAME * 2];
    size_t n = (len - 1) / 2, off = 0;
    while (off < n) {
        size_t k = n - off < FRAME * 2 ? n - off : FRAME * 2;
        for (size_t i = 0; i < k; i++) {
            pcm[i] = (int16_t)(d[1 + 2 * (off + i)] | d[2 + 2 * (off + i)] << 8);
        }
        c->c.on_audio(pcm, k, c->c.user);
        off += k;
    }
}

/* ------------------------------------------------------------------ pairing */
static bool pair(jv_client_t *c)
{
    char code[8];
    snprintf(code, sizeof code, "%06u", (unsigned)(jv_random() % 900000 + 100000));
    if (jv_ws_connect(&c->ws, c->host, c->port, "/helmet", RX_CAP, 4000) < 0) return false;
    cJSON *j = msg_new("pair");
    cJSON_AddStringToObject(j, "node", c->c.node);
    cJSON_AddStringToObject(j, "code", code);
    if (send_json(c, j) < 0) {
        jv_ws_close(&c->ws);
        return false;
    }
    report(c, JV_PAIRING, code);
    bool ok = false;
    uint32_t until = jv_now_ms() + 200000;
    while ((int32_t)(until - jv_now_ms()) > 0) {
        int op;
        uint8_t *d;
        size_t n;
        int r = jv_ws_poll(&c->ws, 500, &op, &d, &n);
        if (r < 0) break;
        if (r == 0 || op != JV_WS_TEXT) continue;
        cJSON *m = cJSON_Parse((char *)d);
        const cJSON *t = cJSON_GetObjectItem(m, "type"), *k = cJSON_GetObjectItem(m, "key");
        const cJSON *dev = cJSON_GetObjectItem(m, "device");
        if (cJSON_IsString(t) && strcmp(t->valuestring, "paired") == 0 && cJSON_IsString(k) && cJSON_IsString(dev)) {
            ok = save_key(c, dev->valuestring, k->valuestring);
        } else if (cJSON_IsString(t) && strcmp(t->valuestring, "error") == 0) {
            const cJSON *s = cJSON_GetObjectItem(m, "message");
            report(c, JV_OFFLINE, cJSON_IsString(s) ? s->valuestring : "pairing refused");
        }
        cJSON_Delete(m);
        if (ok) break;
    }
    jv_ws_close(&c->ws);
    return ok;
}

/* ------------------------------------------------------------------ one connection */
/* The next text message, or NULL (closed / timed out). Valid until the next poll. */
static cJSON *next_json(jv_client_t *c, uint32_t timeout_ms)
{
    for (uint32_t until = jv_now_ms() + timeout_ms; (int32_t)(until - jv_now_ms()) > 0;) {
        int op;
        uint8_t *d;
        size_t n;
        int r = jv_ws_poll(&c->ws, 200, &op, &d, &n);
        if (r < 0) return NULL;
        if (r > 0 && op == JV_WS_TEXT) return cJSON_Parse((char *)d);
    }
    return NULL;
}

static bool is_type(const cJSON *j, const char *type)
{
    const cJSON *t = cJSON_GetObjectItem(j, "type");
    return cJSON_IsString(t) && strcmp(t->valuestring, type) == 0;
}

static const char *str_of(const cJSON *j, const char *name)
{
    const cJSON *v = cJSON_GetObjectItem(j, name);
    return cJSON_IsString(v) ? v->valuestring : "";
}

/* hello -> challenge -> auth -> welcome (server/jarvis/auth.py). The key never crosses the
   network, and nothing else is sent before the server has proved it knows the key. */
static session_end_t handshake(jv_client_t *c)
{
    char cnonce[33], msg[160], mac[65];
    jv_random_hex(cnonce, 16);
    cJSON *h = msg_new("hello");
    cJSON_AddStringToObject(h, "node", c->c.node);
    cJSON_AddStringToObject(h, "fw", c->c.fw);
    jv_lock(c->mu);
    cJSON *caps = cJSON_Parse(c->caps);
    c->caps_dirty = false;
    jv_unlock(c->mu);
    cJSON_AddItemToObject(h, "caps", caps ? caps : cJSON_CreateArray());
    cJSON_AddStringToObject(h, "device", c->device);
    cJSON_AddStringToObject(h, "cnonce", cnonce);
    cJSON_AddStringToObject(h, "codec", "pcm16");
    if (c->c.on_script) {                          /* a node that runs scripts names the one it keeps */
        jv_lock(c->mu);
        cJSON_AddStringToObject(h, "script", c->script_hash);
        if (c->script_note[0]) cJSON_AddStringToObject(h, "script_note", c->script_note);
        jv_unlock(c->mu);
    }
    if (c->c.on_file) {                            /* the files it keeps, so Jarvis sends only what differs */
        jv_lock(c->mu);
        cJSON *f = c->files ? cJSON_Parse(c->files) : NULL;
        jv_unlock(c->mu);
        cJSON_AddItemToObject(h, "files", f ? f : cJSON_CreateObject());
    }
    if (c->c.on_app) {                             /* the apps it keeps */
        jv_lock(c->mu);
        cJSON *a = c->apps ? cJSON_Parse(c->apps) : NULL;
        jv_unlock(c->mu);
        cJSON_AddItemToObject(h, "apps", a ? a : cJSON_CreateObject());
    }
    if (send_json(c, h) < 0) return S_UNREACHABLE;

    cJSON *ch = next_json(c, 5000);
    if (!ch) return S_UNREACHABLE;
    if (is_type(ch, "error")) {
        session_end_t e = strstr(str_of(ch, "message"), "unknown device") ? S_UNKNOWN : S_UNREACHABLE;
        cJSON_Delete(ch);
        return e;
    }
    const char *snonce = str_of(ch, "snonce");
    bool proved = false;
    if (is_type(ch, "challenge") && strlen(snonce) == 32) {
        snprintf(msg, sizeof msg, "jarvis-server:%s:%s", cnonce, snonce);
        jv_hmac_hex(c->key, msg, mac);
        proved = jv_equal(mac, str_of(ch, "proof"));
    }
    if (!proved) {
        cJSON_Delete(ch);
        return S_IMPOSTOR;
    }
    snprintf(msg, sizeof msg, "jarvis-client:%s:%s", snonce, cnonce);
    snprintf(c->cnonce, sizeof c->cnonce, "%s", cnonce);
    snprintf(c->snonce, sizeof c->snonce, "%s", snonce);
    cJSON_Delete(ch);
    jv_hmac_hex(c->key, msg, mac);
    cJSON *a = msg_new("auth");
    cJSON_AddStringToObject(a, "mac", mac);
    if (send_json(c, a) < 0) return S_UNREACHABLE;

    cJSON *w = next_json(c, 5000);
    session_end_t end = S_UNREACHABLE;
    if (w && is_type(w, "welcome")) {
        end = S_DONE;
    } else if (w && is_type(w, "error")) {
        end = S_UNKNOWN;                     /* "bad key": the server has another key for this id */
    }
    cJSON_Delete(w);
    return end;
}

static session_end_t session(jv_client_t *c)
{
    report(c, JV_CONNECTING, c->host);
    if (jv_ws_connect(&c->ws, c->host, c->port, "/helmet", RX_CAP, 4000) < 0) {
        report(c, JV_OFFLINE, "cannot reach Jarvis");
        return S_UNREACHABLE;
    }
    session_end_t hs = handshake(c);
    if (hs != S_DONE) {
        if (hs == S_UNKNOWN) {
            report(c, JV_OFFLINE, "Jarvis does not know this badge. Hold the dot to pair again.");
        } else if (hs == S_IMPOSTOR) {
            jv_log("jarvis: %s could not prove the key: not our Jarvis", c->host);
            report(c, JV_OFFLINE, "a device here pretends to be Jarvis");
        } else {
            report(c, JV_OFFLINE, "no answer from Jarvis");
        }
        jv_ws_close(&c->ws);
        return hs;
    }
    jv_lock(c->mu);
    c->conn++;                               /* answers to the last connection's commands are dropped */
    for (int i = 0; i < ACKS; i++) {
        c->acks[i].used = false;
        free(c->acks[i].text);
        c->acks[i].text = NULL;
    }
    jv_unlock(c->mu);
    c->online = true;
    report(c, JV_ONLINE, c->host);
    c->backoff_ms = 0;
    uint32_t idle_since = jv_now_ms();
    bool first = true;

    for (;;) {
        /* UI requests */
        jv_lock(c->mu);
        bool want = c->want_talk, forget = c->forget;
        c->forget = false;
        if (want && !c->talking) {
            uint64_t pre = (uint64_t)c->c.preroll_ms * RATE / 1000;
            c->rd = c->wr > pre ? c->wr - pre : 0;            /* include the moment before the press */
        }
        jv_unlock(c->mu);
        if (forget) {
            jv_key_erase();
            c->device[0] = c->key[0] = 0;
            break;
        }
        if (flush_outbox(c, first) < 0) break;
        first = false;
        if (want && !c->talking) {
            if (send_turn(c, "start") < 0) break;
            c->talking = true;
        }
        if (c->talking && pump_mic(c, !want) < 0) break;
        if (!want && c->talking) {
            jv_lock(c->mu);
            c->talking = false;
            jv_unlock(c->mu);
            if (send_turn(c, "end") < 0) break;
            idle_since = jv_now_ms();
        }

        int op;
        uint8_t *d;
        size_t n;
        int r = jv_ws_poll(&c->ws, c->talking ? 5 : 10, &op, &d, &n);
        if (r < 0) break;
        if (r > 0) {
            if (op == JV_WS_TEXT) {
                if (handle_text(c, (char *)d) < 0) break;
            } else {
                handle_audio(c, d, n);
            }
            idle_since = jv_now_ms();
        }
        if (c->run_until && (int32_t)(jv_now_ms() - c->run_until) > 0 && !c->talking
            && jv_now_ms() - idle_since > 1500) {
            break;
        }
    }
    if (c->replaced) {
        report(c, JV_OFFLINE, "Another connection of this badge took over. Retrying in a minute.");
    } else if (c->online) {
        report(c, JV_OFFLINE, "connection lost");
    }
    c->online = false;
    jv_lock(c->mu);
    c->talking = false;
    jv_unlock(c->mu);
    jv_ws_close(&c->ws);
    if (c->replaced) {
        c->replaced = false;
        return S_REPLACED;
    }
    return S_DONE;
}

/* Sleep, but wake at once when the wearer asks to pair again. */
static void nap(jv_client_t *c, uint32_t ms)
{
    for (uint32_t until = jv_now_ms() + ms; (int32_t)(until - jv_now_ms()) > 0;) {
        jv_lock(c->mu);
        bool forget = c->forget;
        jv_unlock(c->mu);
        if (forget) return;
        jv_sleep_ms(100);
    }
}

static void step(jv_client_t *c)
{
    jv_lock(c->mu);
    bool forget = c->forget;
    c->forget = false;
    jv_unlock(c->mu);
    if (forget) {                                   /* the wearer asked to pair again */
        jv_key_erase();
        c->device[0] = c->key[0] = 0;
    }
    if (!c->device[0]) load_key(c);
    uint32_t wait = 0;
    if (!jv_net_up()) {                             /* say what is wrong: not Jarvis, the Wi-Fi */
        report(c, JV_OFFLINE, "no Wi-Fi");
        nap(c, 2000);
        return;
    }
    report(c, JV_FINDING, NULL);
    if (!discover(c)) {
        report(c, JV_OFFLINE, "Jarvis not found on this network");
    } else if (!c->device[0]) {
        /* First pairing goes to the first answer; the owner approves the code on that Jarvis. */
        snprintf(c->host, sizeof c->host, "%s", c->hosts[0]);
        c->port = c->ports[0];
        if (!pair(c)) report(c, JV_OFFLINE, "not paired");
        else return;                                            /* connect right away when paired */
    } else {
        session_end_t end = S_UNREACHABLE;
        for (int i = 0; i < c->nhosts; i++) {                   /* until one proves it is our Jarvis */
            snprintf(c->host, sizeof c->host, "%s", c->hosts[i]);
            c->port = c->ports[i];
            end = session(c);
            if (end != S_IMPOSTOR) break;
        }
        if (end == S_UNKNOWN) wait = 60000;                     /* revoked: no point retrying fast */
        if (end == S_REPLACED) wait = 60000;                    /* the same node is live elsewhere: do
                                                                   not fight it for the connection */
    }
    c->backoff_ms = c->backoff_ms ? (c->backoff_ms * 2 > 15000 ? 15000 : c->backoff_ms * 2) : 1000;
    nap(c, wait > c->backoff_ms ? wait : c->backoff_ms);
}

void jv_client_run(jv_client_t *c)
{
    for (;;) step(c);
}

void jv_client_run_for(jv_client_t *c, uint32_t ms)
{
    c->run_until = jv_now_ms() + ms;
    while ((int32_t)(jv_now_ms() - c->run_until) < 0) step(c);
}
