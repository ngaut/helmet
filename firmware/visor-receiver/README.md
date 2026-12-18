# Visor receiver (ESP32-C3): letting the left badge in

The visor receiver is what drives the visor today. It is replaced by the
helmet controller (`../helmet-controller`, a Seeed XIAO ESP32-C5), which speaks the same protocol
to the badge. Once that is fitted and has opened and closed the visor, the C3 comes out and this
folder is deleted. The web simulator already runs the controller.

The visor receiver is JonahXplorer/esp32c3supermini (`esp32c3/`, commit `28eb327`). It accepts
commands only from up to three controllers, by Wi-Fi STA MAC, fixed when it is built:
`SERVO_PEER_MAC` (Sugarat 1), `SERVO_ADDITIONAL_PEER_MAC` (Sugarat 2), `SERVO_AMOLED_PEER_MAC`
(AMOLED 1.75). This helmet's addresses are private and stay out of git: `local/hardware.json`
keeps the receiver's own MAC (`visor_receiver`, which `8-badge-flash` writes into the left badge's
image) and its controllers (`visor_slots`, `visor_controllers`).

Check the left badge with `7-badge-inspect`: it prints the MAC and whether it is in this list.
If it is, nothing needs to change here. If not:

    firmware/visor-receiver/build.sh <left badge MAC> [peer|additional|amoled]

replaces one slot (default `additional`) and builds the receiver with ESP-IDF 5.5.4
(`idf-5.5.patch`: one include renamed in 6.x; `slow-visor.patch`: the slowest servo speed goes
from 10 to 5 µs per 10 ms, so the badge can close the visor in 1.4 s instead of at most 1 s).

The badge works with a stock receiver too: it then closes the visor at the stock receiver's
slowest speed, 10 (1 s). To get the slower close, rebuild and flash the receiver with this script
even if the badge's MAC is already in its list. (A controller built from the original repository
shows the receiver's speed as invalid while it is below 10; the badges here run their own firmware.) Flash with `idf.py -p <port> app-flash`, which
keeps the receiver's saved angle and speed.
