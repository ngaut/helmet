#pragma once
#include <stdio.h>
void sim_logf(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
#define ESP_LOGI(tag, fmt, ...) sim_logf("%s: " fmt, tag, ##__VA_ARGS__)
#define ESP_LOGE ESP_LOGI
#define ESP_LOGW ESP_LOGI
#define ESP_LOGD(...) ((void)0)
