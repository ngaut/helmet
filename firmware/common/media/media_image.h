/*
 * Pictures in a badge app (firmware/common/badge_script: gfx.image). Two formats, told apart by
 * their first bytes, whatever the file is called (the Mac's app builder converts every picture to
 * one of them and keeps its name):
 *
 *   JPEG     baseline (not progressive), any size: opaque pictures, backgrounds, photos. Scaled
 *            down by 1/2, 1/4 or 1/8 when larger than the limits.
 *   sprite   "SPR1", width and height (uint16, little endian), flags (bit 0: alpha follows), three
 *            zero bytes; then width * height RGB565 pixels (uint16, little endian); then, with
 *            alpha, width * height bytes of coverage (0 clear .. 255 solid): pictures with
 *            transparent parts.
 *
 * Pixels come out as RGB565 in the CPU's order (the badge's gfx frame buffer). Portable C.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    MEDIA_IMAGE_MAX_SIDE = 1024,                   /* pixels, either side */
    MEDIA_IMAGE_MAX_PIXELS = 256 * 1024,           /* width * height (512 KB of RGB565) */
};

typedef struct {
    int w, h;
    uint16_t *px;                                  /* w * h, rows top to bottom */
    uint8_t *alpha;                                /* w * h after px in the same block, or NULL: opaque */
} media_image_t;

/* The picture's size without decoding it (a JPEG: before any scaling). false: not one of ours. */
bool media_image_size(const uint8_t *data, size_t len, int *w, int *h);

/* Decode into one block from mem(NULL, n, u) (free it with mem(out->px, 0, u)). NULL, or why it
   could not (a static string; then nothing is held). */
typedef void *(*media_mem_fn)(void *p, size_t n, void *u);
const char *media_image_decode(const uint8_t *data, size_t len, media_mem_fn mem, void *u, media_image_t *out);

/* A baseline JPEG of exactly w x h into px (w * h, not cleared first): a video's frames. NULL, or
   why not. */
const char *media_image_decode_into(const uint8_t *data, size_t len, uint16_t *px, int w, int h);

#ifdef __cplusplus
}
#endif
