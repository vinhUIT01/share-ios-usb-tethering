# Share internet cho iPhone 7 Plus từ IdeaPad — BẢN CUỐI (thủ công từng lần, 03/12/2026)

## Cách dùng duy nhất cần nhớ

Trên IdeaPad, chép `share-iphone.sh` về máy (ví dụ để ở `~/share-iphone.sh`), rồi mỗi lần cần share:

```bash
chmod +x ~/share-iphone.sh   # chỉ lần đầu
sudo bash ~/share-iphone.sh
```

Script bảo cắm cáp thì cắm iPhone (đang mở khóa, đã tắt Wi-Fi + dữ liệu di động; nếu đang cắm sẵn thì rút ra cắm lại). Thấy dòng `THANH CONG: iPhone nhan IP 10.42.0.x` là vào mạng được. Dùng xong `Ctrl+C` — script tự tắt dnsmasq/usbmuxd Mode 3, xóa NAT, trả usbmuxd hệ thống về như cũ.

## Script tự làm gì (đúng trình tự đã thành công)

1. Dọn dnsmasq cũ còn giữ cổng 67 trên `10.42.0.1` (lỗi `failed to create listening socket for 10.42.0.1: Address already in use` mà Morton gặp khi chạy dnsmasq lần 2 — chính instance cũ đó vẫn đang phục vụ nên “bằng cách nào đó vẫn có mạng”).
2. Dừng usbmuxd hệ thống, chạy `/usr/local/sbin/usbmuxd` với `USBMUXD_DEFAULT_DEVICE_MODE=3` ở background, log `/tmp/iphone-usbmuxd.log`.
3. Chờ và tự tìm card thật `cdc_ncm` cổng USB `:5.2` (các phiên đo được: `enxb2702d99898e`), cho card phụ `:5.4` (`enx7673821c472e`) vào unmanaged.
4. Giành interface khỏi NetworkManager (`managed no`), cấp `10.42.0.1/24`.
5. Nạp `ip_forward`, INPUT/FORWARD ACCEPT, NAT MASQUERADE ra Wi-Fi (`wlp0s20f3`, script tự detect từ default route) và ra `tailscale0`, kẹp MSS theo MTU Tailscale, `tailscale set --exit-node-allow-lan-access=true` (exit node `<exit-node>`).
6. Chạy dnsmasq thủ công foreground-log ra `/tmp/iphone-dnsmasq.log`, flap link bằng lệnh (không rút cáp) để kích iPhone xin DHCP, chờ `DHCPACK`. Trong lúc chờ, nếu interface rớt mất `10.42.0.1` (lỗi `DHCP packet received ... which has no address` / `Error sending DHCP packet: No such device` đã gặp), script tự cấp lại IP — dnsmasq đang chạy sẽ tự hồi phục, đúng như phiên thành công: transaction đầu lỗi OFFER, transaction sau (khi IP trở lại) đi hết `DISCOVER → OFFER → REQUEST → ACK 10.42.0.26`.

## Bài học của cả buổi 03/12 (để không chẩn đoán lại từ đầu)

- Buổi sáng: NetworkManager `shared` + dnsmasq của NM **có** chạy được (DHCPACK 07:02, vào mạng sau khi sửa Tailscale exit node).
- Buổi chiều: dnsmasq của NM start nhưng **không trả lời** DHCP nào — tcpdump thấy iPhone gửi DHCP Request 4 lần rồi tự lấy link-local `169.254.107.46`. Vì vậy bản cuối **không dùng NM để cấp DHCP nữa**, chỉ dùng dnsmasq thủ công.
- GNOME hiển thị card thật `Connected`, IP `10.42.0.1`, IPv4 `Shared to other computers` là đúng nhưng chưa đủ — phải có DHCPACK mới tính.
- iOS 15.8.6 không hiện mục Ethernet trong Cài đặt dù mạng đang chạy — bình thường.
- Bản “vĩnh viễn” (udev rename `iphone0`, systemd override, NM dispatcher) đã làm hỏng phiên chiều và bị loại bỏ. Không cài lại.
