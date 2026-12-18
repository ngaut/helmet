/* See motion_ble.h. SPDX-License-Identifier: Apache-2.0 */
#include "motion_ble.h"

#include <string.h>

#include "esp_log.h"
#include "host/ble_hs.h"
#include "host/util/util.h"
#include "nimble/nimble_port.h"
#include "nimble/nimble_port_freertos.h"
#include "services/gap/ble_svc_gap.h"
#include "services/gatt/ble_svc_gatt.h"

#include "motion_packet.h"

static const char *TAG = "motion_ble";

/* 6a4e3e10-6b3a-4c1e-9a7e-0d1e5b7a4aXX, little-endian byte order as NimBLE expects. */
#define MOTION_UUID(last) BLE_UUID128_INIT(last, 0x4a, 0x7a, 0x5b, 0x1e, 0x0d, 0x7e, 0x9a, \
                                           0x1e, 0x4c, 0x3a, 0x6b, 0x10, 0x3e, 0x4e, 0x6a)
static const ble_uuid128_t SVC_UUID = MOTION_UUID(0x01);
static const ble_uuid128_t POSE_UUID = MOTION_UUID(0x02);
static const ble_uuid128_t GESTURE_UUID = MOTION_UUID(0x03);

static uint16_t s_pose_handle, s_gesture_handle;
static volatile uint16_t s_conn = BLE_HS_CONN_HANDLE_NONE;
static volatile bool s_pose_sub, s_gesture_sub, s_advertising;
static volatile uint16_t s_itvl;                     /* units of 1.25 ms */
static uint8_t s_own_addr_type;
static char s_name[21];
static uint8_t s_last_pose[MOTION_POSE_PACKET_LEN];
static uint8_t s_last_gesture;

static int gap_event(struct ble_gap_event *event, void *arg);

static int chr_access(uint16_t conn, uint16_t attr, struct ble_gatt_access_ctxt *ctxt, void *arg)
{
    if (ctxt->op != BLE_GATT_ACCESS_OP_READ_CHR) {
        return BLE_ATT_ERR_UNLIKELY;
    }
    if (attr == s_pose_handle) {
        return os_mbuf_append(ctxt->om, s_last_pose, sizeof s_last_pose) ? BLE_ATT_ERR_INSUFFICIENT_RES : 0;
    }
    return os_mbuf_append(ctxt->om, &s_last_gesture, 1) ? BLE_ATT_ERR_INSUFFICIENT_RES : 0;
}

static const struct ble_gatt_svc_def SERVICES[] = {
    {
        .type = BLE_GATT_SVC_TYPE_PRIMARY,
        .uuid = &SVC_UUID.u,
        .characteristics = (struct ble_gatt_chr_def[]){
            {
                .uuid = &POSE_UUID.u,
                .access_cb = chr_access,
                .flags = BLE_GATT_CHR_F_READ | BLE_GATT_CHR_F_NOTIFY,
                .val_handle = &s_pose_handle,
            },
            {
                .uuid = &GESTURE_UUID.u,
                .access_cb = chr_access,
                .flags = BLE_GATT_CHR_F_READ | BLE_GATT_CHR_F_NOTIFY,
                .val_handle = &s_gesture_handle,
            },
            {0},
        },
    },
    {0},
};

static void advertise(void)
{
    /* Advertising data: flags + the 128-bit service UUID (so Web Bluetooth can filter on it).
       Scan response: the name. 3 + 18 bytes fit the 31-byte legacy limit. */
    struct ble_hs_adv_fields adv = {0};
    adv.flags = BLE_HS_ADV_F_DISC_GEN | BLE_HS_ADV_F_BREDR_UNSUP;
    adv.uuids128 = &SVC_UUID;
    adv.num_uuids128 = 1;
    adv.uuids128_is_complete = 1;
    int rc = ble_gap_adv_set_fields(&adv);
    if (rc) {
        ESP_LOGE(TAG, "adv fields: %d", rc);
        return;
    }
    struct ble_hs_adv_fields rsp = {0};
    rsp.name = (const uint8_t *)s_name;
    rsp.name_len = strlen(s_name);
    rsp.name_is_complete = 1;
    rc = ble_gap_adv_rsp_set_fields(&rsp);
    if (rc) {
        ESP_LOGE(TAG, "scan response: %d", rc);
        return;
    }
    struct ble_gap_adv_params params = {0};
    params.conn_mode = BLE_GAP_CONN_MODE_UND;
    params.disc_mode = BLE_GAP_DISC_MODE_GEN;
    params.itvl_min = BLE_GAP_ADV_ITVL_MS(100);
    params.itvl_max = BLE_GAP_ADV_ITVL_MS(150);
    rc = ble_gap_adv_start(s_own_addr_type, NULL, BLE_HS_FOREVER, &params, gap_event, NULL);
    if (rc && rc != BLE_HS_EALREADY) {
        ESP_LOGE(TAG, "adv start: %d", rc);
        return;
    }
    s_advertising = true;
    ESP_LOGI(TAG, "advertising as \"%s\"", s_name);
}

static int gap_event(struct ble_gap_event *event, void *arg)
{
    switch (event->type) {
    case BLE_GAP_EVENT_CONNECT:
        s_advertising = false;
        if (event->connect.status == 0) {
            s_conn = event->connect.conn_handle;
            struct ble_gap_conn_desc desc;
            if (ble_gap_conn_find(s_conn, &desc) == 0) {
                s_itvl = desc.conn_itvl;
            }
            ESP_LOGI(TAG, "connected, interval %.2f ms", s_itvl * 1.25f);
            /* Ask for 15-30 ms so 50 Hz notifications flow smoothly; the central decides. */
            struct ble_gap_upd_params p = {
                .itvl_min = 12, .itvl_max = 24, .latency = 0, .supervision_timeout = 400,
                .min_ce_len = 0, .max_ce_len = 0,
            };
            ble_gap_update_params(s_conn, &p);
        } else {
            advertise();
        }
        return 0;
    case BLE_GAP_EVENT_DISCONNECT:
        ESP_LOGI(TAG, "disconnected (reason 0x%x)", event->disconnect.reason);
        s_conn = BLE_HS_CONN_HANDLE_NONE;
        s_pose_sub = s_gesture_sub = false;
        s_itvl = 0;
        advertise();
        return 0;
    case BLE_GAP_EVENT_CONN_UPDATE: {
        struct ble_gap_conn_desc desc;
        if (ble_gap_conn_find(event->conn_update.conn_handle, &desc) == 0) {
            s_itvl = desc.conn_itvl;
            ESP_LOGI(TAG, "interval now %.2f ms", s_itvl * 1.25f);
        }
        return 0;
    }
    case BLE_GAP_EVENT_ADV_COMPLETE:
        if (s_conn == BLE_HS_CONN_HANDLE_NONE) {
            advertise();
        }
        return 0;
    case BLE_GAP_EVENT_SUBSCRIBE:
        if (event->subscribe.attr_handle == s_pose_handle) {
            s_pose_sub = event->subscribe.cur_notify;
            ESP_LOGI(TAG, "pose notifications %s", s_pose_sub ? "on" : "off");
        } else if (event->subscribe.attr_handle == s_gesture_handle) {
            s_gesture_sub = event->subscribe.cur_notify;
        }
        return 0;
    case BLE_GAP_EVENT_MTU:
        ESP_LOGI(TAG, "mtu %d", event->mtu.value);
        return 0;
    default:
        return 0;
    }
}

static void on_sync(void)
{
    int rc = ble_hs_util_ensure_addr(0);
    if (rc == 0) {
        rc = ble_hs_id_infer_auto(0, &s_own_addr_type);
    }
    if (rc) {
        ESP_LOGE(TAG, "no usable address: %d", rc);
        return;
    }
    advertise();
}

static void on_reset(int reason)
{
    ESP_LOGW(TAG, "host reset, reason %d", reason);
    s_conn = BLE_HS_CONN_HANDLE_NONE;
    s_pose_sub = s_gesture_sub = s_advertising = false;
}

static void host_task(void *param)
{
    nimble_port_run();               /* returns only after nimble_port_stop() */
    nimble_port_freertos_deinit();
}

esp_err_t motion_ble_start(const char *name)
{
    strlcpy(s_name, name, sizeof s_name);
    esp_err_t err = nimble_port_init();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "nimble_port_init: %s", esp_err_to_name(err));
        return err;
    }
    ble_hs_cfg.sync_cb = on_sync;
    ble_hs_cfg.reset_cb = on_reset;
    ble_hs_cfg.store_status_cb = ble_store_util_status_rr;

    ble_svc_gap_init();
    ble_svc_gatt_init();
    int rc = ble_gatts_count_cfg(SERVICES);
    if (rc == 0) {
        rc = ble_gatts_add_svcs(SERVICES);
    }
    if (rc == 0) {
        rc = ble_svc_gap_device_name_set(s_name);
    }
    if (rc) {
        ESP_LOGE(TAG, "GATT setup: %d", rc);
        return ESP_FAIL;
    }
    nimble_port_freertos_init(host_task);
    return ESP_OK;
}

static bool notify(uint16_t handle, const void *data, uint16_t len)
{
    uint16_t conn = s_conn;
    if (conn == BLE_HS_CONN_HANDLE_NONE) {
        return false;
    }
    struct os_mbuf *om = ble_hs_mbuf_from_flat(data, len);
    if (!om) {
        return false;                /* out of buffers: drop this sample, the next one follows */
    }
    return ble_gatts_notify_custom(conn, handle, om) == 0;   /* consumes om either way */
}

bool motion_ble_send_pose(const uint8_t *pkt, uint16_t len)
{
    if (len > sizeof s_last_pose) {
        len = sizeof s_last_pose;
    }
    memcpy(s_last_pose, pkt, len);
    return s_pose_sub && notify(s_pose_handle, pkt, len);
}

bool motion_ble_send_gesture(uint8_t gesture)
{
    s_last_gesture = gesture;
    return s_gesture_sub && notify(s_gesture_handle, &gesture, 1);
}

motion_ble_state_t motion_ble_state(void)
{
    if (s_conn != BLE_HS_CONN_HANDLE_NONE) {
        return s_pose_sub ? MOTION_BLE_STREAMING : MOTION_BLE_CONNECTED;
    }
    return s_advertising ? MOTION_BLE_ADVERTISING : MOTION_BLE_OFF;
}

float motion_ble_interval_ms(void)
{
    return s_itvl * 1.25f;
}
