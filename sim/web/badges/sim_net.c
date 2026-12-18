/*
 * The discovery socket of jv_client.c in the web simulator (see sim_net.h). A broadcast
 * {"type":"discover"} is answered at once with {"type":"here","port":<Jarvis's port>} from the
 * page's own host, as Jarvis's UDP discovery would; select() waits (Asyncify) when nothing is
 * queued, so the client's discovery window takes its real time without blocking the page.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <arpa/inet.h>
#include <netinet/in.h>
#include <stdio.h>
#include <string.h>
#include <sys/select.h>
#include <sys/socket.h>

#include "jv_port.h"
#include "sim_port.h"

#define FAKE_FD 900

SIM_IMPORT(jarvis_port) int js_jarvis_port(void);

static char reply[128];
static int reply_len;

int socket(int domain, int type, int protocol)
{
    (void)domain; (void)type; (void)protocol;
    reply_len = 0;
    return FAKE_FD;
}

int setsockopt(int fd, int level, int name, const void *value, unsigned int len)
{
    (void)fd; (void)level; (void)name; (void)value; (void)len;
    return 0;
}

ssize_t sendto(int fd, const void *buf, size_t len, int flags, const struct sockaddr *to, unsigned int tolen)
{
    (void)flags; (void)to; (void)tolen;
    if (fd != FAKE_FD) return -1;
    if (len && strstr((const char *)buf, "\"discover\"") && js_jarvis_port() > 0) {   /* 0: no network */
        reply_len = snprintf(reply, sizeof reply, "{\"v\":1,\"type\":\"here\",\"port\":%d}", js_jarvis_port());
    }
    return (ssize_t)len;
}

ssize_t recvfrom(int fd, void *buf, size_t len, int flags, struct sockaddr *from, unsigned int *fromlen)
{
    (void)flags;
    if (fd != FAKE_FD || !reply_len) return -1;
    size_t n = (size_t)reply_len < len ? (size_t)reply_len : len;
    memcpy(buf, reply, n);
    reply_len = 0;
    if (from && fromlen && *fromlen >= sizeof(struct sockaddr_in)) {
        struct sockaddr_in *in = (struct sockaddr_in *)from;
        memset(in, 0, sizeof *in);
        in->sin_family = AF_INET;
        inet_pton(AF_INET, "127.0.0.1", &in->sin_addr);       /* the page's host, see sim_ws.c */
        *fromlen = sizeof *in;
    }
    return (ssize_t)n;
}

int sim_net_select(int n, fd_set *rd, fd_set *wr, fd_set *ex, struct timeval *tv)
{
    (void)n; (void)wr; (void)ex;
    if (reply_len) return 1;
    if (rd) FD_ZERO(rd);
    jv_sleep_ms(tv ? (uint32_t)(tv->tv_sec * 1000 + tv->tv_usec / 1000) : 100);
    return 0;
}

int sim_net_close(int fd)
{
    (void)fd;
    reply_len = 0;
    return 0;
}
