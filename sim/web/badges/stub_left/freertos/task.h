#pragma once
#include "freertos/FreeRTOS.h"
/* Records the task; the page runs it (sim_task_run) under Asyncify. */
int sim_task_create(TaskFunction_t fn, void *arg);
#define xTaskCreatePinnedToCore(fn, name, stack, arg, prio, handle, core) sim_task_create((fn), (arg))
