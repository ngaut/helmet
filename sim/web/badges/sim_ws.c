/*
 * jv_ws.h for the web simulator: the badge's WebSocket API on the browser's WebSocket. A page
 * cannot open a TCP socket, so the frames are the browser's (jv_ws.c does the RFC 6455 framing on
 * the badge and has its own host tests); everything above this API, jv_client.c, is the firmware's.
 * Waiting (connect, poll) is done with Asyncify: the call returns to the page, which resumes the
 * client when a message arrives or the time is up.
 * The page connects to the server it was loaded from (discovery answers 127.0.0.1, see sim_net.c).
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdlib.h>
#include <string.h>

#include "jv_ws.h"
#include "sim_port.h"

SIM_IMPORT(ws_open) int js_ws_open(const char *host, int port, const char *path);
SIM_IMPORT(ws_wait_open) int js_ws_wait_open(int h, uint32_t timeout_ms);          /* async */
SIM_IMPORT(ws_send) int js_ws_send(int h, int opcode, const void *data, size_t len);
SIM_IMPORT(ws_recv) int js_ws_recv(int h, void *buf, size_t cap, int *opcode);
SIM_IMPORT(ws_wait) int js_ws_wait(int h, uint32_t timeout_ms);                    /* async */
SIM_IMPORT(ws_close) void js_ws_close(int h);

int jv_ws_connect(jv_ws_t *ws, const char *host, uint16_t port, const char *path, size_t rx_cap, uint32_t timeout_ms)
{
    memset(ws, 0, sizeof *ws);
    ws->fd = -1;
    ws->rx = malloc(rx_cap + 1);
    if (!ws->rx) return -1;
    ws->rx_cap = rx_cap;
    int h = js_ws_open(host, port, path);
    if (h < 0 || !js_ws_wait_open(h, timeout_ms)) {
        if (h >= 0) js_ws_close(h);
        free(ws->rx);
        ws->rx = NULL;
        return -1;
    }
    ws->fd = h;
    return 0;
}

int jv_ws_send(jv_ws_t *ws, int opcode, const void *data, size_t len)
{
    if (ws->fd < 0) return -1;
    return js_ws_send(ws->fd, opcode, data, len);
}

int jv_ws_poll(jv_ws_t *ws, uint32_t timeout_ms, int *opcode, uint8_t **data, size_t *len)
{
    if (ws->fd < 0) return -1;
    for (int pass = 0; pass < 2; pass++) {
        int op = 0;
        int n = js_ws_recv(ws->fd, ws->rx, ws->rx_cap, &op);
        if (n == -2) return -1;                       /* closed */
        if (n == -3) return -1;                       /* a frame larger than rx_cap: as jv_ws.c */
        if (n >= 0) {
            ws->rx[n] = 0;                            /* text frames are NUL-terminated in place */
            *opcode = op;
            *data = ws->rx;
            *len = (size_t)n;
            return 1;
        }
        if (pass == 0 && !js_ws_wait(ws->fd, timeout_ms)) return 0;
    }
    return 0;
}

void jv_ws_close(jv_ws_t *ws)
{
    if (ws->fd >= 0) js_ws_close(ws->fd);
    ws->fd = -1;
    free(ws->rx);
    ws->rx = NULL;
}
