## Chia sẻ Internet từ Linux sang iPhone qua USB

Bản x86-64 này sửa lỗi thiếu `pkexec` trên Debian headless. Nếu đang chạy với quyền root, ứng dụng gọi helper trực tiếp. Nếu chưa có quyền root, ứng dụng ưu tiên `pkexec`. Khi thiếu `pkexec`, CLI dùng `sudo` trong terminal. GUI hướng dẫn cài polkit hoặc dùng CLI. Khi kết nối SSH, dùng `ssh -t` để có terminal.

### Tải và kiểm tra

Tải cả hai tệp trong **Assets** vào cùng một thư mục. Sau đó chạy

```sh
sha256sum -c Share-iPhone-x86_64.AppImage.sha256
chmod +x Share-iPhone-x86_64.AppImage
./Share-iPhone-x86_64.AppImage --cli
```

Bỏ `--cli` để dùng giao diện. Trên GNU screen, tạo phiên bằng `LC_ALL=C.UTF-8 screen -U -S iphone` rồi chạy ứng dụng trong phiên. Gắn lại bằng `LC_ALL=C.UTF-8 screen -U -r iphone`. Dùng `--ascii` cho terminal cũ. Nhấn Ctrl+C để dừng và khôi phục mạng.

### Thay đổi từ 3.6

- Giao diện gọn hơn, trạng thái USB, IP và uplink dễ xem. Debug log có khung riêng, giữ 2.000 dòng, hỗ trợ sao chép và cuộn tự động.
- Sửa hiển thị tiếng Việt trong CLI. Cải thiện dọn tiến trình khi mất GUI hoặc rút cáp, khôi phục usbmuxd và NetworkManager.
- Dùng sharun, uruntime và DwarFS. Khi thiếu FUSE, ứng dụng có thể tự giải nén vào thư mục cho phép ghi và chạy tệp, rồi tự dọn khi thoát.

Đã kiểm tra tự động bằng thiết bị và mạng mô phỏng. Để chia sẻ thật cần Linux glibc tương thích, libudev của host, OpenSSL 3, systemd, cdc_ncm và công cụ mạng hệ thống. GUI cần X11 hoặc XWayland. Trên Alpine và Debian cũ chỉ kiểm tra được lệnh `--help`.

### Checklist trên máy thật

- [ ] So sánh trạng thái ban đầu của usbmuxd, quyền lockdown, NetworkManager, iptables, ip_forward và Tailscale với trạng thái sau khi dừng.
- [ ] Trên Debian không có polkit, chạy CLI trong screen, nhập mật khẩu sudo khi được hỏi. Kiểm tra hủy xác thực và thử lại.
- [ ] Kiểm tra sạc, Trust, USBMUXD_DEFAULT_DEVICE_MODE=3, cấu hình 5 và cdc_ncm 02/04. Khi có nhắc, rút cáp rồi cắm lại.
- [ ] Tắt Wi-Fi và dữ liệu di động trên iPhone. Kiểm tra DHCP, DNS, Safari, NAT qua uplink và Tailscale, subnet dự phòng khi 10.42 đã bận.
- [ ] Chạy liên tục 30 phút. Thử Restart, Kill, đóng GUI, Ctrl+C, SIGTERM và mất kết nối. Kiểm tra tiến trình, thư mục tạm và cấu hình mạng sau mỗi lần.
