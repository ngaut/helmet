#pragma once
/* Web simulator: one thread (the page), so critical sections are empty. The network task is
   started by the page (left_net_start), not by FreeRTOS. */
#include <stdint.h>
typedef int portMUX_TYPE;
#define portMUX_INITIALIZER_UNLOCKED 0
#define taskENTER_CRITICAL(m) ((void)(m))
#define taskEXIT_CRITICAL(m) ((void)(m))
#define pdPASS 1
#define pdMS_TO_TICKS(ms) (ms)
typedef void (*TaskFunction_t)(void *);
