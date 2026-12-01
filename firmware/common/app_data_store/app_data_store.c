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

#include "app_data_store.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "esp_heap_caps.h"
#include "esp_rom_crc.h"
#include "esp_log.h"
#include "esp_vfs_fat.h"
#include "nvs.h"

#include "sdgoods_app_sdk.h"   /* sdgoods_appdata_begin / _available */
#include "sdgoods_nvs.h"       /* sdgoods_nvs_ensure：平台层统一的 NVS 保障 */
#include "sdgoods_lcd.h"       /* LCD_SPI_MAX_TRANSFER_SIZE / LCD_SPI_TRANS_QUEUE_SZ：弹跳预算 */
#include "sdgoods_input.h"     /* sdgoods_touch_flash_window：写盘期间让触摸别敲 I2C（见下） */

#include "esp_app_desc.h"      /* ⚠️ 是 esp_app_desc.h，不是 esp_app_format.h ——
                                     esp_app_desc_t 与 esp_app_get_description() 都在这里，
                                     写另一个名字会得到 "unknown type name 'esp_app_desc_t'" */

static const char *TAG = "app_store";

/* ⚠️ 身份（app_id）必须**动态取 esp_app_desc.project_name**，不要写死。
   曾经这里是一行 `#define APP_ID "SDGOODS_EBADGE"` —— 于是 app 的身份变成**两份**：
   数据目录用的是这个写死的常量，而卸载/孤儿清理用的是 project_name。
   开发者改了 CMakeLists.txt 的 project() 却漏改这一行（参考实现就是最容易被照抄的地方）
   ⇒ 数据写进 A 目录、卸载删的是 B 目录：数据互串，且卸载后残留垃圾。
   动态取就不会有这样的「两份」，改 project() 一处即全站生效。 */
static const char *my_app_id(void)
{
    const esp_app_desc_t *d = esp_app_get_description();
    return d ? d->project_name : "unknown_app";
}

#define APP_ID          my_app_id()

#define NVS_NS          "appstor"
#define NVS_KEY_BOOTS   "boots"
#define FAT_FILE        "boots.txt"

static char        s_dir[64];        /* appdata 可用时的私有目录，否则空串 */
static const char *s_backend = "--";
static uint32_t    s_boots;

/* ---- 后端 A：appdata(FAT) 文件 -------------------------------------------------
 * 适合大对象（日志/音频/缓存）与多文件。注意这里是**文件**不是键值，
 * 想存结构化配置就自己定格式（本示例用一行十进制数字，够用且好对日志）。 */
static bool try_appdata(void)
{
    char dir[sizeof(s_dir)];
    if (sdgoods_appdata_begin(APP_ID, dir, sizeof(dir)) != ESP_OK) {
        return false;   /* 没有分区 / 挂载失败 —— 这是**正常返回值**，走 NVS 即可 */
    }
    snprintf(s_dir, sizeof(s_dir), "%s", dir);

    char path[96];
    snprintf(path, sizeof(path), "%s/%s", s_dir, FAT_FILE);

    unsigned n = 0;
    FILE *f = fopen(path, "r");
    if (f) {
        if (fscanf(f, "%u", &n) != 1) {
            n = 0;
        }
        fclose(f);
    }
    n++;
    /* 🔴🔴 写 appdata **必须**先开「触摸静默窗口」，写完再 end —— 这两行不是仪式感。
     *
     * 为什么：写 SPI flash 会**整片关 cache + 关中断**（FAT 上落一行字就可能触发擦除与
     * 磨损均衡 = 几十毫秒）。触摸 I2C 的中断服务代码在 flash 里 ⇒ 写盘期间取指停摆 ⇒
     * 触摸事务拖过超时 ⇒ 进 IDF 的 `i2c_master_clear_bus()`（不 yield 的 50 ms 忙等）⇒
     * 连续几趟把中断关够 300 ms ⇒ `Interrupt wdt timeout on CPU0` + `rst:0xc`，**设备重启**。
     * 2026-10-07 与 10-31 真机各抓到一次，addr2line 都落在 cst816_read。
     *
     * 参数 = 「预计要写多久」（ms）；平台层只延不缩，`_end()` 后再留 40 ms 收尾。
     * 写大文件（几百 KB）时**每片各调一次**，别拿一次 3000 ms 去糊整段下载。
     * ⚠️ 漏调的后果是"偶发重启"，不会编译报错 —— 这是这个 API 唯一危险的地方。 */
    sdgoods_touch_flash_window(300);

    f = fopen(path, "w");
    if (!f) {
        sdgoods_touch_flash_window_end();   /* 失败路径也要收：配对永不成对是最容易漏的一条 */
        ESP_LOGW(TAG, "write '%s' failed -> falling back to NVS", path);
        s_dir[0] = '\0';
        return false;
    }
    fprintf(f, "%u\n", n);
    fclose(f);          /* ⚠️ 真正落盘在 fclose（缓冲提交 + FAT 目录项更新），窗口必须罩住它 */

    sdgoods_touch_flash_window_end();

    s_boots = (uint32_t)n;
    s_backend = "appdata";
    ESP_LOGI(TAG, "backend=appdata dir='%s' boots=%u", s_dir, (unsigned)s_boots);
    return true;
}

/* ---- 后端 B：NVS 键值 ---------------------------------------------------------
 * 适合几百字节以内的小配置。⚠️ 别用自己手写的 nvs_flash_init —— 最小 app 不碰
 * WiFi/BLE 时从不初始化 NVS，平台统一入口 sdgoods_nvs_ensure() 会负责擦除重试。 */
static void use_nvs(void)
{
    sdgoods_nvs_ensure();          /* 幂等，重复调用安全 */
    nvs_handle_t h;
    esp_err_t r = nvs_open(NVS_NS, NVS_READWRITE, &h);
    if (r != ESP_OK) {
        ESP_LOGW(TAG, "nvs_open(%s) failed: %s, boot count not persisted",
                 NVS_NS, esp_err_to_name(r));
        s_backend = "NVS(ro)";
        return;
    }
    uint32_t n = 0;
    nvs_get_u32(h, NVS_KEY_BOOTS, &n);   /* 首次上电没这个键，属正常 */
    n++;
    nvs_set_u32(h, NVS_KEY_BOOTS, n);
    nvs_commit(h);
    nvs_close(h);

    s_boots = n;
    s_backend = "NVS";
    ESP_LOGI(TAG, "backend=NVS ns='%s' key='%s' boots=%u", NVS_NS, NVS_KEY_BOOTS,
             (unsigned)s_boots);
}

void app_data_store_init(void)
{
    /* 先打一句「本固件的分区表里有没有 appdata」—— 排查「数据没留住」时，
     * 这一行能立刻区分「兜底没生效」还是「兜底生效了但你没读对」。
     * ⚠️ 它只查分区表、不挂载，放在任何阶段调用都安全。 */
    const bool has = sdgoods_appdata_available();
    ESP_LOGI(TAG, "appdata partition present=%s", has ? "yes" : "no");

    /* 挂载 FAT + 磨损均衡会**常驻**占一块内部 RAM，而「内部 DMA 最大连续块」是显示管线
     * 的硬预算（每个 SPI 分片要一块弹跳缓冲，预算 = LCD_SPI_MAX_TRANSFER_SIZE ×
     * LCD_SPI_TRANS_QUEUE_SZ = 4096B，见 sdgoods_lcd.h）。所以前后各打一次余量，
     * 把这次挂载的**真实代价**量出来 —— 2026-09-19 实测 app0 上掉约 30KB。
     * 谁要再往这个 app 里加 FAT/网络/大缓冲，先看这两行数字再决定。 */
    const size_t dma_before = heap_caps_get_largest_free_block(MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    const bool used_fat = has && try_appdata();
    const size_t dma_after = heap_caps_get_largest_free_block(MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    ESP_LOGI(TAG, "internal DMA largest_free: before=%u after=%u bytes (cost=%d, SPI bounce budget needs %d)",
             (unsigned)dma_before, (unsigned)dma_after, (int)dma_before - (int)dma_after,
             (int)(LCD_SPI_MAX_TRANSFER_SIZE * LCD_SPI_TRANS_QUEUE_SZ));

    if (used_fat) {
        return;
    }
    use_nvs();
}

const char *app_data_store_backend(void)
{
    return s_backend;
}

const char *app_data_store_dir(void)
{
    return s_dir;
}

unsigned app_data_store_boot_count(void)
{
    return s_boots;
}

float app_data_store_free_mb(void)
{
    if (!s_dir[0]) {
        return 0.f;   /* 没有 appdata：调用方应显示后端名而不是数字 */
    }
    /* 去掉最后一段（/<app_id>）拿到挂载点 —— 不写死 "/appdata" 字面量。 */
    char base[sizeof(s_dir)];
    snprintf(base, sizeof(base), "%s", s_dir);
    char *slash = strrchr(base, '/');
    if (!slash || slash == base) {
        return 0.f;
    }
    *slash = '\0';

    /* 控制中心的数据页会「挂载 → 读 → 卸载」，所以这里必须再确保一次挂载
     * （sdgoods_appdata_mount 是幂等的，已挂载时直接返回 OK）。 */
    if (sdgoods_appdata_mount() != ESP_OK) {
        return 0.f;
    }
    uint64_t total = 0, freeb = 0;
    if (esp_vfs_fat_info(base, &total, &freeb) != ESP_OK) {
        return 0.f;
    }
    return (float)((double)freeb / (1024.0 * 1024.0));
}

/* ===================== Helmet (Sugarat): files without the demo's boot counter ===================== */

#define ADS_MAGIC   0x31534441u   /* "ADS1" */
#define ADS_HEADER  12            /* magic, length, CRC-32 (little endian) */
#define ADS_MAX     (256 * 1024)

static bool s_opened, s_open_ok;

bool app_data_store_open(void)
{
    if (s_opened) {
        return s_open_ok;
    }
    s_opened = true;
    if (!sdgoods_appdata_available()) {
        ESP_LOGI(TAG, "no appdata partition: files go to NVS");
        return false;
    }
    const size_t int_before = heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
    const size_t dma_before = heap_caps_get_largest_free_block(MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    char dir[sizeof(s_dir)];
    s_open_ok = sdgoods_appdata_begin(APP_ID, dir, sizeof(dir)) == ESP_OK;
    if (s_open_ok) {
        snprintf(s_dir, sizeof(s_dir), "%s", dir);
        s_backend = "appdata";
    }
    ESP_LOGI(TAG, "appdata %s; internal RAM %d bytes, largest internal DMA block %u -> %u (SPI bounce budget %d)",
             s_open_ok ? s_dir : "unavailable", (int)int_before - (int)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
             (unsigned)dma_before, (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL),
             (int)(LCD_SPI_MAX_TRANSFER_SIZE * LCD_SPI_TRANS_QUEUE_SZ));
    return s_open_ok;
}

static bool path_of(const char *name, const char *suffix, char *out, size_t size)
{
    if (!s_dir[0] || !name || !name[0] || strchr(name, '/')) {
        return false;
    }
    int n = snprintf(out, size, "%s/%s%s", s_dir, name, suffix);
    return n > 0 && (size_t)n < size;
}

static void put32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static uint32_t get32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static bool write_all(int fd, const void *data, size_t len)
{
    const uint8_t *p = data;
    while (len) {
        ssize_t w = write(fd, p, len);
        if (w <= 0) {
            return false;
        }
        p += w;
        len -= (size_t)w;
    }
    return true;
}

bool app_data_store_save(const char *name, const void *data, size_t len)
{
    char path[112], tmp[112];
    if (!app_data_store_open() || !path_of(name, "", path, sizeof path) || !path_of(name, ".new", tmp, sizeof tmp) ||
        len > ADS_MAX) {
        return false;
    }
    /* Erases and wear-levelling: about 45 ms a 4 KB sector, plus the FAT and the directory. */
    int window = 200 + (int)(len / 64);
    sdgoods_touch_flash_window(window > SDGOODS_TOUCH_FLASH_WIN_MAX_MS ? SDGOODS_TOUCH_FLASH_WIN_MAX_MS : window);
    bool ok;
    if (len == 0) {
        ok = (unlink(path) == 0 || errno == ENOENT);
        unlink(tmp);
    } else {
        uint8_t head[ADS_HEADER];
        put32(head, ADS_MAGIC);
        put32(head + 4, (uint32_t)len);
        put32(head + 8, esp_rom_crc32_le(0, data, len));
        int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC, 0666);
        ok = fd >= 0 && write_all(fd, head, sizeof head) && write_all(fd, data, len) && fsync(fd) == 0;
        if (fd >= 0) {
            ok = close(fd) == 0 && ok;
        }
        /* FAT cannot rename over a file: the old one goes first. A restart in between leaves only
           the complete "<name>.new", which load() takes. */
        if (ok) {
            ok = (unlink(path) == 0 || errno == ENOENT) && rename(tmp, path) == 0;
        } else {
            unlink(tmp);
        }
    }
    sdgoods_touch_flash_window_end();
    if (!ok) {
        ESP_LOGW(TAG, "save '%s' (%u bytes) failed: errno %d", name, (unsigned)len, errno);
    }
    return ok;
}

static bool load_path(const char *path, char **data, size_t *len)
{
    int fd = open(path, O_RDONLY);
    if (fd < 0) {
        return false;
    }
    uint8_t head[ADS_HEADER];
    struct stat st;
    bool ok = fstat(fd, &st) == 0 && read(fd, head, sizeof head) == (ssize_t)sizeof head &&
              get32(head) == ADS_MAGIC && get32(head + 4) <= ADS_MAX &&
              (off_t)(ADS_HEADER + get32(head + 4)) == st.st_size;
    size_t n = ok ? get32(head + 4) : 0;
    char *b = ok ? heap_caps_malloc(n + 1, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) : NULL;
    if (ok && !b) {
        b = malloc(n + 1);
    }
    size_t got = 0;
    while (b && got < n) {
        ssize_t r = read(fd, b + got, n - got);
        if (r <= 0) {
            break;
        }
        got += (size_t)r;
    }
    close(fd);
    ok = b && got == n && esp_rom_crc32_le(0, (const uint8_t *)b, n) == get32(head + 8);
    if (!ok) {
        free(b);
        ESP_LOGW(TAG, "'%s' is damaged (header or CRC): ignored", path);
        return false;
    }
    b[n] = 0;
    *data = b;
    *len = n;
    return true;
}

bool app_data_store_load(const char *name, char **data, size_t *len)
{
    char path[112], tmp[112];
    *data = NULL;
    *len = 0;
    if (!app_data_store_open() || !path_of(name, "", path, sizeof path) || !path_of(name, ".new", tmp, sizeof tmp)) {
        return false;
    }
    /* "<name>.new" too: a restart between unlink and rename in save() leaves only that one. */
    return load_path(path, data, len) || load_path(tmp, data, len);
}
