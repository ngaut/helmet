#pragma once
/* Web simulator: the page's microphone and speaker (Web Audio) stand in for the badge's codec. */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"
typedef struct {
    void (*on_mic)(const int16_t *samples, size_t count, void *user);
    void *user;
    uint32_t playback_buffer_ms;
} sugarat_audio_stream_config_t;
typedef struct { bool out_active; uint8_t out_level_percent; } sugarat_audio_status_t;
esp_err_t sugarat_audio_stream_start(const sugarat_audio_stream_config_t *config);
size_t sugarat_audio_stream_write(const int16_t *samples, size_t count);
size_t sugarat_audio_stream_queued(void);
void sugarat_audio_stream_flush(void);
bool sugarat_audio_get_status(sugarat_audio_status_t *st);
