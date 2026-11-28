/* See sim_port.h. SPDX-License-Identifier: Apache-2.0 */
#include "sim_port.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>


uint32_t sim_now;
int64_t preview_now_us;
static uint32_t s_seed = 0x9e3779b9u;
static uint32_t s_loss_seed = 0x85ebca6bu;

void sim_set_now(uint32_t now_ms)
{
    sim_now = now_ms;
    preview_now_us = (int64_t)now_ms * 1000 + 1000;
}

__attribute__((export_name("sim_seed"))) void sim_seed(uint32_t seed)
{
    s_seed = seed ? seed : 1;
    s_loss_seed = (seed ^ 0x85ebca6bu) ? (seed ^ 0x85ebca6bu) : 1;
}

uint32_t sim_random(void)
{
    s_seed ^= s_seed << 13;     /* xorshift32: the page seeds it from crypto.getRandomValues */
    s_seed ^= s_seed >> 17;
    s_seed ^= s_seed << 5;
    return s_seed;
}

uint32_t sim_random_loss(void)
{
    s_loss_seed ^= s_loss_seed << 13;   /* the same xorshift32, its own state: injected radio
                                           losses never move the firmware's own random numbers */
    s_loss_seed ^= s_loss_seed >> 17;
    s_loss_seed ^= s_loss_seed << 5;
    return s_loss_seed;
}

void sim_vlog(const char *fmt, va_list ap)
{
    char line[256];
    vsnprintf(line, sizeof line, fmt, ap);
    sim_js_log(line);
}

void sim_logf(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    sim_vlog(fmt, ap);
    va_end(ap);
}

/* Scratch memory the page writes strings and packets into before a call. */
static char s_scratch[4][512];
__attribute__((export_name("sim_scratch"))) char *sim_scratch(int i)
{
    return s_scratch[i & 3];
}
