/*
 * Host test for helmet_light: the left badge leading, the right badge following and searching
 * channels, a reactor taking over and leaving again, and frames the reactor's own side display
 * code (lighting_receive) accepts.
 *   tests/run.sh
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <string.h>

#include "helmet_light.h"

static int failures, checks;

#define CHECK(cond, ...)                                     \
    do {                                                     \
        checks++;                                            \
        if (cond) {                                          \
            printf("  ok  ");                                \
        } else {                                             \
            printf("  FAIL ");                               \
            failures++;                                      \
        }                                                    \
        printf(__VA_ARGS__);                                 \
        printf("\n");                                        \
    } while (0)

static const uint8_t LEFT[6] = {0xEC, 0xDA, 0x3B, 0, 0, 1};
static const uint8_t RIGHT[6] = {0xEC, 0xDA, 0x3B, 0, 0, 2};
static const uint8_t REACTOR[6] = {0xEC, 0xDA, 0x3B, 0, 0, 3};

/* Run the left (leader) and right (follower) badges for `ms`, delivering every left frame to the
   right one and to an original side display (lighting_receive). Returns frames sent. */
static int run(helmet_light_t *l, helmet_light_t *r, lighting_link_t *side, uint32_t *now, uint32_t ms,
               const helmet_light_visor_t *v, int *side_accepted)
{
    int sent = 0;
    for (uint32_t end = *now + ms; *now < end; *now += 10) {
        uint8_t f[LIGHTING_PACKET_BYTES];
        if (helmet_light_tick(l, *now, v, f)) {
            sent++;
            helmet_light_frame(r, LEFT, f, sizeof f, *now);
            lighting_frame_t d;
            if (side && lighting_decode(&d, f, sizeof f, 1) && lighting_receive(side, LEFT, &d, *now) && side_accepted) {
                (*side_accepted)++;
            }
        }
        helmet_light_tick(r, *now, NULL, f);
    }
    return sent;
}

int main(void)
{
    helmet_light_t l, r;
    lighting_link_t side = {0};
    uint32_t now = 1000;
    int accepted = 0;
    helmet_light_init(&l, true, LEFT, 0x1234, now);
    helmet_light_init(&r, false, RIGHT, 0x5678, now);

    printf("no visor receiver: the left badge still sends a dark heartbeat, the ears stay dark (faces)\n");
    helmet_light_visor_t off = {0};
    int sent = run(&l, &r, &side, &now, 2000, &off, &accepted);
    CHECK(sent >= 3 && helmet_light_active(&r, now) && helmet_light_glow(&l, now) == 0 && helmet_light_glow(&r, now) == 0,
          "sent %d, right follows %d, glow %u/%u", sent, helmet_light_active(&r, now), helmet_light_glow(&l, now),
          helmet_light_glow(&r, now));

    printf("visor closed: the left badge leads, both ears glow fully\n");
    helmet_light_visor_t closed = {.online = true, .open = false};
    run(&l, &r, &side, &now, 1000, &closed, &accepted);      /* the glow rises */
    sent = run(&l, &r, &side, &now, 3000, &closed, &accepted);
    CHECK(helmet_light_active(&l, now) && helmet_light_glow(&l, now) == 255, "left glow %u", helmet_light_glow(&l, now));
    CHECK(helmet_light_active(&r, now) && helmet_light_glow(&r, now) == 255, "right glow %u", helmet_light_glow(&r, now));
    CHECK(sent >= 5 && sent <= 8, "heartbeat about every 500 ms while still: %d frames in 3 s", sent);
    CHECK(accepted >= 4, "the reactor's own side display code accepts the frames (%d)", accepted);
    CHECK(helmet_light_style(&r) == LIGHTING_RING, "default style: segmented ring");

    printf("visor opening: frames every 50 ms, the glow fades out\n");
    helmet_light_visor_t opening = {.online = true, .open = true, .moving = true};
    sent = run(&l, &r, &side, &now, 400, &opening, NULL);
    uint8_t mid = helmet_light_glow(&r, now);
    CHECK(sent >= 7, "%d frames in 0.4 s of movement", sent);
    CHECK(mid <= 60, "nearly dark while opening (the reactor's 210 while moving): glow %u", mid);
    helmet_light_visor_t open = {.online = true, .open = true};
    run(&l, &r, &side, &now, 600, &open, NULL);
    CHECK(helmet_light_glow(&r, now) == 0 && helmet_light_glow(&l, now) == 0, "open: both dark (faces show)");

    printf("closing again: the glow rises within about 0.4 s\n");
    helmet_light_visor_t closing = {.online = true, .open = false, .moving = true};
    run(&l, &r, &side, &now, 400, &closing, NULL);
    run(&l, &r, &side, &now, 300, &closed, NULL);
    CHECK(helmet_light_glow(&r, now) == 255, "glow %u", helmet_light_glow(&r, now));

    printf("a reactor appears: the left badge stops leading and follows it\n");
    lighting_frame_t rf = {.boot = 0xabc, .style = LIGHTING_ARCS, .level = 255};
    int left_sent = 0;
    for (int i = 0; i < 40; i++, now += 50) {            /* 2 s of reactor frames, visor open per the reactor */
        uint8_t f[LIGHTING_PACKET_BYTES];
        rf.sequence++;
        lighting_encode(f, &rf, 1);
        helmet_light_frame(&l, REACTOR, f, sizeof f, now);
        helmet_light_frame(&r, REACTOR, f, sizeof f, now);
        for (int k = 0; k < 5; k++) {
            uint8_t g[LIGHTING_PACKET_BYTES];
            if (helmet_light_tick(&l, now + k * 10, &closed, g)) {
                left_sent++;
                helmet_light_frame(&r, LEFT, g, sizeof g, now + k * 10);
            }
            helmet_light_tick(&r, now + k * 10, NULL, g);
        }
    }
    CHECK(left_sent == 0, "left sent %d frames while the reactor leads", left_sent);
    CHECK(helmet_light_style(&l) == LIGHTING_ARCS && helmet_light_glow(&l, now) == 0, "left follows the reactor's style and level");
    CHECK(helmet_light_style(&r) == LIGHTING_ARCS && helmet_light_glow(&r, now) == 0, "right follows the reactor");

    printf("the reactor goes away: after 1.5 s the left badge leads again\n");
    sent = run(&l, &r, &side, &now, 4000, &closed, NULL);
    CHECK(sent > 0 && helmet_light_glow(&l, now) == 255, "left leads again (%d frames)", sent);
    CHECK(helmet_light_glow(&r, now) == 255 && helmet_light_style(&r) == LIGHTING_RING, "right follows the left again");

    printf("a script holds the lighting: both ears show its style and glow, then the visor's again\n");
    helmet_light_visor_t opened = {.online = true, .open = true};
    helmet_light_hold(&l, LIGHTING_ARCS, 128);
    sent = run(&l, &r, &side, &now, 600, &opened, NULL);
    CHECK(helmet_light_style(&l) == LIGHTING_ARCS && helmet_light_style(&r) == LIGHTING_ARCS
          && helmet_light_glow(&l, now) == 128 && helmet_light_glow(&r, now) == 128,
          "held arcs at 128 with the visor open: left %d/%u, right %d/%u (%d frames)", helmet_light_style(&l),
          helmet_light_glow(&l, now), helmet_light_style(&r), helmet_light_glow(&r, now), sent);
    helmet_light_hold(&l, LIGHTING_ARCS, 0);
    run(&l, &r, &side, &now, 120, &opened, NULL);
    uint8_t mid_hold = helmet_light_glow(&r, now);
    run(&l, &r, &side, &now, 500, &opened, NULL);
    CHECK(mid_hold > 0 && mid_hold < 128 && helmet_light_glow(&r, now) == 0,
          "a held change fades with the reactor's steps (%u after 120 ms), not a jump", mid_hold);
    helmet_light_hold(&l, -1, -1);
    run(&l, &r, &side, &now, 1000, &closed, NULL);
    CHECK(helmet_light_style(&r) == LIGHTING_RING && helmet_light_glow(&r, now) == 255, "released: the visor's lighting again");

    printf("the right badge searches channels until it hears a sender\n");
    helmet_light_t s;
    helmet_light_init(&s, false, RIGHT, 1, now);
    helmet_light_search(&s, 1, 13, 1);
    uint8_t seen[14] = {0};
    uint32_t t = now;
    for (; t < now + 13 * HELMET_LIGHT_DWELL_MS; t += 10) seen[helmet_light_channel(&s, t)] = 1;
    int hops = 0;
    for (int c = 1; c <= 13; c++) hops += seen[c];
    CHECK(hops == 13, "visits all 13 channels in one sweep (%d)", hops);
    /* the sender is on channel 9: frames arrive only while listening there */
    uint32_t found_at = 0;
    lighting_frame_t lf = {.boot = 7, .style = LIGHTING_CORE, .level = 0};
    for (uint32_t u = t; u < t + 20000 && !found_at; u += 10) {
        uint8_t ch = helmet_light_channel(&s, u);
        if ((u - t) % 500 == 0 && ch == 9) {
            uint8_t f[LIGHTING_PACKET_BYTES];
            lf.sequence++;
            lighting_encode(f, &lf, 1);
            helmet_light_frame(&s, LEFT, f, sizeof f, u);
        }
        uint8_t g[LIGHTING_PACKET_BYTES];
        helmet_light_tick(&s, u, NULL, g);
        if (helmet_light_active(&s, u)) found_at = u - t;
    }
    CHECK(found_at && helmet_light_channel(&s, t + found_at + 5000) == 9,
          "binds on channel 9 after %u ms (a heartbeat-only sender) and stays there", (unsigned)found_at);
    CHECK(found_at < 13 * HELMET_LIGHT_DWELL_MS + 1500, "found within one sweep plus a hold");
    /* the sender stops: the badge goes dark, waits on channel 9 a little longer, then searches */
    uint32_t stop = t + found_at, left_at = 0;           /* its last frame */
    for (uint32_t u = stop; u < stop + 6000 && !left_at; u += 10) {
        uint8_t g[LIGHTING_PACKET_BYTES];
        helmet_light_tick(&s, u, NULL, g);
        if (helmet_light_channel(&s, u) != 9) left_at = u - stop;
    }
    CHECK(left_at >= 2900 && left_at <= 3200 && !helmet_light_active(&s, stop + left_at),
          "after the sender stops it stays on its channel about 3 s before searching (%u ms)", (unsigned)left_at);

    printf("its own frames and other groups are ignored\n");
    helmet_light_t q;
    helmet_light_init(&q, true, LEFT, 2, now);
    uint8_t f[LIGHTING_PACKET_BYTES];
    lighting_frame_t own = {.boot = 2, .sequence = 1};
    lighting_encode(f, &own, 1);
    helmet_light_frame(&q, LEFT, f, sizeof f, now);
    lighting_encode(f, &own, 2);
    helmet_light_frame(&q, REACTOR, f, sizeof f, now);
    CHECK(!q.heard_other, "no other sender recorded");

    printf("%d/%d checks passed\n", checks - failures, checks);
    return failures ? 1 : 0;
}
