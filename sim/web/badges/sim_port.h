/*
 * The web simulator's platform layer for the badge firmware compiled to WebAssembly: time comes
 * from the page (each step passes the page clock), logs go to the browser console, and the page
 * supplies everything a radio or a network would. Single-threaded: the page calls in turn.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#define SIM_EXPORT(name) __attribute__((export_name(#name))) name
#define SIM_IMPORT(name) __attribute__((import_module("sim"), import_name(#name)))

extern uint32_t sim_now;          /* page clock, ms */
extern int64_t preview_now_us;    /* esp_timer_get_time() in the UI code */

SIM_IMPORT(log) void sim_js_log(const char *text);

#include <stdarg.h>
void sim_vlog(const char *fmt, va_list ap);

void sim_set_now(uint32_t now_ms);
uint32_t sim_random(void);
/* A separate stream for the faults panel's radio losses (seeded with sim_seed too). */
uint32_t sim_random_loss(void);
char *sim_scratch(int i);   /* 4 x 512 bytes the page writes strings and packets into */
