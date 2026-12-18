/*
 * Apps Jarvis installs on the badge (PROTOCOL.md "app"): many files (Lua modules, pictures, data)
 * that a program runs as one with app(name) (badge_script.h).
 *
 * Kept with jv_port.h's app storage, content-addressed, so an update sends only the files that
 * changed and a file two apps share is kept once:
 *
 *   <name>.json          the app's manifest, as Jarvis signed it: {name, version, memory_kb,
 *                        files: {path: {size, sha256}}}
 *   blobs/<sha[0:32]>    a file, by the first half of its SHA-256 (FAT names stop at 64)
 *   blobs/<...>.part     one still arriving (an install picks up where it stopped, also after
 *                        a restart)
 *
 * An install: Jarvis sends the manifest (app), the badge answers which files it lacks
 * (app_need), Jarvis sends them in pieces (app_data, each answered by app_ack), each file is
 * checked against its SHA-256 as it completes, and the manifest is written last (app_status):
 * until then the old version, if any, is what runs. Files no manifest names are then removed.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stddef.h>
#include <stdint.h>

#include "jv_client.h"

/* At start, from a task that may write flash (the network task's, or main): finishes what a
   restart interrupted and tells the client the apps kept. */
void apps_init(jv_client_t *client);

/* jv_config_t's on_app and on_app_data (the network task). */
char *apps_on_app(const char *name, const char *manifest, void *user);
char *apps_on_data(const char *name, const char *sha, size_t offset, const uint8_t *data, size_t len, void *user);

/* For the running program, from any task: the memory the app asks for (KB, 0 = the default; -1:
   no such app), and one of its files (malloc'd, a NUL after it; NULL: none). */
int apps_memory_kb(const char *name);
char *apps_file(const char *app, const char *path, size_t *len);
/* n bytes of the app's file from offset into buf: how many were read, -1 when there is no such
   file; buf NULL: its size. */
long apps_read(const char *app, const char *path, size_t offset, void *buf, size_t n);
