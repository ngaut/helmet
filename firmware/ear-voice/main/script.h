/*
 * The badge's Lua script (firmware/common/badge_script) wired to Jarvis and the screen.
 *
 *   - Jarvis sends a signed script (jv_client on_script); it runs at once and is kept, and runs
 *     again after a restart. hello tells Jarvis which script runs (its SHA-256).
 *   - The firmware's events go to the script (phase, link, text, visor, Jarvis's script_msg); the
 *     script's send() goes to Jarvis as script_event.
 *   - What the script asks for (face, side lighting) is read by the screen (ui_helloapp.c), which
 *     also runs the script's timers (script_tick).
 *
 * Portable: the badge, the PC test badge (tests/host/badge_sim.c) and the web simulator.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>

#include "jv_client.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Before jv_client_run: the kept script (if any) is loaded at the first script_tick. */
void script_init(jv_client_t *client);

/* jv_config_t callbacks. */
const char *script_on_script(const char *name, const char *code, void *user);
void script_on_message(const char *data_json, void *user);

/* An event for the script: args_json is a JSON array of its arguments. Any thread. */
void script_event(const char *event, const char *args_json);

/* The visor as the receiver reports it: an event for the script when it changes. Any thread. */
void script_visor(bool online, bool open, bool moving);

/* Run the script's events and timers: every ~10-50 ms, from the screen's task. */
void script_tick(void);

/* What the script holds. false = it leaves it to the firmware. */
bool script_face(char mood[16]);
bool script_light(int *style, int *glow);

#ifdef __cplusplus
}
#endif
