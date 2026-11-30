/* Pictures in a badge app (media_image.h). SPDX-License-Identifier: Apache-2.0 */
#include "media_image.h"

#include <string.h>

#include "tjpgd.h"

enum { SPR_HEADER = 12 };

static unsigned le16(const uint8_t *p) { return (unsigned)p[0] | (unsigned)p[1] << 8; }

static bool fits(int w, int h)
{
    return w >= 1 && h >= 1 && w <= MEDIA_IMAGE_MAX_SIDE && h <= MEDIA_IMAGE_MAX_SIDE &&
           (long)w * h <= MEDIA_IMAGE_MAX_PIXELS;
}

/* ---------------------------------------------------------------- JPEG (TJpgDec) */
typedef struct {
    const uint8_t *data;
    size_t len, at;
    uint16_t *px;
    int w, h;                                      /* the output (scaled) */
} jpeg_io_t;

static size_t jpeg_in(JDEC *jd, uint8_t *buf, size_t n)
{
    jpeg_io_t *io = jd->device;
    size_t left = io->len - io->at;
    if (n > left) n = left;
    if (buf) memcpy(buf, io->data + io->at, n);
    io->at += n;
    return n;
}

static int jpeg_out(JDEC *jd, void *bitmap, JRECT *r)
{
    jpeg_io_t *io = jd->device;
    const uint16_t *src = bitmap;
    int bw = r->right - r->left + 1;
    for (int y = r->top; y <= r->bottom; y++, src += bw) {
        if (y >= io->h) continue;
        int n = bw;
        if (r->left + n > io->w) n = io->w - r->left;
        if (n > 0) memcpy(io->px + (size_t)y * io->w + r->left, src, (size_t)n * 2);
    }
    return 1;
}

/* SOF0..SOF2 for the size: TJpgDec's own header parse needs its work area. */
static bool jpeg_size(const uint8_t *d, size_t len, int *w, int *h, bool *progressive)
{
    if (len < 4 || d[0] != 0xff || d[1] != 0xd8) return false;
    for (size_t i = 2; i + 9 < len;) {
        if (d[i] != 0xff) return false;
        uint8_t m = d[i + 1];
        if (m == 0xff) {
            i++;
            continue;
        }
        size_t seg = (size_t)d[i + 2] << 8 | d[i + 3];
        if (m >= 0xc0 && m <= 0xc2) {
            *h = d[i + 5] << 8 | d[i + 6];
            *w = d[i + 7] << 8 | d[i + 8];
            *progressive = m == 0xc2;
            return true;
        }
        if (m == 0xda || seg < 2) return false;
        i += 2 + seg;
    }
    return false;
}

/* Decode at 1 / (1 << scale) into px (w x h: the scaled size). */
static const char *jpeg_into(const uint8_t *data, size_t len, uint8_t scale, uint16_t *px, int w, int h)
{
    uint8_t work[TJPGD_WORKSPACE_SIZE] __attribute__((aligned(4)));
    jpeg_io_t io = {.data = data, .len = len, .px = px, .w = w, .h = h};
    JDEC jd;
    jd.swap = 0;                                   /* (Bodmer's flag: kept across jd_prepare) */
    if (jd_prepare(&jd, jpeg_in, work, sizeof work, &io) != JDR_OK) return "a JPEG the badge cannot read";
    JRESULT r = jd_decomp(&jd, jpeg_out, scale);
    if (r != JDR_OK && r != JDR_INP) return "a JPEG the badge cannot read";   /* (cut short: what came is shown) */
    return NULL;
}

static const char *jpeg_decode(const uint8_t *data, size_t len, media_mem_fn mem, void *u, media_image_t *out)
{
    int w, h;
    bool progressive;
    if (!jpeg_size(data, len, &w, &h, &progressive)) return "not a JPEG the badge reads";
    if (progressive) return "a progressive JPEG: the badge reads baseline ones (the app builder converts them)";
    uint8_t scale = 0;
    while (scale < 3 && !fits(w >> scale, h >> scale)) scale++;
    int ow = (w + (1 << scale) - 1) >> scale, oh = (h + (1 << scale) - 1) >> scale;
    if (!fits(ow, oh)) return "the picture is too large";
    uint16_t *px = mem(NULL, (size_t)ow * oh * 2, u);
    if (!px) return "no memory for the picture";
    memset(px, 0, (size_t)ow * oh * 2);
    const char *why = jpeg_into(data, len, scale, px, ow, oh);
    if (why) {
        mem(px, 0, u);
        return why;
    }
    out->w = ow, out->h = oh, out->px = px, out->alpha = NULL;
    return NULL;
}

const char *media_image_decode_into(const uint8_t *data, size_t len, uint16_t *px, int w, int h)
{
    int jw, jh;
    bool progressive;
    if (!jpeg_size(data, len, &jw, &jh, &progressive) || progressive) return "not a baseline JPEG";
    if (jw != w || jh != h) return "a JPEG of another size";
    return jpeg_into(data, len, 0, px, w, h);
}

/* ---------------------------------------------------------------- the sprite format */
bool media_image_size(const uint8_t *data, size_t len, int *w, int *h)
{
    bool progressive;
    if (len >= SPR_HEADER && !memcmp(data, "SPR1", 4)) {
        *w = (int)le16(data + 4), *h = (int)le16(data + 6);
        return true;
    }
    return jpeg_size(data, len, w, h, &progressive);
}

const char *media_image_decode(const uint8_t *data, size_t len, media_mem_fn mem, void *u, media_image_t *out)
{
    memset(out, 0, sizeof *out);
    if (len < SPR_HEADER || memcmp(data, "SPR1", 4)) return jpeg_decode(data, len, mem, u, out);
    int w = (int)le16(data + 4), h = (int)le16(data + 6);
    bool alpha = data[8] & 1;
    if (!fits(w, h)) return "the picture is too large";
    size_t n = (size_t)w * h;
    if (len != SPR_HEADER + n * 2 + (alpha ? n : 0)) return "a damaged sprite (its size does not match)";
    uint8_t *block = mem(NULL, n * 2 + (alpha ? n : 0), u);
    if (!block) return "no memory for the picture";
    uint16_t *px = (uint16_t *)(void *)block;
    const uint8_t *p = data + SPR_HEADER;
    for (size_t i = 0; i < n; i++, p += 2) px[i] = (uint16_t)le16(p);
    if (alpha) memcpy(block + n * 2, p, n);
    out->w = w, out->h = h, out->px = px, out->alpha = alpha ? block + n * 2 : NULL;
    return NULL;
}
