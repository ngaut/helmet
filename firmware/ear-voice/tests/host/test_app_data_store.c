/* main/app_data_store.c's file store on a PC (stub_ads/: ESP-IDF and the platform stubbed, the
   appdata directory a temp dir): atomic replace, a restart between unlink and rename, damage. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "app_data_store.h"
#include "esp_stubs.h"

static char g_dir[256];
static int g_window, g_window_open;
static int fails, checks;
#define CHECK(c, ...) do { checks++; if (!(c)) { fails++; printf("FAIL %d: ", __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

uint32_t esp_rom_crc32_le(uint32_t crc, const uint8_t *buf, uint32_t len)
{
    crc = ~crc;
    while (len--) {
        crc ^= *buf++;
        for (int k = 0; k < 8; k++) crc = crc & 1 ? (crc >> 1) ^ 0xEDB88320u : crc >> 1;
    }
    return ~crc;
}
const char *esp_err_to_name(esp_err_t e) { return e ? "ERR" : "OK"; }
const esp_app_desc_t *esp_app_get_description(void) { static esp_app_desc_t d = {"helmet_ear_voice"}; return &d; }
esp_err_t esp_vfs_fat_info(const char *b, uint64_t *t, uint64_t *f) { (void)b; *t = *f = 0; return ESP_FAIL; }
esp_err_t nvs_open(const char *n, int m, nvs_handle_t *h) { (void)n; (void)m; (void)h; return ESP_FAIL; }
esp_err_t nvs_get_u32(nvs_handle_t h, const char *k, uint32_t *v) { (void)h; (void)k; (void)v; return ESP_FAIL; }
esp_err_t nvs_set_u32(nvs_handle_t h, const char *k, uint32_t v) { (void)h; (void)k; (void)v; return ESP_FAIL; }
esp_err_t nvs_commit(nvs_handle_t h) { (void)h; return ESP_FAIL; }
void nvs_close(nvs_handle_t h) { (void)h; }
void sdgoods_nvs_ensure(void) {}
bool sdgoods_appdata_available(void) { return true; }
esp_err_t sdgoods_appdata_mount(void) { return ESP_OK; }
esp_err_t sdgoods_appdata_begin(const char *id, char *out, size_t n)
{
    snprintf(out, n, "%s/%s", g_dir, id);
    char cmd[600];
    snprintf(cmd, sizeof cmd, "mkdir -p '%s'", out);
    return system(cmd) == 0 ? ESP_OK : ESP_FAIL;
}
void sdgoods_touch_flash_window(int ms) { g_window = ms; g_window_open++; }
void sdgoods_touch_flash_window_end(void) { g_window_open--; }

static char *path(const char *name)           /* two buffers: rename(path(a), path(b)) */
{
    static char p[2][400];
    static int k;
    k ^= 1;
    snprintf(p[k], sizeof p[k], "%s/helmet_ear_voice/%s", g_dir, name);
    return p[k];
}

int main(void)
{
    setvbuf(stdout, NULL, _IOLBF, 0);
    snprintf(g_dir, sizeof g_dir, "/tmp/ads_test_%d", (int)getpid());
    CHECK(app_data_store_open() && strstr(app_data_store_dir(), "helmet_ear_voice"), "open: %s", app_data_store_dir());
    char *d;
    size_t n;
    CHECK(!app_data_store_load("script.lua", &d, &n), "nothing yet");

    char big[32768];
    for (size_t i = 0; i < sizeof big; i++) big[i] = (char)('a' + i % 26);
    CHECK(app_data_store_save("script.lua", big, sizeof big) && g_window_open == 0 && g_window >= 200 + 32768 / 64,
          "save 32 KB inside the touch window (%d ms)", g_window);
    CHECK(app_data_store_load("script.lua", &d, &n) && n == sizeof big && !memcmp(d, big, n) && d[n] == 0, "load it back");
    free(d);
    CHECK(access(path("script.lua.new"), F_OK) != 0, "no .new left");

    /* replaced */
    CHECK(app_data_store_save("script.lua", "print(1)", 8), "replace");
    CHECK(app_data_store_load("script.lua", &d, &n) && n == 8 && !strcmp(d, "print(1)"), "the new one");
    free(d);

    /* a restart between unlink and rename: only the complete .new is there */
    rename(path("script.lua"), path("script.lua.new"));
    CHECK(app_data_store_load("script.lua", &d, &n) && !strcmp(d, "print(1)"), "taken from .new");
    free(d);
    CHECK(app_data_store_save("script.lua", "print(2)", 8) && access(path("script.lua.new"), F_OK) != 0, "and replaced cleanly");

    /* damage: a flipped byte, a truncated file, a file without the header */
    FILE *f = fopen(path("script.lua"), "r+b");
    fseek(f, 14, SEEK_SET);
    fputc('X', f);
    fclose(f);
    CHECK(!app_data_store_load("script.lua", &d, &n), "a flipped byte is caught (CRC)");
    app_data_store_save("script.lua", "print(3)", 8);
    CHECK(truncate(path("script.lua"), 15) == 0, "truncate");
    CHECK(!app_data_store_load("script.lua", &d, &n), "a truncated file is caught");
    f = fopen(path("script.lua"), "wb");
    fputs("print(4)", f);
    fclose(f);
    CHECK(!app_data_store_load("script.lua", &d, &n), "a file without the header is not taken");
    /* a partial first-ever write (.new only, damaged) */
    unlink(path("script.lua"));
    f = fopen(path("script.lua.new"), "wb");
    fputs("ADS1\x40", f);
    fclose(f);
    CHECK(!app_data_store_load("script.lua", &d, &n), "a partial .new is not taken");

    /* removal, names */
    app_data_store_save("script.lua", "x", 1);
    CHECK(app_data_store_save("script.lua", NULL, 0) && access(path("script.lua"), F_OK) != 0
          && access(path("script.lua.new"), F_OK) != 0 && !app_data_store_load("script.lua", &d, &n), "remove");
    CHECK(app_data_store_save("script.lua", NULL, 0), "removing nothing is fine");
    CHECK(!app_data_store_save("../x", "y", 1) && !app_data_store_save("", "y", 1), "no paths out of the directory");

    char cmd[300];
    snprintf(cmd, sizeof cmd, "rm -rf '%s'", g_dir);
    if (system(cmd) != 0) printf("could not remove %s\n", g_dir);
    printf("app_data_store: %d/%d checks passed\n", checks - fails, checks);
    return fails ? 1 : 0;
}
