/*
 * The helmet controller (ESP32-C5 in the electronics pod). It answers the left badge's visor packets
 * on ESP-NOW (`jv_visor.h`) and drives the two STS3032 visor servos on one Feetech bus; it measures
 * the battery and does not start a move on a weak cell; it switches the crown turret's 5 V. The
 * logic is in core/visor_ctl.c and core/turret_pwr.c (host tests: tests/run.sh); this file is the
 * radio, the bus, the pins, the ADC and NVS.
 *
 * Pins and servo positions: menuconfig, "Helmet controller" (defaults: the XIAO ESP32-C5). The
 * badge's MAC is private: build.sh <MAC> writes it into this build's sdkconfig (not in git).
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/uart.h"
#include "esp_adc/adc_cali.h"
#include "esp_adc/adc_cali_scheme.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_now.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "sdkconfig.h"

#include "sts_bus.h"
#include "turret_pwr.h"
#include "visor_ctl.h"

static const char *TAG = "helmet";

#define BUS UART_NUM_1
#define BUS_BAUD 1000000

typedef struct {
    uint8_t data[JV_SERVO_BYTES];
    uint8_t src[ESP_NOW_ETH_ALEN];
    uint8_t len;
} packet_t;

static uint8_t s_badge[ESP_NOW_ETH_ALEN];
static QueueHandle_t s_inbox;
static visor_ctl_t s_ctl;
static turret_pwr_t s_turret;
static const uint8_t ID[2] = {CONFIG_HC_SERVO_ID_LEFT, CONFIG_HC_SERVO_ID_RIGHT};

static uint32_t now_ms(void) { return (uint32_t)(esp_timer_get_time() / 1000); }

/* Wi-Fi task: packets from the badge only. */
static void on_receive(const esp_now_recv_info_t *info, const uint8_t *data, int len)
{
    if (len != JV_SERVO_BYTES || memcmp(info->src_addr, s_badge, sizeof s_badge) != 0) return;
    packet_t p = {.len = (uint8_t)len};
    memcpy(p.data, data, (size_t)len);
    memcpy(p.src, info->src_addr, sizeof p.src);
    (void)xQueueSend(s_inbox, &p, 0);
}

/* ---- the servo bus ---- */

static void bus_send(const uint8_t *p, size_t n)
{
    uart_flush_input(BUS);
    uart_write_bytes(BUS, p, n);
    uart_wait_tx_done(BUS, pdMS_TO_TICKS(5));
}

static void servo_goal(int side, uint16_t pos, uint16_t steps_s, void *user)
{
    (void)user;
    uint8_t p[STS_PACKET_MAX];
    bus_send(p, sts_write_goal(p, ID[side], pos, steps_s));
    vTaskDelay(pdMS_TO_TICKS(1));                   /* its status reply; not needed */
}

static visor_servo_reading_t servo_read(int side)
{
    uint8_t p[STS_PACKET_MAX], in[64], got[STS_PRESENT_LEN];
    size_t n = sts_read_present(p, ID[side]);
    bus_send(p, n);
    int k = uart_read_bytes(BUS, in, n + 6 + STS_PRESENT_LEN, pdMS_TO_TICKS(4));   /* our echo, then the reply */
    if (k > 0 && sts_parse_status(in, (size_t)k, ID[side], got, sizeof got)) return sts_reading(got);
    return (visor_servo_reading_t){.ok = false};
}

/* ---- the battery ---- */

static adc_oneshot_unit_handle_t s_adc;
static adc_cali_handle_t s_cali;
static adc_channel_t s_adc_ch;

static void battery_init(void)
{
#if CONFIG_HC_BATTERY_GPIO >= 0
    adc_unit_t unit;
    if (adc_oneshot_io_to_channel(CONFIG_HC_BATTERY_GPIO, &unit, &s_adc_ch) != ESP_OK) {
        ESP_LOGE(TAG, "GPIO %d has no ADC", CONFIG_HC_BATTERY_GPIO);
        return;
    }
    adc_oneshot_unit_init_cfg_t u = {.unit_id = unit};
    if (adc_oneshot_new_unit(&u, &s_adc) != ESP_OK) return;
    adc_oneshot_chan_cfg_t c = {.atten = ADC_ATTEN_DB_12, .bitwidth = ADC_BITWIDTH_DEFAULT};
    adc_oneshot_config_channel(s_adc, s_adc_ch, &c);
#if ADC_CALI_SCHEME_CURVE_FITTING_SUPPORTED
    adc_cali_curve_fitting_config_t cc = {.unit_id = unit, .chan = s_adc_ch, .atten = ADC_ATTEN_DB_12,
                                          .bitwidth = ADC_BITWIDTH_DEFAULT};
    adc_cali_create_scheme_curve_fitting(&cc, &s_cali);
#endif
#endif
}

static uint16_t battery_mv(void)
{
    int raw, mv;
    if (!s_adc || adc_oneshot_read(s_adc, s_adc_ch, &raw) != ESP_OK) return 0;
    if (!s_cali || adc_cali_raw_to_voltage(s_cali, raw, &mv) != ESP_OK) return 0;
    return (uint16_t)(mv * CONFIG_HC_BATTERY_DIVIDER_X100 / 100);
}

/* ---- the turret's power (README, "The turret's power") ---- */

#define TURRET_PORT (CONFIG_HC_TURRET_EN_GPIO >= 0)

static void turret_pins_init(void)
{
#if TURRET_PORT
    gpio_config_t en = {.pin_bit_mask = 1ULL << CONFIG_HC_TURRET_EN_GPIO, .mode = GPIO_MODE_OUTPUT};
    gpio_config(&en);
    gpio_set_level(CONFIG_HC_TURRET_EN_GPIO, 0);
    gpio_config_t in = {.pin_bit_mask = (1ULL << CONFIG_HC_TURRET_FAULT_GPIO) | (1ULL << CONFIG_HC_TURRET_SENSE_GPIO),
                        .mode = GPIO_MODE_INPUT};           /* external pull-ups (10 k on FAULT, 100 k on the pin) */
    gpio_config(&in);
#endif
}

/* One tick: read the pin and FAULT, decide, set the switch and the pin. */
static void turret_tick(uint32_t now, uint16_t mv)
{
#if TURRET_PORT
    bool low = gpio_get_level(CONFIG_HC_TURRET_SENSE_GPIO) == 0;
    bool fault = gpio_get_level(CONFIG_HC_TURRET_FAULT_GPIO) == 0;
    turret_pwr_state_t was = s_turret.state;
    turret_pwr_tick(&s_turret, now, low, fault, mv, false);     /* no laser yet: nothing asks for it */
    gpio_set_level(CONFIG_HC_TURRET_EN_GPIO, turret_pwr_switch_on(&s_turret));
    if (turret_pwr_drive_high(&s_turret)) {
        gpio_set_level(CONFIG_HC_TURRET_SENSE_GPIO, 1);
        gpio_set_direction(CONFIG_HC_TURRET_SENSE_GPIO, GPIO_MODE_OUTPUT);
    } else {
        gpio_set_direction(CONFIG_HC_TURRET_SENSE_GPIO, GPIO_MODE_INPUT);
    }
    if (s_turret.state != was) ESP_LOGI(TAG, "turret %s", turret_pwr_state_name(s_turret.state));
#else
    (void)now; (void)mv;
#endif
}

/* ---- the speed, kept like the receiver kept it ---- */

static uint8_t speed_load(void)
{
    nvs_handle_t h;
    uint8_t v = 0;
    if (nvs_open("visor", NVS_READONLY, &h) == ESP_OK) {
        nvs_get_u8(h, "speed", &v);
        nvs_close(h);
    }
    return v;
}

static void speed_save(uint8_t v)
{
    nvs_handle_t h;
    if (nvs_open("visor", NVS_READWRITE, &h) != ESP_OK) return;
    nvs_set_u8(h, "speed", v);
    nvs_commit(h);
    nvs_close(h);
}

static void control_task(void *arg)
{
    (void)arg;
    uint8_t channel = 0;
    uint16_t mv = battery_mv();
    uint32_t next_battery = now_ms() + 500, next_log = 0;
    for (;;) {
        uint32_t now = now_ms();
        uint8_t ch = visor_ctl_channel(&s_ctl, now);
        if (ch != channel && esp_wifi_set_channel(ch, WIFI_SECOND_CHAN_NONE) == ESP_OK) channel = ch;
        packet_t p;
        while (xQueueReceive(s_inbox, &p, 0) == pdTRUE) {
            uint8_t reply[JV_SERVO_BYTES];
            if (visor_ctl_packet(&s_ctl, p.data, p.len, channel, now, reply)) {
                (void)esp_now_send(p.src, reply, sizeof reply);
            }
        }
        visor_servo_reading_t r[2] = {servo_read(0), servo_read(1)};
        if ((int32_t)(now - next_battery) >= 0) {
            mv = battery_mv();
            next_battery = now + 500;
        }
        visor_ctl_tick(&s_ctl, now, r[0].ok || r[1].ok ? r : NULL, mv);
        if (visor_ctl_speed_dirty(&s_ctl, now)) speed_save(s_ctl.speed);
        turret_tick(now, mv);
        if ((int32_t)(now - next_log) >= 0) {
            next_log = now + 10000;
            ESP_LOGI(TAG, "ch %u, visor %s %.0f%%, servos %s/%s, battery %u mV, %u moves, %u blocked, turret %s (%u trips)",
                     channel, s_ctl.target ? "open" : "closed", visor_ctl_travel(&s_ctl) * 100.0, r[0].ok ? "ok" : "silent",
                     r[1].ok ? "ok" : "silent", mv, s_ctl.executed, s_ctl.blocked,
                     turret_pwr_state_name(s_turret.state), s_turret.trips);
        }
        vTaskDelay(pdMS_TO_TICKS(10));
    }
}

void app_main(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);
    if (sscanf(CONFIG_HC_BADGE_MAC, "%2hhx:%2hhx:%2hhx:%2hhx:%2hhx:%2hhx", &s_badge[0], &s_badge[1], &s_badge[2],
               &s_badge[3], &s_badge[4], &s_badge[5]) != 6) {
        ESP_LOGE(TAG, "bad badge MAC \"%s\"", CONFIG_HC_BADGE_MAC);
    }
    static const uint8_t none[ESP_NOW_ETH_ALEN] = {0};
    if (memcmp(s_badge, none, sizeof none) == 0) ESP_LOGW(TAG, "no badge MAC in this image: the visor obeys no one");

    uart_config_t uc = {.baud_rate = BUS_BAUD, .data_bits = UART_DATA_8_BITS, .parity = UART_PARITY_DISABLE,
                        .stop_bits = UART_STOP_BITS_1, .flow_ctrl = UART_HW_FLOWCTRL_DISABLE, .source_clk = UART_SCLK_DEFAULT};
    ESP_ERROR_CHECK(uart_driver_install(BUS, 256, 0, 0, NULL, 0));
    ESP_ERROR_CHECK(uart_param_config(BUS, &uc));
    ESP_ERROR_CHECK(uart_set_pin(BUS, CONFIG_HC_UART_TX, CONFIG_HC_UART_RX, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE));
    battery_init();
    turret_pins_init();
    turret_pwr_init(&s_turret, now_ms());

    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    wifi_init_config_t wc = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&wc));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
#if CONFIG_SOC_WIFI_SUPPORT_5G
    esp_wifi_set_band_mode(WIFI_BAND_MODE_2G_ONLY);          /* the badges are 2.4 GHz */
#endif
    ESP_ERROR_CHECK(esp_wifi_start());
    esp_wifi_set_ps(WIFI_PS_NONE);
    uint8_t own[6];
    esp_wifi_get_mac(WIFI_IF_STA, own);
    ESP_LOGI(TAG, "helmet controller, STA MAC " MACSTR ", obeys " MACSTR, MAC2STR(own), MAC2STR(s_badge));

    s_inbox = xQueueCreate(8, sizeof(packet_t));
    ESP_ERROR_CHECK(esp_now_init());
    esp_now_peer_info_t peer = {.channel = 0, .ifidx = WIFI_IF_STA, .encrypt = false};
    memcpy(peer.peer_addr, s_badge, sizeof s_badge);
    ESP_ERROR_CHECK(esp_now_add_peer(&peer));
    ESP_ERROR_CHECK(esp_now_register_recv_cb(on_receive));

    visor_ctl_config_t cfg = {
        .closed = {CONFIG_HC_LEFT_CLOSED, CONFIG_HC_RIGHT_CLOSED},
        .open = {CONFIG_HC_LEFT_OPEN, CONFIG_HC_RIGHT_OPEN},
        .speed = speed_load(),
        .servo_goal = servo_goal,
    };
    visor_ctl_init(&s_ctl, &cfg, now_ms());                   /* the first read-back says where the visor is */
    xTaskCreate(control_task, "visor", 4096, NULL, 5, NULL);
}
