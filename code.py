# SPDX-License-Identifier: MIT
"""
LAN制御リレー 8ch HTTPサーバー
W5100S-EVB-Pico2（CircuitPython）+ リレーモジュール8ch用

制御方式：ビットマスク文字列（ch1〜ch8を8文字の0/1で一括指定）

API:
  GET /set?state=10110100   ← 8ch一括設定（左からch1〜ch8）
  GET /get                  ← 現在状態取得
  GET /toggle?ch=3          ← 指定chのみ反転

例：
  http://192.168.0.127:5000/set?state=11000000   → ch1,ch2をON、他OFF
  http://192.168.0.127:5000/get                  → {"state": "11000000"}

---
【複数台運用時の注意】
このコードは127番機用。台数を増やす場合は以下3点を必ず変更する。
  1. IP_ADDRESS の末尾
  2. GATEWAY_ADDRESS / DNS_SERVER の末尾（IP_ADDRESSと同じ値にする）
  3. MAC_ADDRESS の末尾1バイト（必ず重複しない値にする。文字列形式で指定すること）

MAC_ADDRESSを指定しない、または重複させると、同一ネットワーク上の
他のPico2と通信が交互に不安定になる現象が発生する（ARPテーブルの混乱）。
"""

import time
import board
import busio
import digitalio

from adafruit_wiznet5k.adafruit_wiznet5k import WIZNET5K
import adafruit_wiznet5k.adafruit_wiznet5k_socketpool as socketpool
from adafruit_httpserver import Server, Request, Response, GET

# ============================================
# 設定項目
# ============================================
NUM_CH = 8

# リレー駆動GPIO（W5100S用にGP16-21は内部で使用済みのため避ける）
# 実機配線：ピン間隔を確保するため間引いて配置
RELAY_PIN_NAMES = [
    board.GP0, board.GP2, board.GP5, board.GP7,
    board.GP10, board.GP13, board.GP22, board.GP27,
]

# リレーモジュールが「Lowで動作（アクティブLow）」の場合はTrueに変更
ACTIVE_LOW = False

# 固定IP設定（DHCPを使わない場合）
USE_DHCP = False
IP_ADDRESS = (192, 168, 0, 127)
SUBNET_MASK = (255, 255, 255, 0)
# ゲートウェイ・DNSは制御用LAN内にルーターが存在しないため、
# 自分自身のIPアドレスと同じ値にしておく（存在しないゲートウェイを
# 探しに行く動作を避けるため）
GATEWAY_ADDRESS = (192, 168, 0, 127)
DNS_SERVER = (192, 168, 0, 127)

# MACアドレス（必ず文字列形式・コロン区切りで指定する。タプル形式はエラーになる）
# 末尾7Fは127の16進数。台数を増やす際はIPアドレスの末尾と対応させると管理しやすい
MAC_ADDRESS = "02:00:00:00:00:7F"

# ============================================
# GPIO初期化
# ============================================
relays = []
for pin in RELAY_PIN_NAMES:
    r = digitalio.DigitalInOut(pin)
    r.direction = digitalio.Direction.OUTPUT
    relays.append(r)

state = ["0"] * NUM_CH


def apply_pin(ch_index, val):
    on = val == "1"
    if ACTIVE_LOW:
        relays[ch_index].value = not on
    else:
        relays[ch_index].value = on


def apply_state(new_state_str):
    global state
    for i in range(NUM_CH):
        apply_pin(i, new_state_str[i])
    state = list(new_state_str)


def init_all_off():
    apply_state("0" * NUM_CH)


# ============================================
# Ethernet初期化（W5100S-EVB-Pico2 SPI配線）
# ============================================
SPI0_SCK = board.GP18
SPI0_TX = board.GP19
SPI0_RX = board.GP16
SPI0_CSn = board.GP17
W5x00_RSTn = board.GP20

# リセット制御
ethernet_rst = digitalio.DigitalInOut(W5x00_RSTn)
ethernet_rst.direction = digitalio.Direction.OUTPUT
ethernet_rst.value = False
time.sleep(0.5)
ethernet_rst.value = True
time.sleep(0.5)

spi_bus = busio.SPI(SPI0_SCK, MOSI=SPI0_TX, MISO=SPI0_RX)
cs = digitalio.DigitalInOut(SPI0_CSn)

if USE_DHCP:
    eth = WIZNET5K(spi_bus, cs, mac=MAC_ADDRESS)
else:
    eth = WIZNET5K(spi_bus, cs, mac=MAC_ADDRESS, is_dhcp=False)
    eth.ifconfig = (IP_ADDRESS, SUBNET_MASK, GATEWAY_ADDRESS, DNS_SERVER)

print("Chip:", eth.chip)
print("IP address:", eth.pretty_ip(eth.ip_address))

pool = socketpool.SocketPool(eth)
server = Server(pool, "/static", debug=True)


# ============================================
# ルート定義
# ============================================
@server.route("/set", GET)
def set_state(request: Request):
    query = request.query_params
    new_state = query.get("state")
    if new_state and len(new_state) == NUM_CH and all(c in "01" for c in new_state):
        apply_state(new_state)
        return Response(request, '{"ok": true, "state": "%s"}' % "".join(state),
                         content_type="application/json")
    return Response(
        request,
        '{"ok": false, "error": "state must be %d chars of 0/1"}' % NUM_CH,
        content_type="application/json",
        status=(400, "Bad Request"),
    )


@server.route("/toggle", GET)
def toggle(request: Request):
    query = request.query_params
    ch = query.get("ch")
    if ch and ch.isdigit() and 1 <= int(ch) <= NUM_CH:
        idx = int(ch) - 1
        new_val = "0" if state[idx] == "1" else "1"
        apply_pin(idx, new_val)
        state[idx] = new_val
        return Response(request, '{"ok": true, "state": "%s"}' % "".join(state),
                         content_type="application/json")
    return Response(
        request,
        '{"ok": false, "error": "ch must be 1-%d"}' % NUM_CH,
        content_type="application/json",
        status=(400, "Bad Request"),
    )


@server.route("/get", GET)
def get_state(request: Request):
    return Response(request, '{"state": "%s"}' % "".join(state),
                     content_type="application/json")


@server.route("/", GET)
def base(request: Request):
    return Response(request, "Relay 8ch server. Use /set /get /toggle")


# ============================================
# メイン
# ============================================
init_all_off()

print("Starting server on", eth.pretty_ip(eth.ip_address))
server.serve_forever(str(eth.pretty_ip(eth.ip_address)))
