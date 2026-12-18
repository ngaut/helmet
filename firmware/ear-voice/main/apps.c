/* Apps Jarvis installs on the badge (apps.h). SPDX-License-Identifier: Apache-2.0 */
#include "apps.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "badge_script.h"           /* the names and paths it takes */
#include "cJSON.h"
#include "jv_crypto.h"
#include "jv_port.h"

#define MAX_FILES 256                       /* in one app */
#define MAX_FILE (12 * 1024 * 1024)
#define MAX_TOTAL (14 * 1024 * 1024)
#define MAX_MANIFEST (48 * 1024)
#define MAX_APPS 32
#define ROOM_SPARE (128 * 1024)             /* left free on the partition (FAT and wear levelling need some) */
#define LIST_BYTES (64 * 1024)
#define BLOB_NAME 32                        /* hex digits of the SHA-256 in a file's name (FAT names stop at 64) */
#define EMPTY_SHA "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"   /* of no bytes */

typedef char app_name_t[25];

static jv_client_t *s_client;
static jv_mutex_t *s_mu;                    /* s_cur and s_gen: the running program reads, the network task installs */
static uint32_t s_gen = 1;                  /* changes with every install or removal */
static bool s_store;                        /* jv_app_open() worked */

/* The app the running program reads from: its manifest as a table. */
typedef struct {
    char path[BADGE_SCRIPT_MAX_PATH + 1];
    char blob[BLOB_NAME + 1];
    uint32_t size;
} entry_t;
static struct {
    app_name_t name;
    uint32_t gen;
    int memory_kb;                          /* -1: no such app */
    int n;
    entry_t *e;                             /* PSRAM */
} s_cur;

/* The install going on (the network task only). */
typedef struct {
    char sha[65];
    uint32_t size, have;
} need_t;
static struct {
    bool active;
    app_name_t name;
    char *manifest;                         /* as signed */
    char hash[65];                          /* its SHA-256 */
    need_t *need;
    int n;
    int hashing;                            /* the need whose bytes [0, have) are in h; -1: none */
    jv_sha256_t h;
} s_in = {.hashing = -1};

/* ---------------------------------------------------------------- names, paths, manifests */
static void manifest_path(const char *name, const char *suffix, char out[48])
{
    snprintf(out, 48, "%s.json%s", name, suffix);
}

static void blob_path(const char *sha, const char *suffix, char out[64])
{
    snprintf(out, 64, "blobs/%.*s%s", BLOB_NAME, sha, suffix);
}

static bool hex64(const char *s)
{
    if (strlen(s) != 64) return false;
    for (; *s; s++)
        if (!((*s >= '0' && *s <= '9') || (*s >= 'a' && *s <= 'f'))) return false;
    return true;
}

static const cJSON *first_file(const cJSON *m)
{
    const cJSON *files = cJSON_GetObjectItem(m, "files");
    return cJSON_IsObject(files) ? files->child : NULL;
}

/* Parse and check a manifest: NULL with *why. */
static cJSON *manifest_parse(const char *name, const char *text, const char **why)
{
    cJSON *m = cJSON_Parse(text);
    const cJSON *nm = cJSON_GetObjectItem(m, "name"), *files = cJSON_GetObjectItem(m, "files");
    const cJSON *mem = cJSON_GetObjectItem(m, "memory_kb");
    *why = NULL;
    if (!cJSON_IsObject(m) || !cJSON_IsObject(files)) *why = "the manifest is not {name, files: {...}}";
    else if (!cJSON_IsString(nm) || strcmp(nm->valuestring, name)) *why = "the manifest names another app";
    else if (mem && (!cJSON_IsNumber(mem) || mem->valuedouble < 0 || mem->valuedouble * 1024 > BADGE_SCRIPT_MAX_APP_MEMORY))
        *why = "memory_kb: 0 to 2048";
    else if (cJSON_GetArraySize(files) > MAX_FILES) *why = "more than 256 files";
    else if (!cJSON_GetObjectItemCaseSensitive(files, "main.lua")) *why = "the app has no main.lua";
    double total = 0;
    for (const cJSON *f = *why ? NULL : files->child; f && !*why; f = f->next) {
        const cJSON *size = cJSON_GetObjectItem(f, "size"), *sha = cJSON_GetObjectItem(f, "sha256");
        if (!badge_script_path_ok(f->string)) *why = "a file path is not letters, digits, _ - . and / (63 at most)";
        else if (!cJSON_IsNumber(size) || size->valuedouble < 0 || size->valuedouble != (double)(uint32_t)size->valuedouble)
            *why = "a file's size is not a whole number of bytes";
        else if (size->valuedouble > MAX_FILE) *why = "a file is over 12 MB";
        else if (!cJSON_IsString(sha) || !hex64(sha->valuestring)) *why = "a file's sha256 is not 64 hex digits";
        else if (size->valuedouble == 0 && strcmp(sha->valuestring, EMPTY_SHA)) *why = "an empty file's sha256 is not that of no bytes";
        else total += size->valuedouble;
    }
    if (!*why && total > MAX_TOTAL) *why = "the app is over 14 MB";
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

/* The manifest of the app `name` as kept, parsed; NULL when there is none (or it is unreadable). */
static cJSON *manifest_kept(const char *name, char hash[65])
{
    char path[48];
    manifest_path(name, "", path);
    size_t len = 0;
    char *text = badge_script_name_ok(name) ? read_all(path, MAX_MANIFEST, &len) : NULL;
    if (text && hash) jv_sha256_text(text, len, hash);
    cJSON *m = text ? cJSON_Parse(text) : NULL;
    free(text);
    return m;
}

/* The names of the apps kept ("<name>.json" in the root), the first max of them. Returns how many
   there are (more than max when they did not all fit), -1 when the list could not be read whole. */
static int app_names(app_name_t names[], int max)
{
    char *list = jv_alloc_big(LIST_BYTES);
    if (!list) return -1;
    int k = 0, n = jv_app_list("", list, LIST_BYTES);         /* -1: no folder yet, no apps */
    bool whole = n < 0 || strlen(list) + 2 + 64 <= LIST_BYTES;   /* (jv_app_list stops at a name that does not fit) */
    for (char *p = list, *e; n > 0 && (e = strchr(p, '\n')); p = e + 1) {
        *e = 0;
        size_t l = strlen(p);
        if (l <= 5 || strcmp(p + l - 5, ".json")) continue;
        p[l - 5] = 0;
        if (!badge_script_name_ok(p)) continue;
        if (k < max) snprintf(names[k], sizeof names[0], "%s", p);
        k++;
    }
    free(list);
    return whole ? k : -1;
}

static bool kept(const char *name)
{
    char path[48];
    manifest_path(name, "", path);
    return jv_app_size(path) >= 0;
}

/* hello's "apps": {name: SHA-256 of its manifest} */
static void tell_apps(void)
{
    if (!s_client) return;
    static app_name_t names[MAX_APPS];
    int n = app_names(names, MAX_APPS);
    cJSON *o = cJSON_CreateObject();
    for (int i = 0; i < n && i < MAX_APPS; i++) {
        char hash[65];
        cJSON *m = manifest_kept(names[i], hash);
        if (m) cJSON_AddStringToObject(o, names[i], hash);
        cJSON_Delete(m);
    }
    char *s = cJSON_PrintUnformatted(o);
    cJSON_Delete(o);
    jv_client_apps(s_client, s ? s : "{}");
    free(s);
}

/* ---------------------------------------------------------------- removing what nothing names */
typedef struct {
    char (*blob)[BLOB_NAME + 1];
    int n, cap;
} blob_set_t;

static bool set_add(blob_set_t *set, const char *sha)
{
    if (set->n == set->cap) {
        int cap = set->cap ? set->cap * 2 : 64;
        void *more = jv_alloc_big((size_t)cap * (BLOB_NAME + 1));
        if (!more) return false;
        if (set->n) memcpy(more, set->blob, (size_t)set->n * (BLOB_NAME + 1));
        free(set->blob);
        set->blob = more;
        set->cap = cap;
    }
    snprintf(set->blob[set->n++], BLOB_NAME + 1, "%.*s", BLOB_NAME, sha);
    return true;
}

static bool set_has(const blob_set_t *set, const char *blob)
{
    for (int i = 0; i < set->n; i++)
        if (!strcmp(set->blob[i], blob)) return true;
    return false;
}

/* The files the kept manifests name. false: not every manifest could be read (then nothing may go). */
static bool referenced(blob_set_t *set)
{
    static app_name_t names[MAX_APPS];
    int n = app_names(names, MAX_APPS);
    if (n < 0 || n > MAX_APPS) return false;
    for (int a = 0; a < n; a++) {
        cJSON *m = manifest_kept(names[a], NULL);
        if (!m) return false;
        bool ok = true;
        for (const cJSON *f = first_file(m); f && ok; f = f->next) {
            const cJSON *sha = cJSON_GetObjectItem(f, "sha256");
            if (cJSON_IsString(sha) && strlen(sha->valuestring) >= BLOB_NAME) ok = set_add(set, sha->valuestring);
        }
        cJSON_Delete(m);
        if (!ok) return false;
    }
    return true;
}

static bool install_wants(const char *part)
{
    for (int i = 0; s_in.active && i < s_in.n; i++)
        if (!strncmp(s_in.need[i].sha, part, BLOB_NAME)) return true;
    return false;
}

/* Remove the files no manifest names, and the pieces no install wants. */
static void collect(void)
{
    blob_set_t keep = {0};
    char *list = jv_alloc_big(LIST_BYTES);
    int n = list && referenced(&keep) ? jv_app_list("blobs", list, LIST_BYTES) : -1;
    for (char *p = list, *e; n > 0 && (e = strchr(p, '\n')); p = e + 1) {
        *e = 0;
        size_t l = strlen(p);
        bool part = l == BLOB_NAME + 5 && !strcmp(p + BLOB_NAME, ".part");
        bool wanted = part ? install_wants(p) : l == BLOB_NAME && set_has(&keep, p);
        if (!wanted) {
            char path[80];
            snprintf(path, sizeof path, "blobs/%s", p);
            jv_app_remove(path);
        }
    }
    free(keep.blob);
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

static char *ack(const need_t *n)
{
    cJSON *a = msg("app_ack", s_in.name);
    cJSON_AddStringToObject(a, "sha", n->sha);
    cJSON_AddNumberToObject(a, "have", n->have);
    return reply(a);
}

static char *need_list(void)
{
    cJSON *a = msg("app_need", s_in.name);
    cJSON *list = cJSON_AddArrayToObject(a, "files");
    for (int i = 0; i < s_in.n; i++) {
        cJSON *f = cJSON_CreateObject();
        cJSON_AddStringToObject(f, "sha", s_in.need[i].sha);
        cJSON_AddNumberToObject(f, "size", s_in.need[i].size);
        cJSON_AddNumberToObject(f, "have", s_in.need[i].have);
        cJSON_AddItemToArray(list, f);
    }
    return reply(a);
}

/* ---------------------------------------------------------------- installing */
static void changed(void)
{
    jv_lock(s_mu);
    s_gen++;
    jv_unlock(s_mu);
}

static void install_end(void)
{
    free(s_in.manifest);
    free(s_in.need);
    memset(&s_in, 0, sizeof s_in);
    s_in.hashing = -1;
}

/* Every file is in: the manifest last, so a restart before this leaves the old version whole. */
static char *install_finish(void)
{
    char tmp[48], path[48], hash[65];
    app_name_t name;
    snprintf(name, sizeof name, "%s", s_in.name);
    snprintf(hash, sizeof hash, "%s", s_in.hash);
    manifest_path(name, ".new", tmp);
    manifest_path(name, "", path);
    bool ok = jv_app_write(tmp, 0, s_in.manifest, strlen(s_in.manifest)) && jv_app_rename(tmp, path);
    install_end();
    changed();
    collect();
    tell_apps();
    return status(name, ok ? NULL : "could not write the manifest", hash);
}

static char *install_fail(const char *error)
{
    app_name_t name;
    snprintf(name, sizeof name, "%s", s_in.name);
    install_end();
    return status(name, error, "");
}

static char *remove_app(const char *name)
{
    char path[48];
    manifest_path(name, "", path);
    bool ok = jv_app_remove(path);
    changed();
    collect();
    tell_apps();
    return status(name, ok ? NULL : "could not remove it", "");
}

/* What the manifest m names that the badge does not keep: into need (one per file, a file two
   paths share once), with what an interrupted install left. Returns how many; *missing: bytes. */
static int plan(const cJSON *m, need_t *need, double *missing)
{
    int n = 0;
    *missing = 0;
    for (const cJSON *f = first_file(m); f; f = f->next) {
        const char *sha = cJSON_GetObjectItem(f, "sha256")->valuestring;
        uint32_t size = (uint32_t)cJSON_GetObjectItem(f, "size")->valuedouble;
        bool dup = false;
        for (int i = 0; i < n && !dup; i++) dup = !strcmp(need[i].sha, sha);
        char p[64];
        blob_path(sha, "", p);
        if (dup || jv_app_size(p) == (long)size) continue;     /* kept already (this app or another) */
        if (!size) {                               /* empty: nothing to send, made here */
            jv_app_write(p, 0, "", 0);
            continue;
        }
        blob_path(sha, ".part", p);
        long have = jv_app_size(p);
        if (have < 0 || have > (long)size) {
            if (have > 0) jv_app_remove(p);
            have = 0;
        }
        snprintf(need[n].sha, sizeof need[n].sha, "%s", sha);
        need[n].size = size;
        need[n].have = (uint32_t)have;
        *missing += size - (uint32_t)have;
        n++;
    }
    return n;
}

char *apps_on_app(const char *name, const char *manifest, void *user)
{
    (void)user;
    if (!badge_script_name_ok(name)) return status(name, "bad app name", "");
    if (s_in.active) install_end();                /* a new install replaces one left unfinished */
    if (!s_store) return status(name, "this badge has no room for apps (no appdata partition)", "");
    if (!*manifest) return remove_app(name);
    if (!kept(name)) {
        static app_name_t names[MAX_APPS];
        if (app_names(names, MAX_APPS) >= MAX_APPS) return status(name, "the badge keeps 32 apps at most: remove one first", "");
    }
    if (strlen(manifest) > MAX_MANIFEST) return status(name, "the manifest is over 48 KB", "");
    const char *why;
    cJSON *m = manifest_parse(name, manifest, &why);
    if (!m) return status(name, why, "");
    int count = cJSON_GetArraySize(cJSON_GetObjectItem(m, "files"));
    need_t *need = jv_alloc_big(sizeof(need_t) * (size_t)(count ? count : 1));
    char *copy = jv_alloc_big(strlen(manifest) + 1);
    if (!need || !copy) {
        free(need);
        free(copy);
        cJSON_Delete(m);
        return status(name, "no memory for the install", "");
    }
    double missing;
    int n = plan(m, need, &missing);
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
    strcpy(copy, manifest);
    s_in.active = true;
    snprintf(s_in.name, sizeof s_in.name, "%s", name);
    s_in.manifest = copy;
    jv_sha256_text(manifest, strlen(manifest), s_in.hash);
    s_in.need = need;
    s_in.n = n;
    s_in.hashing = -1;
    if (!n) return install_finish();
    jv_log("apps: %s: %d files to fetch (%.0f KB)", name, n, missing / 1024);
    return need_list();
}

/* The hash of the bytes already kept for need i (after a restart, or another file in between). */
static bool rehash(int i)
{
    need_t *n = &s_in.need[i];
    char p[64];
    blob_path(n->sha, ".part", p);
    jv_sha256_init(&s_in.h);
    s_in.hashing = -1;
    uint8_t *buf = n->have ? jv_alloc_big(4096) : NULL;
    if (n->have && !buf) return false;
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

/* need i is complete: check it and keep it under its name. NULL, or why not. */
static const char *complete(need_t *n, const char *part)
{
    uint8_t h[32];
    char hex[65], blob[64];
    jv_sha256_final(&s_in.h, h);
    jv_hex(h, 32, hex);
    s_in.hashing = -1;
    if (strcmp(hex, n->sha)) {
        jv_app_remove(part);
        n->have = 0;
        return "a file arrived damaged (its SHA-256 differs)";
    }
    blob_path(n->sha, "", blob);
    return jv_app_rename(part, blob) ? NULL : "could not keep a file in the badge's flash";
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
    char part[64];
    blob_path(n->sha, ".part", part);
    if (s_in.hashing != i && !rehash(i)) {         /* the bytes kept cannot be read: the file again */
        jv_app_remove(part);
        n->have = 0;
        rehash(i);
        return ack(n);
    }
    if (!jv_app_write(part, offset, data, len)) return install_fail("could not write to the badge's flash");
    jv_sha256_update(&s_in.h, data, len);
    n->have += (uint32_t)len;
    if (n->have < n->size) return ack(n);
    const char *err = complete(n, part);
    if (err) return install_fail(err);
    for (int k = 0; k < s_in.n; k++)
        if (s_in.need[k].have != s_in.need[k].size) return ack(n);
    return install_finish();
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
    cJSON *m = manifest_kept(name, NULL);
    const cJSON *mem = cJSON_GetObjectItem(m, "memory_kb");
    int count = cJSON_GetArraySize(cJSON_GetObjectItem(m, "files"));
    if (count > 0 && (s_cur.e = jv_alloc_big(sizeof(entry_t) * (size_t)count))) {
        for (const cJSON *f = first_file(m); f; f = f->next) {
            const cJSON *sha = cJSON_GetObjectItem(f, "sha256"), *size = cJSON_GetObjectItem(f, "size");
            if (!cJSON_IsString(sha) || !cJSON_IsNumber(size) || strlen(f->string) > BADGE_SCRIPT_MAX_PATH) continue;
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

/* Where the app's file `path` is kept ("blobs/..."), false when the app has none. */
static bool blob_of(const char *app, const char *path, char blob[64], uint32_t *size)
{
    if (!s_mu) return false;
    blob[0] = 0;
    jv_lock(s_mu);
    load_table(app);
    for (int i = 0; i < s_cur.n && !blob[0]; i++) {
        if (strcmp(s_cur.e[i].path, path)) continue;
        snprintf(blob, 64, "blobs/%s", s_cur.e[i].blob);
        *size = s_cur.e[i].size;
    }
    jv_unlock(s_mu);
    return blob[0] != 0;
}

char *apps_file(const char *app, const char *path, size_t *len)
{
    char blob[64];
    uint32_t size = 0;
    return blob_of(app, path, blob, &size) ? read_all(blob, size, len) : NULL;
}

long apps_read(const char *app, const char *path, size_t offset, void *buf, size_t n)
{
    char blob[64];
    uint32_t size = 0;
    if (!blob_of(app, path, blob, &size)) return -1;
    if (!buf) return (long)size;
    if (offset >= size) return 0;
    if (n > size - offset) n = size - offset;
    return jv_app_read(blob, offset, buf, n);
}

/* ---------------------------------------------------------------- start */
void apps_init(jv_client_t *client)
{
    s_client = client;
    if (!s_mu) s_mu = jv_mutex_new();
    s_store = jv_app_open();
    if (!s_store) jv_log("apps: no storage for apps");
    /* A restart between removing "<name>.json" and renaming "<name>.json.new" over it. */
    char *list = s_store ? jv_alloc_big(LIST_BYTES) : NULL;
    int n = list ? jv_app_list("", list, LIST_BYTES) : -1;
    for (char *p = list, *e; n > 0 && (e = strchr(p, '\n')); p = e + 1) {
        *e = 0;
        size_t l = strlen(p);
        if (l <= 9 || strcmp(p + l - 9, ".json.new")) continue;
        char done[48];
        snprintf(done, sizeof done, "%.*s", (int)(l - 4), p);
        if (jv_app_size(done) < 0) jv_app_rename(p, done);
        else jv_app_remove(p);
    }
    free(list);
    tell_apps();
}
