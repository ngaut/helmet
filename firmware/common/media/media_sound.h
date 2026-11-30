/*
 * Sounds in a badge app (badge_script: sound.play), and a small mixer for them.
 *
 * Format: WAV, mono, 16 kHz (the speaker's rate), either IMA ADPCM (format 0x11: 4 bits a sample,
 * 8 KB a second, blocks of 256 bytes, each starting afresh) or 16-bit PCM. The Mac's app builder
 * converts every sound (MP3, M4A, WAV of any rate...) to IMA ADPCM. Decoding costs a few
 * instructions a sample, so the whole file stays as it is in memory and is decoded as it plays.
 *
 * The mixer plays up to MEDIA_MIXER_VOICES sounds at once, each with its volume, looping or not,
 * and adds them to what the caller already has in its buffer (a melody). Not thread-safe: the
 * caller locks. Portable C. SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    MEDIA_SOUND_RATE = 16000,
    MEDIA_SOUND_PCM = 1,
    MEDIA_SOUND_IMA = 0x11,
    MEDIA_MIXER_VOICES = 4,
};

typedef struct {
    int format;                     /* MEDIA_SOUND_PCM or MEDIA_SOUND_IMA */
    const uint8_t *data;            /* the "data" chunk */
    size_t len;
    uint32_t samples;
    uint16_t block_align, block_samples;   /* IMA: bytes and samples a block */
} media_sound_t;

/* Read a WAV file's header. NULL, or why the badge cannot play it (a static string). */
const char *media_sound_parse(const uint8_t *file, size_t len, media_sound_t *out);

typedef struct {
    int id;                         /* 0 = free */
    void *file;                     /* owned: released when the voice ends */
    media_sound_t s;
    uint32_t at;                    /* samples played (from the start again when it loops) */
    uint64_t played;                /* samples rendered since it started (loops and all) */
    int predictor, index, nibble;   /* IMA decoder state */
    const uint8_t *p;
    int gain;                       /* volume, 0..256 */
    bool loop;
} media_voice_t;

typedef struct {
    media_voice_t v[MEDIA_MIXER_VOICES];
    int next_id;
    int master;                     /* 0..256: all voices (the speaker's headroom) */
    void (*release)(void *file);    /* frees a voice's file */
} media_mixer_t;

void media_mixer_init(media_mixer_t *m, int master, void (*release)(void *file));

/* Play `file` (len bytes, taken over: released when it ends, or at once on an error) at volume
   0..100. Returns its id (> 0), or 0 with *why. */
int media_mixer_play(media_mixer_t *m, void *file, size_t len, int volume, bool loop, const char **why);

/* Stop the sound `id` (0: all). The ids stopped go to done[] like ended ones; returns how many. */
int media_mixer_stop(media_mixer_t *m, int id, int done[MEDIA_MIXER_VOICES]);

bool media_mixer_active(const media_mixer_t *m);
bool media_mixer_playing(const media_mixer_t *m, int id);

/* How many samples of the sound `id` were rendered since it started (counting every loop), -1
   when it is not playing. */
int64_t media_mixer_played(const media_mixer_t *m, int id);

/* Add n samples of every voice to out (clipped). The ids that ended go to done[]; returns how
   many. */
int media_mixer_render(media_mixer_t *m, int16_t *out, size_t n, int done[MEDIA_MIXER_VOICES]);

#ifdef __cplusplus
}
#endif
