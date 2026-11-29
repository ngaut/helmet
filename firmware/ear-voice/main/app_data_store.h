/*
 * 谷仓共创计划 · 谷仓 SDGOODS 开放平台基础工程
 * 应用层示例
 * https://github.com/SDGOODS/SDGOODS-ESP32S3
 *
 * Copyright (c) 2026 深圳希德创新网络有限公司 (SDGOODS)
 * SPDX-License-Identifier: Apache-2.0
 *
 * 本文件属于应用层，以 Apache-2.0 发布：可自由商用、可闭源分发，
 * 只需保留本声明并携带 NOTICE 文件。详见 LICENSING.md。
 */
#pragma once

#ifdef __cplusplus
extern "C" {
#endif

/* app_data_store —— 「持久数据该写哪儿」的参考实现（供二次开发照抄）。
 *
 * 背景：平台的高 16M `appdata`(data/fat) 分区**不是每块固件都有**。
 *   多应用固件（本工程 / 启动器）有；**单应用固件若自带精简分区表就可能没有**。
 *   所以每个 app 都必须能「没有 appdata 也照常跑」——本模块就是那条兜底路线：
 *
 *     appdata 可挂载  → 文件写在  /appdata/<app_id>/<file>   （大对象 / 多文件 / 频繁写）
 *     否则            → 键值退到 NVS namespace "appstor"      （小配置 / 计数 / 状态）
 *
 * 界面可用 app_data_store_backend() 把「真实用了哪一种」显示出来（别写死）。
 */

/* 开机调用一次：探测后端 → 读/写一次计数（顺便验证写路径真的通）→ 打日志。 */
void app_data_store_init(void);

/* 实际生效的后端："appdata" / "NVS"（初始化前调用返回 "--"）。 */
const char *app_data_store_backend(void);

/* 本 app 私有数据目录（appdata 可用时形如 /appdata/<app_id>）；不可用时返回 ""。 */
const char *app_data_store_dir(void);

/* 开机次数（本模块每次启动 +1，用于证明数据真的跨重启留存了）。 */
unsigned app_data_store_boot_count(void);

/* appdata 的空闲容量（MB）。没有 appdata 或读取失败返回 0。 */
float app_data_store_free_mb(void);

/* ---- Helmet (Sugarat): files in the app's appdata directory, without the demo's boot counter ----
 *
 * app_data_store_open(): mount appdata (idempotent) and make the app's directory; writes nothing.
 *   Call it first from one task, after LVGL is up (the FAT mount's small internal-RAM objects then
 *   do not split the display's DMA block); it logs what the mount cost. false: no appdata (use NVS).
 * app_data_store_save(name, data, len): replace the file atomically: written to "<name>.new"
 *   with a header (magic, length, CRC-32) and fsync'd, then renamed over "<name>", inside the
 *   touch layer's flash window. len 0 removes it. POSIX I/O, so no 4 KB stdio buffer in internal RAM.
 * app_data_store_load(name, &data, &len): the file's bytes (NUL after them) in PSRAM when there
 *   is some; free() it. false when there is none, or it is damaged (header or CRC wrong). */
#include <stdbool.h>
#include <stddef.h>
bool app_data_store_open(void);
bool app_data_store_save(const char *name, const void *data, size_t len);
bool app_data_store_load(const char *name, char **data, size_t *len);

#ifdef __cplusplus
}
#endif
