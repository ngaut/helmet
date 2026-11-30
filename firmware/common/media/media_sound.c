/* Sounds in a badge app and their mixer (media_sound.h). SPDX-License-Identifier: Apache-2.0 */
#include "media_sound.h"

#include <string.h>

static uint32_t le32(const uint8_t *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }
static uint16_t le16(const uint8_t *p) { return (uint16_t)(p[0] | p[1] << 8); }

const char *media_sound_parse(const uint8_t *file, size_t len, media_sound_t *out)
{
    memset(out, 0, sizeof *out);
    if (len < 12 || memcmp(file, "RIFF", 4) || memcmp(file + 8, "WAVE", 4)) return "not a WAV file";
    bool fmt = false;
    uint32_t fact = 0;
    uint16_t channels = 0, bits = 0;
    uint32_t rate = 0;
    for (size_t at = 12; at + 8 <= len;) {
        uint32_t size = le32(file + at + 4);
        const uint8_t *body = file + at + 8;
        size_t room = len - at - 8;
        if (!memcmp(file + at, "fmt ", 4) && size >= 16 && room >= 16) {
            out->format = le16(body);
            channels = le16(body + 2);
            rate = le32(body + 4);
            out->block_align = le16(body + 12);
            bits = le16(body + 14);
            if (out->format == MEDIA_SOUND_IMA && size >= 20 && room >= 20) out->block_samples = le16(body + 18);
            fmt = true;
        } else if (!memcmp(file + at, "fact", 4) && size >= 4 && room >= 4) {
            fact = le32(body);
        } else if (!memcmp(file + at, "data", 4)) {
            out->data = body;
            out->len = size < room ? size : room;
            break;
        }
        if (size > len) break;
        at += 8 + size + (size & 1);
    }
    if (!fmt || !out->data) return "a WAV file without its format or its data";
    if (channels != 1 || rate != MEDIA_SOUND_RATE) return "not mono at 16 kHz (the app builder converts sounds)";
    if (out->format == MEDIA_SOUND_PCM && bits == 16) {
        out->samples = (uint32_t)(out->len / 2);
    } else if (out->format == MEDIA_SOUND_IMA && bits == 4 && out->block_align > 4 &&
               out->block_samples == (out->block_align - 4) * 2 + 1) {
        uint32_t blocks = (uint32_t)(out->len / out->block_align), rest = (uint32_t)(out->len % out->block_align);
        uint32_t most = blocks * out->block_samples + (rest > 4 ? (rest - 4) * 2 + 1 : 0);
        out->samples = fact && fact < most ? fact : most;
    } else {
        return "neither IMA ADPCM nor 16-bit PCM (the app builder converts sounds)";
    }
    return out->samples ? NULL : "a sound with no samples";
}

/* ---------------------------------------------------------------- IMA ADPCM */
static const int16_t STEP[89] = {
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97,
    107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
    876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871,
    5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623,
    27086, 29794, 32767};
static const int8_t INDEX[16] = {-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8};

static int ima_step(media_voice_t *v, int code)
{
    int step = STEP[v->index], diff = step >> 3;
    if (code & 4) diff += step;
    if (code & 2) diff += step >> 1;
    if (code & 1) diff += step >> 2;
    v->predictor += code & 8 ? -diff : diff;
    if (v->predictor > 32767) v->predictor = 32767;
    if (v->predictor < -32768) v->predictor = -32768;
    v->index += INDEX[code];
    if (v->index < 0) v->index = 0;
    if (v->index > 88) v->index = 88;
    return v->predictor;
}

/* The voice's next sample; false at its end. */
static bool next_sample(media_voice_t *v, int *out)
{
    if (v->at >= v->s.samples) return false;
    if (v->s.format == MEDIA_SOUND_PCM) {
        *out = (int16_t)le16(v->s.data + 2 * v->at++);
        return true;
    }
    uint32_t in_block = v->at % v->s.block_samples;
    if (!in_block) {                                   /* a block: its header is the first sample */
        v->p = v->s.data + (size_t)(v->at / v->s.block_samples) * v->s.block_align;
        v->predictor = (int16_t)le16(v->p);
        v->index = v->p[2] > 88 ? 88 : v->p[2];
        v->p += 4;
        v->nibble = 0;
        v->at++;
        *out = v->predictor;
        return true;
    }
    int code = v->nibble ? *v->p++ >> 4 : *v->p & 15;
    v->nibble ^= 1;
    v->at++;
    *out = ima_step(v, code);
    return true;
}

/* ---------------------------------------------------------------- the mixer */
void media_mixer_init(media_mixer_t *m, int master, void (*release)(void *file))
{
    memset(m, 0, sizeof *m);
    m->master = master;
    m->release = release;
    m->next_id = 1;
}

static void end_voice(media_mixer_t *m, media_voice_t *v)
{
    if (v->file && m->release) m->release(v->file);
    memset(v, 0, sizeof *v);
}

int media_mixer_play(media_mixer_t *m, void *file, size_t len, int volume, bool loop, const char **why)
{
    media_sound_t s;
    *why = media_sound_parse(file, len, &s);
    media_voice_t *v = NULL;
    for (int i = 0; i < MEDIA_MIXER_VOICES && !*why && !v; i++)
        if (!m->v[i].id) v = &m->v[i];
    if (!*why && !v) *why = "4 sounds at once at most";
    if (*why) {
        if (m->release) m->release(file);
        return 0;
    }
    memset(v, 0, sizeof *v);
    v->id = m->next_id++;
    if (m->next_id > 0x3fffffff) m->next_id = 1;
    v->file = file;
    v->s = s;
    v->gain = (volume < 0 ? 0 : volume > 100 ? 100 : volume) * 256 / 100;
    v->loop = loop;
    return v->id;
}

int media_mixer_stop(media_mixer_t *m, int id, int done[MEDIA_MIXER_VOICES])
{
    int n = 0;
    for (int i = 0; i < MEDIA_MIXER_VOICES; i++) {
        if (!m->v[i].id || (id && m->v[i].id != id)) continue;
        done[n++] = m->v[i].id;
        end_voice(m, &m->v[i]);
    }
    return n;
}

bool media_mixer_active(const media_mixer_t *m)
{
    for (int i = 0; i < MEDIA_MIXER_VOICES; i++)
        if (m->v[i].id) return true;
    return false;
}

bool media_mixer_playing(const media_mixer_t *m, int id)
{
    for (int i = 0; i < MEDIA_MIXER_VOICES; i++)
        if (id && m->v[i].id == id) return true;
    return false;
}

int64_t media_mixer_played(const media_mixer_t *m, int id)
{
    for (int i = 0; i < MEDIA_MIXER_VOICES; i++)
        if (id && m->v[i].id == id) return (int64_t)m->v[i].played;
    return -1;
}

int media_mixer_render(media_mixer_t *m, int16_t *out, size_t n, int done[MEDIA_MIXER_VOICES])
{
    int ended = 0;
    for (int i = 0; i < MEDIA_MIXER_VOICES; i++) {
        media_voice_t *v = &m->v[i];
        if (!v->id) continue;
        int gain = v->gain * m->master;                /* 1 << 16 = full scale */
        size_t k = 0;
        for (; k < n; k++) {
            int x;
            if (!next_sample(v, &x)) {
                if (!v->loop) break;
                v->at = 0;                             /* (an IMA block starts afresh: no state to reset) */
                if (!next_sample(v, &x)) break;
            }
            int32_t y = out[k] + (int32_t)(((int64_t)x * gain) >> 16);
            out[k] = (int16_t)(y > 32767 ? 32767 : y < -32768 ? -32768 : y);
        }
        v->played += k;
        if (v->at >= v->s.samples && !v->loop) {
            done[ended++] = v->id;
            end_voice(m, v);
        }
    }
    return ended;
}
