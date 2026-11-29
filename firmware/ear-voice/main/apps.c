/* Apps Jarvis installs on the badge (apps.h). SPDX-License-Identifier: Apache-2.0 */
#include "apps.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "jv_crypto.h"
#include "jv_port.h"

#define MAX_FILES 256                       /* in one app */
#define MAX_PATH 63                         /* badge_script.h BADGE_SCRIPT_MAX_PATH */
#define MAX_FILE (12 * 1024 * 1024)
#define MAX_MANIFEST (48 * 1024)
#define MAX_APPS 32
#define MAX_MEMORY_KB 2048                  /* BADGE_SCRIPT_MAX_APP_MEMORY */
#define ROOM_SPARE (128 * 1024)             /* left free on the partition (FAT and wear levelling need some) */
#define LIST_BYTES (64 * 1024)
#define BLOB_NAME 32

static jv_client_t *s_client;
static jv_mutex_t *s_mu;                    /* s_cur and s_gen (the running program reads, the network task installs) */
static uint32_t s_gen = 1;                  /* changes with every install or removal */

/* The app the running program reads from: its manifest as a table. */
typedef struct {
    char path[MAX_PATH + 1];
    char blob[BLOB_NAME + 1];
    uint32_t size;
} entry_t;
static struct {
    char name[25];
    uint32_t gen;
    int memory_kb;                          /* -1: no such app */
    int n;
    entry_t *e;                             /* PSRAM */
} s_cur;

/* The install in progress (the network task only). */
typedef struct {
    char sha[65];
    uint32_t size, have;
} need_t;
static struct {
    bool active;
    char name[25];
    char *manifest;                         /* as signed */
    char hash[65];                          /* its SHA-256 */
    need_t *need;
    int n;
    int hashing;                            /* the need whose bytes [0, have) are in h; -1: none */
    jv_sha256_t h;
} s_in = {.hashing = -1};

/* ---------------------------------------------------------------- names and manifests */
static bool name_ok(const char *s)
{
    size_t n = strlen(s);
    if (!n || n > 24 || s[0] < 'a' || s[0] > 'z') return false;
    for (; *s; s++)
        if (!((*s >= 'a' && *s <= 'z') || (*s >= '0' && *s <= '9') || *s == '_')) return false;
    return true;
}

/* As badge_script's app_path_ok: letters, digits, _ - . and '/' between parts; no hidden parts. */
static bool path_ok(const char *p)
{
    size_t n = strlen(p);
    if (n < 1 || n > MAX_PATH || *p == '/' || p[n - 1] == '/') return false;
    for (const char *q = p; *q; q++) {
        char c = *q;
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '-' ||
              c == '.' || c == '/'))
            return false;
        if (c == '/' && q[1] == '/') return false;
        if ((q == p || q[-1] == '/') && c == '.') return false;
    }
    return true;
}

static bool hex64(const char *s)
{
    if (strlen(s) != 64) return false;
    for (; *s; s++)
        if (!((*s >= '0' && *s <= '9') || (*s >= 'a' && *s <= 'f'))) return false;
    return true;
}

static void blob_path(const char *sha, const char *suffix, char out[64])
{
    snprintf(out, 64, "blobs/%.*s%s", BLOB_NAME, sha, suffix);
}

/* Parse and check a manifest; NULL with *why. */
static cJSON *manifest_parse(const char *name, const char *text, const char **why)
{
    cJSON *m = cJSON_Parse(text);
    const cJSON *nm = cJSON_GetObjectItem(m, "name"), *files = cJSON_GetObjectItem(m, "files");
    const cJSON *mem = cJSON_GetObjectItem(m, "memory_kb");
    *why = NULL;
    if (!cJSON_IsObject(m) || !cJSON_IsObject(files)) *why = "the manifest is not {name, files: {...}}";
    else if (!cJSON_IsString(nm) || strcmp(nm->valuestring, name)) *why = "the manifest names another app";
    else if (mem && (!cJSON_IsNumber(mem) || mem->valuedouble < 0 || mem->valuedouble > MAX_MEMORY_KB))
        *why = "memory_kb: 0 to 2048";
    else if (cJSON_GetArraySize(files) > MAX_FILES) *why = "more than 256 files";
    else if (!cJSON_GetObjectItem(files, "main.lua")) *why = "the app has no main.lua";
    double total = 0;
    for (const cJSON *f = files ? files->child : NULL; f && !*why; f = f->next) {
        const cJSON *size = cJSON_GetObjectItem(f, "size"), *sha = cJSON_GetObjectItem(f, "sha256");
        if (!path_ok(f->string)) *why = "a file path is not letters, digits, _ - . and / (63 at most)";
        else if (!cJSON_IsNumber(size) || size->valuedouble < 0 || size->valuedouble > MAX_FILE) *why = "a file is over 12 MB";
        else if (!cJSON_IsString(sha) || !hex64(sha->valuestring)) *why = "a file's sha256 is not 64 hex digits";
        else total += size->valuedouble;
    }
    if (!*why && total > 14.0 * 1024 * 1024) *why = "the app is over 14 MB";
    if (*why) {
        cJSON_Delete(m);
        return NULL;
    }
    return m;
}

static char *read_all(const char *path, size_t max, size_t *len)
{
    long n = jv_app_size(path);
    if (n < 0 || (size_t)n > max) return NULL;
    char *b = jv_alloc_big((size_t)n + 1);
    if (!b) return NULL;
    if (jv_app_read(path, 0, b, (size_t)n) != n) {
        free(b);
        return NULL;
    }
    b[n] = 0;
    if (len) *len = (size_t)n;
    return b;
}

/* The names of the apps kept: "<name>.json" in the root. Returns how many (names[i] < 25). */
static int app_names(char names[][25], int max)
{
    char *list = jv_alloc_big(4096);
    if (!list) return 0;
    int k = 0, n = jv_app_list("", list, 4096);
    for (char *p = list, *e; n > 0 && k < max && (e = strchr(p, '\n')); p = e + 1) {
        *e = 0;
        size_t l = strlen(p);
        if (l > 5 && l - 5 <= 24 && !strcmp(p + l - 5, ".json")) {
            p[l - 5] = 0;
            if (name_ok(p)) snprintf(names[k++], 25, "%s", p);
        }
    }
    free(list);
    return k;
}

/* hello's "apps": {name: SHA-256 of its manifest} */
static void tell_apps(void)
{
    if (!s_client) return;
    static char names[MAX_APPS][25];
    int n = app_names(names, MAX_APPS);
    cJSON *o = cJSON_CreateObject();
    for (int i = 0; i < n; i++) {
        char path[40], hex[65];
        snprintf(path, sizeof path, "%s.json", names[i]);
        size_t len = 0;
        char *m = read_all(path, MAX_MANIFEST, &len);
        if (!m) continue;
        uint8_t h[32];
        jv_sha256((const uint8_t *)m, len, h);
        jv_sha256_hex(h, hex);
        cJSON_AddStringToObject(o, names[i], hex);
        free(m);
    }
    char *s = cJSON_PrintUnformatted(o);
    cJSON_Delete(o);
    jv_client_apps(s_client, s ? s : "{}");
    free(s);
}

/* Remove the blobs no manifest names (and the pieces no install wants). */
static void collect(void)
{
    static char names[MAX_APPS][25];
    int napps = app_names(names, MAX_APPS);
    int cap = 64, used = 0;
    char (*keep)[BLOB_NAME + 1] = jv_alloc_big((size_t)cap * (BLOB_NAME + 1));
    char *list = jv_alloc_big(LIST_BYTES);
    if (!keep || !list) goto out;
    for (int a = 0; a < napps; a++) {
        char path[40];
        snprintf(path, sizeof path, "%s.json", names[a]);
        char *text = read_all(path, MAX_MANIFEST, NULL);
        cJSON *m = text ? cJSON_Parse(text) : NULL;
        free(text);
        if (!m) goto out;                          /* a manifest we cannot read: remove nothing */
        for (const cJSON *f = cJSON_GetObjectItem(m, "files") ? cJSON_GetObjectItem(m, "files")->child : NULL; f; f = f->next) {
            const cJSON *sha = cJSON_GetObjectItem(f, "sha256");
            if (!cJSON_IsString(sha) || strlen(sha->valuestring) < BLOB_NAME) continue;
            if (used == cap) {
                void *more = jv_alloc_big((size_t)cap * 2 * (BLOB_NAME + 1));
                if (!more) {
                    cJSON_Delete(m);
                    goto out;
                }
                memcpy(more, keep, (size_t)cap * (BLOB_NAME + 1));
                free(keep);
                keep = more;
                cap *= 2;
            }
            snprintf(keep[used++], BLOB_NAME + 1, "%.*s", BLOB_NAME, sha->valuestring);
        }
        cJSON_Delete(m);
    }
    int n = jv_app_list("blobs", list, LIST_BYTES);
    for (char *p = list, *e; n > 0 && (e = strchr(p, '\n')); p = e + 1) {
        *e = 0;
        size_t l = strlen(p);
        bool part = l == BLOB_NAME + 5 && !strcmp(p + BLOB_NAME, ".part");
        bool wanted = false;
        if (part) {
            for (int i = 0; s_in.active && i < s_in.n && !wanted; i++) wanted = !strncmp(s_in.need[i].sha, p, BLOB_NAME);
        } else if (l == BLOB_NAME) {
            for (int i = 0; i < used && !wanted; i++) wanted = !strcmp(keep[i], p);
        }
        if (!wanted) {
            char path[80];
            snprintf(path, sizeof path, "blobs/%s", p);
            jv_app_remove(path);
        }
    }
out:
    free(keep);
    free(list);
}

/* ---------------------------------------------------------------- answers */
static char *reply(cJSON *a)
{
    char *s = cJSON_PrintUnformatted(a);
    cJSON_Delete(a);
    return s;
}

static cJSON *msg(const char *type, const char *name)
{
    cJSON *a = cJSON_CreateObject();
    cJSON_AddNumberToObject(a, "v", 1);
    cJSON_AddStringToObject(a, "type", type);
    cJSON_AddStringToObject(a, "name", name);
    return a;
}

static char *status(const char *name, const char *error, const char *hash)
{
    cJSON *a = msg("app_status", name);
    cJSON_AddBoolToObject(a, "ok", error == NULL);
    if (error) cJSON_AddStringToObject(a, "error", error);
    else cJSON_AddStringToObject(a, "hash", hash);
    jv_log("apps: %s %s", name, error ? error : *hash ? "installed" : "removed");
    return reply(a);
}

static void install_end(void)
{
    free(s_in.manifest);
    free(s_in.need);
    memset(&s_in, 0, sizeof s_in);
    s_in.hashing = -1;
}

static void changed(void)
{
    jv_lock(s_mu);
    s_gen++;
    jv_unlock(s_mu);
}

/* Every file is in: the manifest last, so a restart before this leaves the old version whole. */
static char *install_finish(void)
{
    char tmp[40], path[40], name[25], hash[65];
    snprintf(name, sizeof name, "%s", s_in.name);
    snprintf(hash, sizeof hash, "%s", s_in.hash);
    snprintf(tmp, sizeof tmp, "%s.json.new", name);
    snprintf(path, sizeof path, "%s.json", name);
    bool ok = jv_app_write(tmp, 0, s_in.manifest, strlen(s_in.manifest)) && jv_app_rename(tmp, path);
    install_end();
    changed();
    collect();
    tell_apps();
    return status(name, ok ? NULL : "could not write the manifest", hash);
}

static char *install_fail(const char *error)
{
    char name[25];
    snprintf(name, sizeof name, "%s", s_in.name);
    install_end();
    return status(name, error, "");
}

static char *ack(const need_t *n)
{
    cJSON *a = msg("app_ack", s_in.name);
    cJSON_AddStringToObject(a, "sha", n->sha);
    cJSON_AddNumberToObject(a, "have", n->have);
    return reply(a);
}

char *apps_on_app(const char *name, const char *manifest, void *user)
{
    (void)user;
    if (!name_ok(name)) return status(name, "bad app name", "");
    if (s_in.active) install_end();                /* a new install replaces one left unfinished */
    if (!*manifest) {                              /* remove the app */
        char path[40];
        snprintf(path, sizeof path, "%s.json", name);
        bool ok = jv_app_remove(path);
        changed();
        collect();
        tell_apps();
        return status(name, ok ? NULL : "could not remove it", "");
    }
    if (strlen(manifest) > MAX_MANIFEST) return status(name, "the manifest is over 48 KB", "");
    const char *why;
    cJSON *m = manifest_parse(name, manifest, &why);
    if (!m) return status(name, why, "");
    const cJSON *files = cJSON_GetObjectItem(m, "files");
    int count = cJSON_GetArraySize(files);
    need_t *need = jv_alloc_big(sizeof(need_t) * (size_t)(count ? count : 1));
    char *copy = jv_alloc_big(strlen(manifest) + 1);
    if (!need || !copy) {
        free(need);
        free(copy);
        cJSON_Delete(m);
        return status(name, "no memory for the install", "");
    }
    strcpy(copy, manifest);
    int n = 0;
    double missing = 0;
    for (const cJSON *f = files->child; f; f = f->next) {
        const char *sha = cJSON_GetObjectItem(f, "sha256")->valuestring;
        uint32_t size = (uint32_t)cJSON_GetObjectItem(f, "size")->valuedouble;
        bool dup = false;
        for (int i = 0; i < n && !dup; i++) dup = !strcmp(need[i].sha, sha);
        char p[64];
        blob_path(sha, "", p);
        if (dup || jv_app_size(p) == (long)size) continue;     /* kept already (this app or another) */
        blob_path(sha, ".part", p);
        long have = jv_app_size(p);
        if (have < 0 || have > (long)size) {
            if (have > 0) jv_app_remove(p);
            have = 0;
        }
        snprintf(need[n].sha, sizeof need[n].sha, "%s", sha);
        need[n].size = size;
        need[n].have = (uint32_t)have;
        missing += size - (uint32_t)have;
        n++;
    }
    cJSON_Delete(m);
    long long room = jv_app_free();
    if (room >= 0 && missing + ROOM_SPARE > (double)room) {
        free(need);
        free(copy);
        char why2[96];
        snprintf(why2, sizeof why2, "not enough room on the badge (%.0f KB more, %lld KB free)", missing / 1024,
                 room / 1024);
        return status(name, why2, "");
    }
    s_in.active = true;
    snprintf(s_in.name, sizeof s_in.name, "%s", name);
    s_in.manifest = copy;
    uint8_t h[32];
    jv_sha256((const uint8_t *)manifest, strlen(manifest), h);
    jv_sha256_hex(h, s_in.hash);
    s_in.need = need;
    s_in.n = n;
    s_in.hashing = -1;
    if (!n) return install_finish();
    cJSON *a = msg("app_need", name);
    cJSON *list = cJSON_AddArrayToObject(a, "files");
    for (int i = 0; i < n; i++) {
        cJSON *f = cJSON_CreateObject();
        cJSON_AddStringToObject(f, "sha", need[i].sha);
        cJSON_AddNumberToObject(f, "size", need[i].size);
        cJSON_AddNumberToObject(f, "have", need[i].have);
        cJSON_AddItemToArray(list, f);
    }
    jv_log("apps: %s: %d files to fetch (%.0f KB)", name, n, missing / 1024);
    return reply(a);
}

/* The hash of the piece already kept for need i (after a restart, or another file in between). */
static bool rehash(int i)
{
    need_t *n = &s_in.need[i];
    char p[64];
    blob_path(n->sha, ".part", p);
    jv_sha256_init(&s_in.h);
    s_in.hashing = -1;
    if (!n->have) {
        s_in.hashing = i;
        return true;
    }
    uint8_t *buf = jv_alloc_big(4096);
    if (!buf) return false;
    bool ok = true;
    for (uint32_t at = 0; at < n->have && ok;) {
        uint32_t k = n->have - at < 4096 ? n->have - at : 4096;
        ok = jv_app_read(p, at, buf, k) == (long)k;
        if (ok) jv_sha256_update(&s_in.h, buf, k);
        at += k;
    }
    free(buf);
    if (ok) s_in.hashing = i;
    return ok;
}

char *apps_on_data(const char *name, const char *sha, size_t offset, const uint8_t *data, size_t len, void *user)
{
    (void)user;
    if (!s_in.active || strcmp(name, s_in.name)) return status(name, "no install of this app is going on", "");
    int i = 0;
    while (i < s_in.n && strcmp(s_in.need[i].sha, sha)) i++;
    if (i == s_in.n) return install_fail("app_data for a file the app does not need");
    need_t *n = &s_in.need[i];
    if (offset != n->have || n->have == n->size) return ack(n);     /* out of step: where it stands */
    if (n->have + len > n->size) return install_fail("more bytes than the manifest says");
    if (s_in.hashing != i && !rehash(i)) {         /* the piece kept cannot be read: start the file again */
        char p[64];
        blob_path(n->sha, ".part", p);
        jv_app_remove(p);
        n->have = 0;
        rehash(i);
        return ack(n);
    }
    char part[64];
    blob_path(n->sha, ".part", part);
    if (!jv_app_write(part, offset, data, len)) return install_fail("could not write to the badge's flash");
    jv_sha256_update(&s_in.h, data, len);
    n->have += (uint32_t)len;
    if (n->have == n->size) {
        uint8_t h[32];
        char hex[65], blob[64];
        jv_sha256_final(&s_in.h, h);
        jv_sha256_hex(h, hex);
        s_in.hashing = -1;
        if (strcmp(hex, n->sha)) {
            jv_app_remove(part);
            n->have = 0;
            return install_fail("a file arrived damaged (its SHA-256 differs)");
        }
        blob_path(n->sha, "", blob);
        if (!jv_app_rename(part, blob)) return install_fail("could not keep a file in the badge's flash");
        bool all = true;
        for (int k = 0; k < s_in.n && all; k++) all = s_in.need[k].have == s_in.need[k].size;
        if (all) return install_finish();
    }
    return ack(n);
}

/* ---------------------------------------------------------------- the running program's reads */
/* s_cur for `name` (s_mu held). */
static void load_table(const char *name)
{
    if (!strcmp(s_cur.name, name) && s_cur.gen == s_gen) return;
    free(s_cur.e);
    memset(&s_cur, 0, sizeof s_cur);
    snprintf(s_cur.name, sizeof s_cur.name, "%s", name);
    s_cur.gen = s_gen;
    s_cur.memory_kb = -1;
    char path[40];
    snprintf(path, sizeof path, "%s.json", name);
    char *text = name_ok(name) ? read_all(path, MAX_MANIFEST, NULL) : NULL;
    cJSON *m = text ? cJSON_Parse(text) : NULL;
    free(text);
    const cJSON *files = cJSON_GetObjectItem(m, "files"), *mem = cJSON_GetObjectItem(m, "memory_kb");
    int count = cJSON_GetArraySize(files);
    if (cJSON_IsObject(files) && count > 0 && (s_cur.e = jv_alloc_big(sizeof(entry_t) * (size_t)count))) {
        for (const cJSON *f = files->child; f; f = f->next) {
            const cJSON *sha = cJSON_GetObjectItem(f, "sha256"), *size = cJSON_GetObjectItem(f, "size");
            if (!cJSON_IsString(sha) || !cJSON_IsNumber(size) || strlen(f->string) > MAX_PATH) continue;
            entry_t *e = &s_cur.e[s_cur.n++];
            snprintf(e->path, sizeof e->path, "%s", f->string);
            snprintf(e->blob, sizeof e->blob, "%.*s", BLOB_NAME, sha->valuestring);
            e->size = (uint32_t)size->valuedouble;
        }
        s_cur.memory_kb = cJSON_IsNumber(mem) ? mem->valueint : 0;
    }
    cJSON_Delete(m);
}

int apps_memory_kb(const char *name)
{
    if (!s_mu) return -1;
    jv_lock(s_mu);
    load_table(name);
    int kb = s_cur.memory_kb;
    jv_unlock(s_mu);
    return kb;
}

char *apps_file(const char *app, const char *path, size_t *len)
{
    if (!s_mu) return NULL;
    char blob[64] = "";
    uint32_t size = 0;
    jv_lock(s_mu);
    load_table(app);
    for (int i = 0; i < s_cur.n; i++) {
        if (strcmp(s_cur.e[i].path, path)) continue;
        snprintf(blob, sizeof blob, "blobs/%s", s_cur.e[i].blob);
        size = s_cur.e[i].size;
        break;
    }
    jv_unlock(s_mu);
    if (!blob[0]) return NULL;
    char *b = jv_alloc_big((size_t)size + 1);
    if (!b) return NULL;
    if (jv_app_read(blob, 0, b, size) != (long)size) {
        free(b);
        return NULL;
    }
    b[size] = 0;
    *len = size;
    return b;
}

/* ---------------------------------------------------------------- start */
void apps_init(jv_client_t *client)
{
    s_client = client;
    if (!s_mu) s_mu = jv_mutex_new();
    /* A restart between removing "<name>.json" and renaming "<name>.json.new" over it. */
    char *list = jv_alloc_big(4096);
    int n = list ? jv_app_list("", list, 4096) : -1;
    for (char *p = list, *e; n > 0 && (e = strchr(p, '\n')); p = e + 1) {
        *e = 0;
        size_t l = strlen(p);
        if (l <= 9 || strcmp(p + l - 9, ".json.new")) continue;
        char done[40];
        snprintf(done, sizeof done, "%.*s", (int)(l - 4), p);
        if (jv_app_size(done) < 0) jv_app_rename(p, done);
        else jv_app_remove(p);
    }
    free(list);
    tell_apps();
}
