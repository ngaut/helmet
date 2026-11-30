/* See voice.h. SPDX-License-Identifier: Apache-2.0 */
#include "voice.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_log.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdgoods_lcd.h"
#include "sugarat_audio.h"

#include "head.h"
#include "jv_port.h"
#include "visor.h"
#include "apps.h"
#include "script.h"
#include "cJSON.h"
#include "media_sound.h"

static const char *TAG = "voice";

#define BASE_CAPS "\"face\",\"battery\""

#define PEAK 9000                     /* the badge's amplifier clips above about a quarter of full scale */
#define GAIN_RECOVER (1.0f / 6400)    /* about 0.4 s to recover after a loud peak */

static jv_client_t *s_client;
static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;
static voice_snapshot_t s_snap;
static float s_gain = 1.0f;
static int16_t s_prev[2];
static jv_mutex_t *s_audio_mu;          /* sugarat_audio_stream_write: one writer at a time */
static volatile int s_battery = -1;

/* A script's melody (voice_play_notes), fed to the speaker by voice_audio_pump(). */
static struct {
    struct { uint16_t freq, ms; uint8_t vol; } notes[64];
    int n, i;                           /* notes, the one playing (i == n: done) */
    uint32_t at;                        /* samples into it */
    float phase;
    int16_t chunk[320];
    size_t chunk_len, chunk_at;         /* generated, not yet accepted by the stream */
} s_tune;

/* An app's sounds (sound.play), mixed with the melody by voice_audio_pump(). While they play, the
   speaker's queue is kept short (SOUND_AHEAD), so a sound starts within about that long. */
static media_mixer_t s_mixer;
static void sound_free(void *file) { free(file); }
#define SOUND_AHEAD 4000                /* samples: 250 ms (the stream starts once 200 ms are queued) */

static const char *MOODS[] = {"neutral", "happy", "sad", "angry", "surprised", "sleepy", "thinking", "love"};

/* An event for the script with string arguments (JSON-escaped by cJSON). */
static void script_strings(const char *event, const char *a, const char *b)
{
    cJSON *arr = cJSON_CreateArray();
    cJSON_AddItemToArray(arr, cJSON_CreateString(a));
    if (b) cJSON_AddItemToArray(arr, cJSON_CreateString(b));
    char *s = cJSON_PrintUnformatted(arr);
    cJSON_Delete(arr);
    if (s) script_event(event, s);
    free(s);
}

static void on_link(jv_link_t link, const char *detail, void *user)
{
    static const char *const LINKS[] = {"finding", "pairing", "connecting", "online", "offline"};
    script_strings("link", LINKS[link], detail);
    taskENTER_CRITICAL(&s_lock);
    s_snap.link = link;
    snprintf(s_snap.detail, sizeof s_snap.detail, "%s", detail);
    if (link != JV_ONLINE) {
        s_snap.phase = VOICE_IDLE;
    }
    taskEXIT_CRITICAL(&s_lock);
    ESP_LOGI(TAG, "link %d %s", link, detail);
    if (link == JV_ONLINE) {
        esp_wifi_set_ps(WIFI_PS_NONE);       /* no modem-sleep delays, and no amplifier hum */
    } else if (link == JV_OFFLINE && !visor_active()) {
        esp_wifi_set_ps(WIFI_PS_MIN_MODEM);      /* not while driving the visor: see visor.c */
    }
}

static void on_phase(const char *phase, void *user)
{
    voice_phase_t p = VOICE_IDLE;
    if (strcmp(phase, "listening") == 0) p = VOICE_LISTENING;
    else if (strcmp(phase, "thinking") == 0) p = VOICE_THINKING;
    else if (strcmp(phase, "speaking") == 0) p = VOICE_SPEAKING;
    taskENTER_CRITICAL(&s_lock);
    s_snap.phase = p;
    taskEXIT_CRITICAL(&s_lock);
    script_strings("phase", phase, NULL);
}

/* Jarvis's voice: limit peaks for this amplifier, soften hiss with a [1 2 1] low-pass, queue it. */
static void on_audio(const int16_t *pcm, size_t n, void *user)
{
    int16_t out[640];
    while (n) {
        size_t k = n < 640 ? n : 640;
        for (size_t i = 0; i < k; i++) {
            int32_t x = ((int32_t)s_prev[0] + 2 * s_prev[1] + pcm[i]) / 4;
            s_prev[0] = s_prev[1];
            s_prev[1] = pcm[i];
            float a = (float)abs(x);
            if (a * s_gain > PEAK) {
                s_gain = PEAK / a;
            } else {
                s_gain += (1.0f - s_gain) * GAIN_RECOVER;
            }
            out[i] = (int16_t)(x * s_gain);
        }
        size_t done = 0;
        for (int tries = 0; done < k && tries < 400; tries++) {      /* at most ~2 s waiting for room */
            jv_lock(s_audio_mu);
            done += sugarat_audio_stream_write(out + done, k - done);
            jv_unlock(s_audio_mu);
            if (done < k) jv_sleep_ms(5);
        }
        pcm += k;
        n -= k;
    }
}

static void on_flush(void *user)
{
    sugarat_audio_stream_flush();
}

static bool on_face(const char *mood, void *user)
{
    for (size_t i = 0; i < sizeof MOODS / sizeof MOODS[0]; i++) {
        if (strcmp(mood, MOODS[i]) == 0) {
            taskENTER_CRITICAL(&s_lock);
            snprintf(s_snap.mood, sizeof s_snap.mood, "%s", mood);
            s_snap.mood_seq++;
            taskEXIT_CRITICAL(&s_lock);
            return true;
        }
    }
    return false;
}

static void on_text(const char *kind, const char *text, void *user)
{
    script_strings("text", kind, text);
    if (strcmp(kind, "transcript") == 0) {
        taskENTER_CRITICAL(&s_lock);
        snprintf(s_snap.heard, sizeof s_snap.heard, "%s", text);
        taskEXIT_CRITICAL(&s_lock);
    }
}

static bool on_command(uint32_t id, const char *name, const char *args_json, void *user)
{
    return visor_command(id, name, args_json);
}

static volatile int s_mic_level = -1;

/* How loud it is: 0 (below -60 dBFS) .. 100 (full scale), quick up and slow down, for scripts. */
static void on_mic(const int16_t *samples, size_t count, void *user)
{
    jv_client_mic(s_client, samples, count);
    if (!count) return;
    double sum = 0;
    for (size_t i = 0; i < count; i++) sum += (double)samples[i] * samples[i];
    double db = 10.0 * log10(sum / count / (32768.0 * 32768.0) + 1e-12);
    int level = db <= -60 ? 0 : db >= 0 ? 100 : (int)((db + 60) * 100 / 60);
    int was = s_mic_level < 0 ? 0 : s_mic_level;
    s_mic_level = level > was ? level : was - (was - level + 7) / 8;
}

static int mic_level(void) { return s_mic_level; }

/* A nod or a head shake (head.c, from the IMU): for the program and for Jarvis. */
static void on_gesture(const char *name)
{
    char a[24];
    snprintf(a, sizeof a, "[\"%s\"]", name);
    script_event("gesture", a);
    if (s_client) jv_client_gesture(s_client, name);
}

static void set_brightness(int percent)
{
    sdgoods_lcd_set_backlight((uint8_t)(percent < 0 ? 60 : percent));     /* 60: the badge's default */
}

static void network_task(void *arg)
{
    /* Streaming must be started from a worker task, not the audio task or LVGL. */
    sugarat_audio_stream_config_t sc = {.on_mic = on_mic, .playback_buffer_ms = 3000};
    esp_err_t err = sugarat_audio_stream_start(&sc);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "audio stream: %s", esp_err_to_name(err));
    }
    jv_client_run(s_client);              /* never returns */
}

/* cJSON: large blocks in PSRAM. A script from Jarvis (up to 32 KB) arrives as one JSON string, and
   internal RAM (~156 KB) is what the display's DMA and Wi-Fi need; small ones stay internal. */
static void *json_malloc(size_t n)
{
    return n >= 1024 ? jv_alloc_big(n) : malloc(n);
}

esp_err_t voice_start(void)
{
    if (s_client) {
        return ESP_OK;
    }
    cJSON_Hooks hooks = {.malloc_fn = json_malloc, .free_fn = free};
    cJSON_InitHooks(&hooks);
    s_audio_mu = jv_mutex_new();
    jv_config_t cfg = {
        .node = "left-badge",
        .fw = "ear-voice-0.1",
        .caps_json = "[" BASE_CAPS "]",          /* the visor joins once its receiver answers */
        .discovery_addr = "255.255.255.255",
        .discovery_port = 8766,
        .preroll_ms = 300,
        .on_link = on_link, .on_phase = on_phase, .on_audio = on_audio, .on_flush = on_flush,
        .on_face = on_face, .on_text = on_text, .on_command = on_command,
        .on_script = script_on_script, .on_script_msg = script_on_message, .on_script_reply = script_on_reply,
        .on_script_invoke = script_on_invoke, .on_script_picture = script_on_picture, .on_file = script_on_file,
        .on_app = apps_on_app, .on_app_data = apps_on_data,
    };
    s_client = jv_client_new(&cfg);
    if (!s_client) {
        return ESP_ERR_NO_MEM;
    }
    media_mixer_init(&s_mixer, PEAK * 256 / 32768, sound_free);     /* (full scale: the amplifier's headroom) */
    script_hooks_t hooks2 = {.sound = voice_play_notes, .play = voice_play_sound, .stop = voice_stop_sound,
                             .sound_ms = voice_sound_ms,
                             .battery = voice_battery_percent, .brightness = set_brightness, .mic_level = mic_level};
    script_set_hooks(&hooks2);
    head_on_gesture(on_gesture);
    script_init(s_client);
    esp_err_t verr = visor_start(s_client, BASE_CAPS);
    if (verr != ESP_OK) {
        ESP_LOGE(TAG, "visor: %s (Jarvis works without it)", esp_err_to_name(verr));
    }
    /* Internal-RAM stack: this task writes the device key and the script to NVS (flash), which a
       PSRAM stack must not do. About 4 KB is used at most (two 640-sample buffers, JSON, a frame,
       a script's signature check); the script itself runs on its own task (script.c). */
    if (xTaskCreatePinnedToCore(network_task, "jarvis", 8192, NULL, 5, NULL, 1) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    return ESP_OK;
}

bool voice_started(void)
{
    return s_client != NULL;
}

void voice_talk(bool down)
{
    if (!s_client) return;
    if (down) {
        sugarat_audio_stream_flush();      /* stop Jarvis talking at once; the server flushes too */
    }
    jv_client_talk(s_client, down);
}

void voice_snapshot(voice_snapshot_t *out)
{
    taskENTER_CRITICAL(&s_lock);
    *out = s_snap;
    taskEXIT_CRITICAL(&s_lock);
    sugarat_audio_status_t st;
    out->speaker_level = sugarat_audio_get_status(&st) && st.out_active ? st.out_level_percent : 0;
}

bool voice_play_notes(const char *notes_json)
{
    if (!s_client || !s_audio_mu) return false;
    taskENTER_CRITICAL(&s_lock);
    bool speaking = s_snap.phase == VOICE_SPEAKING;
    taskEXIT_CRITICAL(&s_lock);
    if (speaking) return false;                        /* Jarvis's voice goes first */
    cJSON *a = cJSON_Parse(notes_json);
    if (!cJSON_IsArray(a)) {
        cJSON_Delete(a);
        return false;
    }
    jv_lock(s_audio_mu);
    int n = 0;
    for (const cJSON *x = a->child; x && n < 64; x = x->next, n++) {
        s_tune.notes[n].freq = (uint16_t)cJSON_GetArrayItem(x, 0)->valueint;
        s_tune.notes[n].ms = (uint16_t)cJSON_GetArrayItem(x, 1)->valueint;
        s_tune.notes[n].vol = (uint8_t)cJSON_GetArrayItem(x, 2)->valueint;
    }
    s_tune.n = n;                                      /* a new melody replaces one playing */
    s_tune.i = 0;
    s_tune.at = 0;
    s_tune.chunk_len = s_tune.chunk_at = 0;
    jv_unlock(s_audio_mu);
    cJSON_Delete(a);
    return true;
}

static bool tune_busy(void) { return s_tune.i < s_tune.n || s_tune.chunk_at < s_tune.chunk_len; }

int voice_play_sound(void *file, size_t len, int volume, bool loop, const char **why)
{
    if (!s_audio_mu) {
        free(file);
        *why = "the speaker is not ready";
        return 0;
    }
    jv_lock(s_audio_mu);
    int id = media_mixer_play(&s_mixer, file, len, volume, loop, why);
    jv_unlock(s_audio_mu);
    return id;
}

/* How much of the sound `id` the speaker has played, in ms: what the mixer rendered less what is
   still queued for the speaker. -1 when it is not playing. */
int voice_sound_ms(int id)
{
    if (!s_audio_mu) return -1;
    jv_lock(s_audio_mu);
    int64_t n = media_mixer_played(&s_mixer, id);
    int64_t heard = n - (int64_t)sugarat_audio_stream_queued() - (int64_t)(s_tune.chunk_len - s_tune.chunk_at);
    jv_unlock(s_audio_mu);
    return n < 0 ? -1 : heard <= 0 ? 0 : (int)(heard * 1000 / 16000);
}

void voice_stop_sound(int id)
{
    if (!s_audio_mu) return;
    int done[MEDIA_MIXER_VOICES];
    jv_lock(s_audio_mu);
    media_mixer_stop(&s_mixer, id, done);
    jv_unlock(s_audio_mu);
}

/* The melody's next samples into out (at most max). */
static size_t tune_fill(int16_t *out, size_t max)
{
    size_t k = 0;
    while (k < max && s_tune.i < s_tune.n) {
        const uint16_t f = s_tune.notes[s_tune.i].freq;
        const uint32_t len = s_tune.notes[s_tune.i].ms * 16u, ramp = 80;      /* 5 ms fades */
        const float amp = PEAK * s_tune.notes[s_tune.i].vol / 100.0f;
        for (; k < max && s_tune.at < len; k++, s_tune.at++) {
            float env = 1.0f;
            if (s_tune.at < ramp) env = (float)s_tune.at / ramp;
            else if (len - s_tune.at < ramp) env = (float)(len - s_tune.at) / ramp;
            out[k] = f ? (int16_t)(amp * env * sinf(s_tune.phase)) : 0;
            s_tune.phase += 2.0f * 3.14159265f * f / 16000.0f;
            if (s_tune.phase > 6.2831853f) s_tune.phase -= 6.2831853f;
        }
        if (s_tune.at >= len) {
            s_tune.i++;
            s_tune.at = 0;
        }
    }
    return k;
}

void voice_audio_pump(void)
{
    if (!s_audio_mu || (!tune_busy() && !media_mixer_active(&s_mixer))) return;   /* (a glance: idle most frames) */
    taskENTER_CRITICAL(&s_lock);
    voice_phase_t phase = s_snap.phase;
    taskEXIT_CRITICAL(&s_lock);
    int done[MEDIA_MIXER_VOICES * 4], ended = 0;
    jv_lock(s_audio_mu);
    if (phase == VOICE_SPEAKING) {                     /* Jarvis started talking: the melody stops */
        s_tune.i = s_tune.n;
        s_tune.chunk_at = s_tune.chunk_len;
    }
    /* An app's sounds pause while the wearer talks (the microphone would hear them) and while
       Jarvis speaks (its voice is in the same queue), and go on after. */
    bool sounds = media_mixer_active(&s_mixer) && phase != VOICE_SPEAKING && phase != VOICE_LISTENING;
    for (int chunks = 0; chunks < 25 && (tune_busy() || sounds); chunks++) {      /* up to 0.5 s a call */
        if (s_tune.chunk_at == s_tune.chunk_len) {      /* the next 20 ms */
            if (sounds && sugarat_audio_stream_queued() >= SOUND_AHEAD) break;
            size_t k = tune_fill(s_tune.chunk, 320);
            if (sounds) {
                memset(s_tune.chunk + k, 0, (320 - k) * sizeof s_tune.chunk[0]);
                if (ended <= (int)(sizeof done / sizeof done[0]) - MEDIA_MIXER_VOICES)
                    ended += media_mixer_render(&s_mixer, s_tune.chunk, 320, done + ended);
                k = 320;
                sounds = media_mixer_active(&s_mixer);
            }
            s_tune.chunk_len = k;
            s_tune.chunk_at = 0;
        }
        size_t w = sugarat_audio_stream_write(s_tune.chunk + s_tune.chunk_at, s_tune.chunk_len - s_tune.chunk_at);
        s_tune.chunk_at += w;
        if (s_tune.chunk_at < s_tune.chunk_len) break;  /* the queue is full: more next time */
    }
    jv_unlock(s_audio_mu);
    for (int i = 0; i < ended; i++) {                  /* (not under the lock: the script's queue takes its own) */
        char a[16];
        snprintf(a, sizeof a, "[%d]", done[i]);
        script_event("sound_done", a);
    }
}

int voice_battery_percent(void)
{
    return s_battery;
}

void voice_battery(int percent)
{
    s_battery = percent;
    if (!s_client) return;
    char v[8];
    snprintf(v, sizeof v, "%d", percent);
    jv_client_state(s_client, "battery", v);
}

void voice_text(const char *text)
{
    if (s_client) jv_client_text(s_client, text);
}

void voice_forget(void)
{
    if (s_client) jv_client_forget(s_client);
}
