/*
 * Force-included into jv_client.c for the web simulator (-include sim_net.h): the UDP calls of
 * its discovery go to sim_net.c, where the page answers like Jarvis's discovery service does.
 * A browser has no UDP; everything else in jv_client.c is unchanged.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once
#include <stddef.h>
#include <sys/select.h>
#include <sys/types.h>
#include <unistd.h>

int sim_net_select(int n, fd_set *rd, fd_set *wr, fd_set *ex, struct timeval *tv);
int sim_net_close(int fd);
#define select sim_net_select
#define close sim_net_close

struct sockaddr;
#ifndef SO_BROADCAST
#define SO_BROADCAST 6
#endif
int socket(int domain, int type, int protocol);
int setsockopt(int fd, int level, int name, const void *value, unsigned int len);
ssize_t sendto(int fd, const void *buf, size_t len, int flags, const struct sockaddr *to, unsigned int tolen);
ssize_t recvfrom(int fd, void *buf, size_t len, int flags, struct sockaddr *from, unsigned int *fromlen);
