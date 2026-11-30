/* Videos in a badge app (media_video.h). SPDX-License-Identifier: Apache-2.0 */
#include "media_video.h"

#include <string.h>

static uint32_t le32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

const char *media_video_parse(const uint8_t *head, size_t file_len, media_video_t *out)
{
    memset(out, 0, sizeof *out);
    if (file_len < MEDIA_VIDEO_HEADER || memcmp(head, "VID1", 4)) return "not a video (the app builder converts them)";
    if (file_len > UINT32_MAX) return "a video is at most 4 GB";
    media_video_t v = {.w = head[4] | head[5] << 8, .h = head[6] | head[7] << 8, .frames = le32(head + 8),
                       .frame_us = le32(head + 12), .audio_at = le32(head + 16), .audio_len = le32(head + 20),
                       .size = (uint32_t)file_len};
    if (v.w < 1 || v.h < 1 || v.w > MEDIA_VIDEO_MAX_SIDE || v.h > MEDIA_VIDEO_MAX_SIDE)
        return "a video is at most 240 x 240";
    if (v.frames < 1 || v.frames > MEDIA_VIDEO_MAX_FRAMES) return "a video has 1 to 18000 frames";
    if (v.frame_us < MEDIA_VIDEO_MIN_FRAME_US || v.frame_us > 10 * 1000000) return "a video shows 0.1 to 30 frames a second";
    size_t frames_at = MEDIA_VIDEO_HEADER + ((size_t)v.frames + 1) * 4;
    if (frames_at > file_len) return "a damaged video (cut short)";
    if (v.audio_len && (v.audio_at < frames_at || v.audio_at > file_len || v.audio_len > file_len - v.audio_at))
        return "a damaged video (its sound is outside the file)";
    *out = v;
    return NULL;
}

const char *media_video_index(const media_video_t *v, uint32_t *index, size_t *largest)
{
    uint32_t start = MEDIA_VIDEO_HEADER + (v->frames + 1) * 4;
    uint32_t end = v->audio_len ? v->audio_at : v->size;
    *largest = 0;
    for (uint32_t i = 0; i <= v->frames; i++) index[i] = le32((const uint8_t *)&index[i]);
    if (index[0] != start || index[v->frames] > end) return "a damaged video (its index, or cut short)";
    for (uint32_t i = 0; i < v->frames; i++) {
        if (index[i + 1] <= index[i]) return "a damaged video (its index)";
        size_t n = index[i + 1] - index[i];
        if (n > MEDIA_VIDEO_MAX_FRAME) return "a video frame is at most 128 KB";
        if (n > *largest) *largest = n;
    }
    return NULL;
}

uint32_t media_video_ms(const media_video_t *v)
{
    return (uint32_t)(((uint64_t)v->frames * v->frame_us + 999) / 1000);
}

uint32_t media_video_frame_at(const media_video_t *v, uint32_t ms, bool loop)
{
    uint64_t f = (uint64_t)ms * 1000 / v->frame_us;
    if (loop) return (uint32_t)(f % v->frames);
    return f >= v->frames ? v->frames - 1 : (uint32_t)f;
}
