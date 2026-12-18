/*
 * Videos in a badge app (badge_script: video.play, gfx.video). The Mac's app builder converts every
 * video (MP4, MOV...) to this format and keeps its name:
 *
 *   header    32 bytes: "VID1", width, height (uint16), frames, frame_us (how long each frame
 *             shows), audio_at, audio_len (uint32; audio_len 0: silent), 8 zero bytes; all little
 *             endian
 *   index     frames + 1 offsets (uint32) from the start of the file: frame i is the bytes
 *             [index[i], index[i + 1])
 *   frames    baseline JPEG, each width x height
 *   audio     a sound media_sound.h plays (IMA ADPCM), as long as the frames
 *
 * The file stays in flash: the player reads the index once and then one frame at a time. Portable
 * C. SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    MEDIA_VIDEO_HEADER = 32,
    MEDIA_VIDEO_MAX_SIDE = 240,                    /* the screen */
    MEDIA_VIDEO_MAX_FRAMES = 30 * 600,             /* 10 minutes at 30 frames a second */
    MEDIA_VIDEO_MAX_FRAME = 128 * 1024,            /* bytes of one frame's JPEG */
    MEDIA_VIDEO_MIN_FRAME_US = 1000000 / 30,
};

typedef struct {
    int w, h;
    uint32_t frames, frame_us;
    uint32_t audio_at, audio_len;
    uint32_t size;                                 /* the file's bytes */
} media_video_t;

/* Read the header of a file of file_len bytes (head: its first MEDIA_VIDEO_HEADER bytes). NULL, or
   why the badge cannot play it (a static string). */
const char *media_video_parse(const uint8_t *head, size_t file_len, media_video_t *out);

/* Check the index (frames + 1 offsets, as read from the file; turned to the CPU's order in place:
   the frames in order, inside the file, before the sound) and find the largest frame. NULL, or why
   it is damaged. */
const char *media_video_index(const media_video_t *v, uint32_t *index, size_t *largest);

/* The frame to show at ms into the video (looping: from the start again; not: the last one). */
uint32_t media_video_frame_at(const media_video_t *v, uint32_t ms, bool loop);

/* How long the video lasts, in ms. */
uint32_t media_video_ms(const media_video_t *v);

#ifdef __cplusplus
}
#endif
