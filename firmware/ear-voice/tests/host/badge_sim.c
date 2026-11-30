/*
 * The badge's Jarvis client on a PC, for tests: the real jv_client / jv_ws code, a fake
 * microphone (silence, or a WAV while "the finger is down") and a fake speaker that counts samples.
 * Prints one event per line on stdout: LINK <state> <detail> / PHASE <p> / AUDIO <samples> /
 * FACE <mood> / TEXT <kind> <text> / HEARD <samples sent> / RECEIVER <open|close> /
 * SCRIPT_FACE <mood|-> / SCRIPT_LIGHT <style glow|-> (what the badge's Lua script holds, script.c).
 * JV_FAKE_VISOR (see fake_receiver.c) adds the visor receiver behind the real jv_visor_link.
 *   badge_sim <discovery addr> <discovery port> <wav or -> <seconds to run>
 * SPDX-License-Identifier: Apache-2.0
 */
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "fake_receiver.h"
#include "jv_client.h"
#include "jv_port.h"
#include "jv_visor_link.h"
#include "apps.h"
#include "script.h"
#include "head.h"
#include "media_sound.h"

static jv_client_t *client;
static volatile int online, talk_done;
static volatile uint32_t online_at;
static long audio_samples;
static int16_t *wav;
static size_t wav_n;

static void on_link(jv_link_t l, const char *d, void *u)
{
    static const char *N[] = {"FINDING", "PAIRING", "CONNECTING", "ONLINE", "OFFLINE"};
    printf("LINK %s %s\n", N[l], d);
    fflush(stdout);
    static const char *L[] = {"finding", "pairing", "connecting", "online", "offline"};
    char a[160];
    snprintf(a, sizeof a, "[\"%s\",\"%.100s\"]", L[l], strchr(d, '"') ? "" : d);
    script_event("link", a);
    if (l == JV_OFFLINE && strstr(d, "does not know") && getenv("JV_AUTO_FORGET")) {
        jv_client_forget(client);            /* the wearer holding the dot */
    }
    if (l == JV_ONLINE && !online) {
        online_at = jv_now_ms();
        online = 1;
    }
}
static void on_phase(const char *p, void *u)
{
    printf("PHASE %s\n", p);
    fflush(stdout);
    char a[64];
    snprintf(a, sizeof a, "[\"%s\"]", p);
    script_event("phase", a);
}
static void on_audio(const int16_t *pcm, size_t n, void *u) { audio_samples += (long)n; }
static void on_flush(void *u) { printf("FLUSH\n"); fflush(stdout); }
static bool on_face(const char *mood, void *u)
{
    printf("FACE %s\n", mood);
    fflush(stdout);
    return strcmp(mood, "nonsense") != 0;
}
static void on_text(const char *k, const char *t, void *u) { printf("TEXT %s %s\n", k, t); fflush(stdout); }

static jv_visor_link_t visor;

static bool on_command(uint32_t id, const char *name, const char *args, void *u)
{
    printf("CMD %s %s\n", name, args);
    fflush(stdout);
    return fake_receiver_present() && jv_visor_link_command(&visor, id, name, args);
}

/* The radio: what visor.c does over ESP-NOW, here a direct call into the fake receiver. */
static void send_packet(const jv_servo_msg_t *m, void *u)
{
    jv_servo_msg_t out = *m;
    out.channel = fake_receiver_channel();
    uint8_t bytes[JV_SERVO_BYTES], reply[JV_SERVO_BYTES];
    jv_servo_encode(bytes, &out);
    if (fake_receiver_handle(bytes, sizeof bytes, reply)) {
        jv_visor_link_packet(&visor, reply, sizeof reply, jv_now_ms());
    }
}

/* The speaker and battery for the script: printed. */
static bool sim_sound(const char *notes)
{
    printf("SOUND %s\n", notes);
    fflush(stdout);
    return true;
}
static int sim_battery(void) { return 64; }
static void sim_brightness(int p) { printf("BRIGHTNESS %d\n", p); fflush(stdout); }
static int sim_mic(void) { return 42; }

/* The IMU at 100 Hz: the head at rest, level; JV_NOD_AT=<ms>: a quick nod then (pitch rate
   +-150 deg/s, 130 ms each way), for head.c's detector. */
/* An app's sounds: media_sound's mixer, played in real time into nothing (20 ms a block); the
   loudest sample of each sound is printed when it ends. */
static media_mixer_t s_mixer;
static pthread_mutex_t s_mix_mu = PTHREAD_MUTEX_INITIALIZER;
static int s_peak;

static void sim_free(void *f) { free(f); }

static int sim_play(void *file, size_t len, int volume, bool loop, const char **why)
{
    pthread_mutex_lock(&s_mix_mu);
    int id = media_mixer_play(&s_mixer, file, len, volume, loop, why);
    pthread_mutex_unlock(&s_mix_mu);
    printf("SOUND_PLAY %d %zu %d %d %s\n", id, len, volume, loop, id ? "" : *why);
    fflush(stdout);
    return id;
}

static void sim_stop(int id)
{
    pthread_mutex_lock(&s_mix_mu);
    int n = media_mixer_stop(&s_mixer, id);
    pthread_mutex_unlock(&s_mix_mu);
    printf("SOUND_STOP %d (%d)\n", id, n);
    fflush(stdout);
}

static int sim_sound_ms(int id)                   /* (no queue: what was rendered was heard) */
{
    pthread_mutex_lock(&s_mix_mu);
    int64_t n = media_mixer_played(&s_mixer, id);
    pthread_mutex_unlock(&s_mix_mu);
    return n < 0 ? -1 : (int)(n * 1000 / 16000);
}

static void *speaker(void *arg)
{
    for (;;) {
        int16_t block[320] = {0};
        int done[MEDIA_MIXER_VOICES];
        pthread_mutex_lock(&s_mix_mu);
        int n = media_mixer_active(&s_mixer) ? media_mixer_render(&s_mixer, block, 320, done) : 0;
        pthread_mutex_unlock(&s_mix_mu);
        for (int i = 0; i < 320; i++) s_peak = abs(block[i]) > s_peak ? abs(block[i]) : s_peak;
        for (int i = 0; i < n; i++) {
            char a[16];
            snprintf(a, sizeof a, "[%d]", done[i]);
            printf("SOUND_DONE %d peak %d\n", done[i], s_peak);
            fflush(stdout);
            s_peak = 0;
            script_event("sound_done", a);
        }
        usleep(20000);
    }
    return NULL;
}

static void *imu(void *arg)
{
    const char *nod = getenv("JV_NOD_AT");
    uint32_t t0 = jv_now_ms(), at = nod ? (uint32_t)atoi(nod) : UINT32_MAX;
    for (;;) {
        uint32_t t = jv_now_ms() - t0;
        float rate = t >= at && t < at + 130 ? 150.0f : t >= at + 130 && t < at + 260 ? -150.0f : 0.0f;
        float gyro[3] = {rate, 0, 0}, accel[3] = {0, 0, 1};
        head_sample(gyro, accel, 0.01f, rate == 0.0f, jv_now_ms());
        usleep(10000);
    }
    return NULL;
}

static void on_gesture(const char *name)
{
    printf("GESTURE %s\n", name);
    char a[24];
    snprintf(a, sizeof a, "[\"%s\"]", name);
    script_event("gesture", a);
    jv_client_gesture(client, name);
}

/* The screen's task: runs the script and prints what it holds when that changes. */
static void *screen(void *arg)
{
    char last_face[20] = "-", last_light[32] = "-";
    /* JV_TAPS="1500,4000" or "1500@120:86,...": a tap at these ms after start, at x:y on the canvas
       (default 120:120) (tests) */
    const char *taps = getenv("JV_TAPS");
    uint32_t t0 = jv_now_ms();
    for (;;) {
        while (taps && *taps && jv_now_ms() - t0 >= (uint32_t)atoi(taps)) {
            int x = 120, y = 120;
            const char *at = strchr(taps, '@'), *comma = strchr(taps, ',');
            if (at && (!comma || at < comma)) sscanf(at + 1, "%d:%d", &x, &y);
            printf("TAP %d %d\n", x, y);
            script_touch("tap", x, y);
            taps = comma;
            if (taps) taps++;
        }
        script_tick();
        if (script_wants_frames()) script_frame();     /* (a frame each 20 ms) */
        int r[4];
        uint32_t at;
        if (script_screen_changed(r, &at)) {           /* JV_PROBE="x,y": that pixel, RGB565 */
            const char *probe = getenv("JV_PROBE");
            int px = probe ? atoi(probe) : 120, py = probe && strchr(probe, ',') ? atoi(strchr(probe, ',') + 1) : 120;
            uint16_t v = script_screen_buffer()[py * 240 + px];
            static int screens;
            if (screens++ < 400) printf("SCRIPT_SCREEN %d %d %d %d %04x\n", r[0], r[1], r[2], r[3], (uint16_t)(v >> 8 | v << 8));
        }
        char f[16], face[20], light[32];
        int st, gl;
        snprintf(face, sizeof face, "%s", script_face(f) ? f : "-");
        if (script_light(&st, &gl)) snprintf(light, sizeof light, "%d %d", st, gl);
        else snprintf(light, sizeof light, "-");
        char text[96];
        uint32_t rgb, seq;
        static uint32_t last_seq, draw_seq;            /* (print changes only) */
        bool on = script_show(text, &rgb, &seq);
        if (seq != last_seq) printf("SCRIPT_SHOW %s %06x\n", on ? text : "-", (unsigned)rgb);
        last_seq = seq;
        char *json;
        uint16_t *pic;
        int pw = 0, ph = 0;
        if (script_drawing(&draw_seq, &json, &pic, &pw, &ph)) {
            if (pic) printf("SCRIPT_PICTURE %dx%d %04x\n", pw, ph, pic[(ph / 2) * pw + pw / 2]);
            else printf("SCRIPT_DRAW %s\n", json ? json : "-");
        }
        free(json);
        free(pic);
        if (strcmp(face, last_face)) printf("SCRIPT_FACE %s\n", face);
        if (strcmp(light, last_light)) printf("SCRIPT_LIGHT %s\n", light);
        fflush(stdout);
        snprintf(last_face, sizeof last_face, "%s", face);
        snprintf(last_light, sizeof last_light, "%s", light);
        usleep(20000);
    }
    return NULL;
}

static void *radio(void *arg)
{
    for (;;) {
        jv_visor_link_tick(&visor, jv_now_ms(), send_packet, NULL);
        usleep(10000);
    }
    return NULL;
}

static void *mic(void *arg)
{
    int16_t block[256];                       /* 16 ms at 16 kHz, like the badge */
    size_t pos = 0;
    int talking = 0;
    for (;;) {
        memset(block, 0, sizeof block);
        /* press 0.6 s after coming online, so the pre-roll has real microphone history */
        if (online && wav && !talk_done && jv_now_ms() - online_at > 600) {
            if (!talking) {
                jv_client_talk(client, true);
                talking = 1;
            }
            size_t k = wav_n - pos < 256 ? wav_n - pos : 256;
            memcpy(block, wav + pos, k * 2);
            pos += k;
            if (pos >= wav_n) {
                jv_client_talk(client, false);
                talk_done = 1;
                printf("HEARD %zu\n", wav_n);
                fflush(stdout);
            }
        }
        jv_client_mic(client, block, 256);
        usleep(16000);
    }
    return NULL;
}

int main(int argc, char **argv)
{
    if (argc < 5) return 2;
    if (strcmp(argv[3], "-") != 0) {
        FILE *f = fopen(argv[3], "rb");
        if (!f) return 3;
        fseek(f, 0, SEEK_END);
        long sz = ftell(f) - 44;
        fseek(f, 44, SEEK_SET);
        wav = malloc((size_t)sz);
        wav_n = fread(wav, 1, (size_t)sz, f) / 2;
        fclose(f);
    }
    jv_config_t cfg = {
        .node = "left-badge", .fw = "sim", .caps_json = "[\"face\",\"battery\"]",
        .discovery_addr = argv[1], .discovery_port = (uint16_t)atoi(argv[2]), .preroll_ms = 300,
        .on_link = on_link, .on_phase = on_phase, .on_audio = on_audio, .on_flush = on_flush,
        .on_face = on_face, .on_text = on_text, .on_command = on_command,
        .on_script = script_on_script, .on_script_msg = script_on_message, .on_script_reply = script_on_reply, .on_script_invoke = script_on_invoke, .on_script_picture = script_on_picture, .on_file = script_on_file,
        .on_app = apps_on_app, .on_app_data = apps_on_data,
    };
    client = jv_client_new(&cfg);
    media_mixer_init(&s_mixer, 256, sim_free);
    script_hooks_t hooks = {.sound = sim_sound, .play = sim_play, .stop = sim_stop, .sound_ms = sim_sound_ms, .battery = sim_battery,
                            .brightness = sim_brightness, .mic_level = sim_mic};
    script_set_hooks(&hooks);
    head_init();
    head_on_gesture(on_gesture);
    script_init(client);
    jv_client_state(client, "battery", "64");
    pthread_t t;
    pthread_create(&t, NULL, mic, NULL);
    pthread_create(&t, NULL, screen, NULL);
    pthread_create(&t, NULL, imu, NULL);
    pthread_create(&t, NULL, speaker, NULL);
    fake_receiver_init();
    if (fake_receiver_present()) {
        jv_visor_link_init(&visor, client, "\"face\",\"battery\"", jv_random());
        pthread_create(&t, NULL, radio, NULL);
    }
    jv_client_run_for(client, (uint32_t)atoi(argv[4]) * 1000);
    printf("AUDIO %ld\n", audio_samples);
    printf("END\n");
    fflush(stdout);
    return 0;
}
