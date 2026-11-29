/* What jv_app_fs.c (jv_port.h's app storage on POSIX files) needs from the platform.
   SPDX-License-Identifier: Apache-2.0 */
#pragma once

#include <stdbool.h>

/* The folder the apps' files live in; NULL or "" when there is none (no storage). */
const char *jv_app_fs_root(void);

/* Around each write, remove or rename (on: before, off: after). */
void jv_app_fs_writing(bool on);

/* Run fn(arg) where flash may be read, and wait for it. false: it could not run. */
bool jv_app_fs_call(void (*fn)(void *arg), void *arg);
