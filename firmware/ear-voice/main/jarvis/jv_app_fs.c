/*
 * jv_port.h's app storage on a POSIX file system: the badge's FAT partition (ESP-IDF's VFS) and a
 * PC. The platform gives three things (jv_app_fs.h): the root folder, a wrapper around writes (the
 * badge's touch layer must stay off the I2C bus while flash is written), and a way to run a read
 * where flash may be touched (the badge: not on a task whose stack is in PSRAM).
 * SPDX-License-Identifier: Apache-2.0
 */
#include "jv_app_fs.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "jv_port.h"

#define PATH_MAX_ 192

static bool full(const char *path, char out[PATH_MAX_])
{
    const char *root = jv_app_fs_root();
    if (!root || !*root) return false;
    int n = snprintf(out, PATH_MAX_, "%s%s%s", root, *path ? "/" : "", path);
    return n > 0 && n < PATH_MAX_;
}

/* The root and the folders between it and `p` (a full path under it), made if missing. */
static void make_folders(char *p)
{
    size_t root = strlen(jv_app_fs_root());
    p[root] = 0;
    mkdir(p, 0755);
    p[root] = '/';
    for (char *q = p + root + 1; *q; q++) {
        if (*q != '/') continue;
        *q = 0;
        mkdir(p, 0755);
        *q = '/';
    }
}

static bool write_all(int fd, const void *data, size_t n)
{
    const char *p = data;
    while (n) {
        ssize_t k = write(fd, p, n);
        if (k <= 0) return false;
        p += k;
        n -= (size_t)k;
    }
    return true;
}

bool jv_app_write(const char *path, size_t offset, const void *data, size_t n)
{
    char p[PATH_MAX_];
    if (!full(path, p)) return false;
    jv_app_fs_writing(true);
    make_folders(p);
    int fd = open(p, offset ? O_WRONLY : O_WRONLY | O_CREAT | O_TRUNC, 0644);
    bool ok = fd >= 0 && (!offset || lseek(fd, (off_t)offset, SEEK_SET) == (off_t)offset) && write_all(fd, data, n);
    if (fd >= 0) ok = fsync(fd) == 0 && ok;
    if (fd >= 0) ok = close(fd) == 0 && ok;
    jv_app_fs_writing(false);
    return ok;
}

bool jv_app_remove(const char *path)
{
    char p[PATH_MAX_];
    if (!full(path, p)) return false;
    jv_app_fs_writing(true);
    bool ok = unlink(p) == 0 || errno == ENOENT;
    jv_app_fs_writing(false);
    return ok;
}

bool jv_app_rename(const char *from, const char *to)
{
    char a[PATH_MAX_], b[PATH_MAX_];
    if (!full(from, a) || !full(to, b)) return false;
    jv_app_fs_writing(true);
    /* FAT cannot rename over a file: the old one goes first (apps.c recovers from a restart in
       between). */
    bool ok = (unlink(b) == 0 || errno == ENOENT) && rename(a, b) == 0;
    jv_app_fs_writing(false);
    return ok;
}

/* ---------------------------------------------------------------- reads (jv_app_fs_call) */
typedef struct {
    const char *path;
    size_t offset, n;
    void *buf;
    long result;
} read_t;

static void do_read(void *arg)
{
    read_t *r = arg;
    char p[PATH_MAX_];
    r->result = -1;
    if (!full(r->path, p)) return;
    int fd = open(p, O_RDONLY);
    if (fd < 0) return;
    size_t got = 0;
    if (lseek(fd, (off_t)r->offset, SEEK_SET) == (off_t)r->offset) {
        while (got < r->n) {
            ssize_t k = read(fd, (char *)r->buf + got, r->n - got);
            if (k <= 0) break;
            got += (size_t)k;
        }
    }
    close(fd);
    r->result = (long)got;
}

long jv_app_read(const char *path, size_t offset, void *buf, size_t n)
{
    read_t r = {.path = path, .offset = offset, .n = n, .buf = buf, .result = -1};
    if (!jv_app_fs_call(do_read, &r)) return -1;
    return r.result;
}

static void do_size(void *arg)
{
    read_t *r = arg;
    char p[PATH_MAX_];
    struct stat st;
    r->result = full(r->path, p) && stat(p, &st) == 0 && S_ISREG(st.st_mode) ? (long)st.st_size : -1;
}

long jv_app_size(const char *path)
{
    read_t r = {.path = path, .result = -1};
    if (!jv_app_fs_call(do_size, &r)) return -1;
    return r.result;
}

static void do_list(void *arg)
{
    read_t *r = arg;
    char p[PATH_MAX_];
    r->result = -1;
    if (!full(r->path, p)) return;
    DIR *d = opendir(p);
    if (!d) return;
    char *out = r->buf;
    size_t used = 0;
    long count = 0;
    if (r->n) out[0] = 0;
    for (struct dirent *e; (e = readdir(d));) {
        if (e->d_name[0] == '.') continue;
        size_t k = strlen(e->d_name);
        if (used + k + 2 > r->n) break;
        memcpy(out + used, e->d_name, k);
        used += k;
        out[used++] = '\n';
        out[used] = 0;
        count++;
    }
    closedir(d);
    r->result = count;
}

int jv_app_list(const char *dir, char *buf, size_t size)
{
    read_t r = {.path = dir, .buf = buf, .n = size, .result = -1};
    if (!jv_app_fs_call(do_list, &r)) return -1;
    return (int)r.result;
}
