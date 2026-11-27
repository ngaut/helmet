# Visor receiver (ESP32-C3): letting the left badge in

The visor receiver is JonahXplorer/esp32c3supermini (`esp32c3/`, commit `28eb327`). It accepts
commands only from up to three controllers, by Wi-Fi STA MAC, fixed when it is built:
`SERVO_PEER_MAC` 00:00:00:00:00:00 (Sugarat 1), `SERVO_ADDITIONAL_PEER_MAC` 00:00:00:00:00:00
(Sugarat 2), `SERVO_AMOLED_PEER_MAC` 00:00:00:00:00:00 (AMOLED 1.75).

Check the left badge with `7-badge-inspect`: it prints the MAC and whether it is in this list.
If it is, nothing needs to change here. If not:

    firmware/visor-receiver/build.sh <left badge MAC> [peer|additional|amoled]

replaces one slot (default `additional`) and builds the receiver with ESP-IDF 5.5.4
(`idf-5.5.patch`: one include renamed in 6.x). Flash with `idf.py -p <port> app-flash`, which
keeps the receiver's saved angle and speed. Keep the reactor's MAC in the list if you use it.
