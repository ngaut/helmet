/*
 * SHA-256 and HMAC-SHA256 for the Jarvis handshake (server/jarvis/auth.py), portable C so the
 * same code runs on the badge and in the PC tests. Small and slow is fine: two MACs a connection.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

void jv_sha256(const uint8_t *data, size_t len, uint8_t out[32]);

/* The same in pieces (a file as it arrives), and a hash as 64 lowercase hex characters. */
typedef struct {
    uint32_t h[8];
    uint8_t buf[64];
    size_t used;
    uint64_t total;
} jv_sha256_t;
void jv_sha256_init(jv_sha256_t *s);
void jv_sha256_update(jv_sha256_t *s, const void *data, size_t len);
void jv_sha256_final(jv_sha256_t *s, uint8_t out[32]);
void jv_sha256_hex(const uint8_t h[32], char out[65]);

/* HMAC-SHA256(key, msg) as 64 lowercase hex characters and a NUL. */
void jv_hmac_hex(const char *key, const char *msg, char out[65]);

/* Constant-time comparison of two strings of the same length. */
bool jv_equal(const char *a, const char *b);

/* n random bytes as 2n lowercase hex characters and a NUL. */
void jv_random_hex(char *out, size_t n);

#ifdef __cplusplus
}
#endif
