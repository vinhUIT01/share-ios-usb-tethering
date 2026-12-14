#!/bin/bash
# ============================================================================
# share-iphone.sh — Share internet tu IdeaPad -> iPhone 7 Plus qua USB
#                   (USB Reverse Tethering, CDC-NCM Mode 3, lam TAY tung lan)
#
# Cach dung (tren IdeaPad, 1 terminal duy nhat):
#   chmod +x share-iphone.sh
#   sudo bash share-iphone.sh
#   -> Script bao cam cap thi cam iPhone (dang MO KHOA, da tat Wi-Fi + 4G)
#   -> Thay "THANH CONG: iPhone nhan IP ..." la vao mang duoc
#   -> Dung share: Ctrl+C (script tu don dep, tra usbmuxd he thong ve nhu cu)
#
# Tong hop tu phien thanh cong 03/12/2026 tren chinh may nay:
#  - usbmuxd tu build /usr/local/sbin, USBMUXD_DEFAULT_DEVICE_MODE=3
#  - Card that = cdc_ncm cong USB :5.2, card phu Aux = :5.4 (bo qua)
#  - KHONG dung dnsmasq cua NetworkManager (chieu 03/12 no start nhung
#    khong tra loi DHCP) -> chay dnsmasq thu cong trong chinh script nay
#  - DHCPACK chi di duoc sau khi interface co lai 10.42.0.1 -> script tu
#    kiem tra va cap lai IP trong vong cho ACK (xu ly loi "has no address"
#    va "Error sending DHCP packet: No such device")
#  - Loi "failed to create listening socket for 10.42.0.1: Address already
#    in use" = dnsmasq cu con giu cong -> script don sach truoc khi chay
#  - Tailscale dang dung exit node <exit-node> -> phai co
#    --exit-node-allow-lan-access=true + NAT/MSS qua tailscale0
# ============================================================================
set -u

IFACE=""                 # card that :5.2, tu tim
AUX=""                   # card phu :5.4
GW_IP="10.42.0.1"
SUBNET="10.42.0.0/24"
UP_WIFI="wlp0s20f3"      # wifi cua IdeaPad (tu detect lai ben duoi neu sai)
USBMUXD_BIN="/usr/local/sbin/usbmuxd"
[ -x "$USBMUXD_BIN" ] || USBMUXD_BIN="$(command -v usbmuxd || echo /usr/sbin/usbmuxd)"
USBMUXD_PID=""
DNSM_PID=""
DNSM_LOG="/tmp/iphone-dnsmasq.log"
USBM_LOG="/tmp/iphone-usbmuxd.log"

cleanup() {
  echo ""
  echo "=== Dung share, don dep... ==="
  [ -n "$DNSM_PID" ] && kill "$DNSM_PID" 2>/dev/null
  if [ -n "$IFACE" ]; then
    iptables -D INPUT -i "$IFACE" -j ACCEPT 2>/dev/null
    iptables -D FORWARD -i "$IFACE" -j ACCEPT 2>/dev/null
    iptables -D FORWARD -o "$IFACE" -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null
    iptables -t nat -D POSTROUTING -s "$SUBNET" -o "$UP_WIFI" -j MASQUERADE 2>/dev/null
    iptables -t nat -D POSTROUTING -s "$SUBNET" -o tailscale0 -j MASQUERADE 2>/dev/null
    iptables -t mangle -D FORWARD -o tailscale0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu 2>/dev/null
    ip link set "$IFACE" down 2>/dev/null
    ip addr flush dev "$IFACE" 2>/dev/null
    nmcli device set "$IFACE" managed yes 2>/dev/null
  fi
  [ -n "$AUX" ] && nmcli device set "$AUX" managed yes 2>/dev/null
  [ -n "$USBMUXD_PID" ] && kill "$USBMUXD_PID" 2>/dev/null
  systemctl start usbmuxd 2>/dev/null
  echo "Da tra ve nhu cu. Rut cap iPhone ra duoc roi."
  exit 0
}
trap cleanup INT TERM

if [ "$(id -u)" != "0" ]; then
  echo "Chay bang: sudo bash share-iphone.sh"; exit 1
fi

echo "=== 1/6: Don dnsmasq cu + tat usbmuxd he thong ==="
# dnsmasq cu (cua NM hoac phien truoc) giu cong 67 tren 10.42.0.1 la nguyen
# nhan loi "Address already in use" — phai don truoc.
nmcli connection down iphone-usb 2>/dev/null
pkill -f "dnsmasq.*enx" 2>/dev/null
sleep 1
systemctl stop usbmuxd 2>/dev/null
pkill -x usbmuxd 2>/dev/null
sleep 1

echo "=== 2/6: Chay usbmuxd Mode 3 ($USBMUXD_BIN) ==="
USBMUXD_DEFAULT_DEVICE_MODE=3 "$USBMUXD_BIN" -f >"$USBM_LOG" 2>&1 &
USBMUXD_PID=$!
sleep 1
kill -0 "$USBMUXD_PID" 2>/dev/null || { echo "LOI: usbmuxd khong chay. Xem $USBM_LOG"; tail -5 "$USBM_LOG"; exit 1; }

echo ""
echo ">>> GIO CAM CAP IPHONE VAO (may dang MO KHOA, da tat Wi-Fi + du lieu di dong)."
echo ">>> Neu iPhone dang cam san tu truoc thi RUT RA CAM LAI. Dang cho card cdc_ncm :5.2 ..."
for i in $(seq 1 90); do
  for d in /sys/class/net/enx*; do
    [ -e "$d/device" ] || continue
    drv=$(basename "$(readlink -f "$d/device/driver" 2>/dev/null)" 2>/dev/null)
    usb=$(basename "$(readlink -f "$d/device" 2>/dev/null)")
    [ "$drv" = "cdc_ncm" ] || continue
    case "$usb" in
      *:5.2) IFACE=$(basename "$d") ;;
      *:5.4) AUX=$(basename "$d") ;;
    esac
  done
  [ -n "$IFACE" ] && break
  sleep 1
done
if [ -z "$IFACE" ]; then
  echo "LOI: 90 giay van chua thay card :5.2 cdc_ncm."
  echo "Kiem tra: lsusb -t phai thay Driver=cdc_ncm (khong phai ipheth). Xem log: $USBM_LOG"
  tail -5 "$USBM_LOG"
  kill "$USBMUXD_PID" 2>/dev/null; systemctl start usbmuxd 2>/dev/null
  exit 1
fi
echo "Card that: $IFACE (:5.2) | Card phu: ${AUX:-khong co} (:5.4)"

echo "=== 3/6: Giu interface khoi NetworkManager, cap IP $GW_IP ==="
[ -n "$AUX" ] && nmcli device set "$AUX" managed no 2>/dev/null
nmcli device set "$IFACE" managed no 2>/dev/null
ip link set "$IFACE" up
ip addr flush dev "$IFACE"
ip addr add "$GW_IP/24" dev "$IFACE"
ip -br addr show "$IFACE"

echo "=== 4/6: NAT / forward / Tailscale exit node ==="
# Upstream wifi: tu detect tu default route (bo qua tailscale0 va card iPhone)
DETECTED=$(ip route show default 2>/dev/null | awk '{print $5}' | grep -v -e tailscale0 -e "$IFACE" | head -1)
[ -n "$DETECTED" ] && UP_WIFI="$DETECTED"
echo "Upstream: $UP_WIFI (+ tailscale0 neu co)"
sysctl -w net.ipv4.ip_forward=1 >/dev/null
iptables -C INPUT -i "$IFACE" -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -i "$IFACE" -j ACCEPT
iptables -C FORWARD -i "$IFACE" -j ACCEPT 2>/dev/null || iptables -I FORWARD 1 -i "$IFACE" -j ACCEPT
iptables -C FORWARD -o "$IFACE" -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || iptables -I FORWARD 1 -o "$IFACE" -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
command -v tailscale >/dev/null && tailscale status 2>/dev/null | grep -q "exit node" && \
  tailscale set --exit-node-allow-lan-access=true
iptables -t nat -C POSTROUTING -s "$SUBNET" -o "$UP_WIFI" -j MASQUERADE 2>/dev/null || iptables -t nat -A POSTROUTING -s "$SUBNET" -o "$UP_WIFI" -j MASQUERADE
if ip link show tailscale0 >/dev/null 2>&1; then
  iptables -t nat -C POSTROUTING -s "$SUBNET" -o tailscale0 -j MASQUERADE 2>/dev/null || iptables -t nat -A POSTROUTING -s "$SUBNET" -o tailscale0 -j MASQUERADE
  iptables -t mangle -C FORWARD -o tailscale0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu 2>/dev/null || iptables -t mangle -A FORWARD -o tailscale0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu
fi

echo "=== 5/6: Chay dnsmasq thu cong + flap link kich iPhone xin DHCP ==="
: > "$DNSM_LOG"
dnsmasq --no-daemon --conf-file=/dev/null --interface="$IFACE" --bind-interfaces \
  --except-interface=lo --no-resolv --no-hosts --log-dhcp \
  --dhcp-range=10.42.0.10,10.42.0.254,255.255.255.0,1h \
  --dhcp-option=6,1.1.1.1,8.8.8.8 >>"$DNSM_LOG" 2>&1 &
DNSM_PID=$!
sleep 2
kill -0 "$DNSM_PID" 2>/dev/null || { echo "LOI: dnsmasq khong chay:"; cat "$DNSM_LOG"; cleanup; }
# Flap bang lenh (KHONG rut cap) de iPhone gui lai DHCPDISCOVER
ip link set "$IFACE" down; sleep 2; ip link set "$IFACE" up

IPHONE_IP=""
for i in $(seq 1 40); do
  # Loi kinh dien tren may nay: interface rot mat IP giua chung -> cap lai ngay,
  # dnsmasq dang chay se tu hoi phuc (da chung kien o phien thanh cong).
  ip -br addr show "$IFACE" | grep -q "$GW_IP" || ip addr add "$GW_IP/24" dev "$IFACE" 2>/dev/null
  IPHONE_IP=$(grep -oE "DHCPACK\($IFACE\) 10\.42\.0\.[0-9]+" "$DNSM_LOG" | grep -oE "10\.42\.0\.[0-9]+" | tail -1)
  [ -n "$IPHONE_IP" ] && break
  [ "$i" = "20" ] && { ip link set "$IFACE" down; sleep 2; ip link set "$IFACE" up; }
  sleep 1
done

echo "=== 6/6: Ket qua ==="
if [ -n "$IPHONE_IP" ]; then
  echo "THANH CONG: iPhone nhan IP $IPHONE_IP"
  ip route get "$IPHONE_IP" || true
  ping -c 2 -W 2 "$IPHONE_IP" || echo "(Ping khong tra loi cung khong sao neu Safari vao mang duoc)"
  echo "Mo Safari tren iPhone: http://1.1.1.1 roi google.com"
else
  echo "Chua thay DHCPACK sau 40 giay. Log dnsmasq:"
  tail -20 "$DNSM_LOG"
  echo "Thu: giu nguyen script, rut cap cam lai 1 lan roi doi them 20 giay."
fi

echo ""
echo ">>> Dang share. De nguyen cua so nay, dung xong thi Ctrl+C."
wait "$DNSM_PID"
cleanup
