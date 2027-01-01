# Share iPhone AppImage — Báo cáo build & test

## Kiểm tra sau v3.7 không cần iPhone

Sau khi build, chạy `./appimage/verify.sh` bằng người dùng thường để
kiểm tra cả nhánh sudo. Cài công cụ Python bằng
`python3 -m pip install -r requirements.txt` trong môi trường ảo.

- AppImage không có DISPLAY chạy `--help`, báo lỗi khi mở GUI, thiếu
  giá trị `--uplink`, chọn `lo`, thiếu công cụ xác thực hoặc thiếu TTY.
- Xvfb kiểm tra hủy pkexec, Kill khi chờ xác thực, thử lại và đóng khi
  đang chạy. GNU screen dùng sudo giả qua TTY. Không nhập mật khẩu thật.
- Sysfs giả lập năm lần đổi cổng, config 4/5 và ngắt USB. Kiểm tra
  lệnh khôi phục từ snapshot, kể cả khi service và socket không chạy
  hoặc tùy chọn Tailscale đã bật hay không đọc được.

Các thử nghiệm này không thay đổi mạng thật. Giữ nguyên các mục
[nghiệm thu trên máy thật](#checklist-nghiệm-thu-trên-máy-thật) cho VinhDebian.

## Sửa lỗi Debian headless • 27/12/2026

- [Release v3.7](https://github.com/vinhUIT01/share-ios-usb-tethering/releases/tag/v3.7)
  gồm AppImage 16.434.645 byte và tệp SHA256. Đã tải cả hai qua HTTP
  không cần đăng nhập, kiểm tra checksum và chạy thử chính bản tải xuống.
  SHA256 của AppImage là
  `d92ad031fbc1d1a24429bda1ba75bc8f7fc652a1e219758d897434902b5f019f`.
- [CI theo tag](https://github.com/vinhUIT01/share-ios-usb-tethering/actions/runs/52081137004)
  đạt 41 test, Ruff, mypy strict, Bandit (0 Medium/High), ShellCheck,
  20 vòng GUI, 50.000 dòng log, SIGKILL/EOF và kiểm tra 41 ELF với GLIBC
  tối đa 2.35. AppImage tự giải nén khi thiếu FUSE. Đã chạy mô phỏng
  Start → Debug log → Restart → Kill → đóng và xác nhận dọn thư mục tạm.
- Đã tái hiện lỗi `[Errno 2]` trên AppImage cũ khi máy chưa cài pkexec.
  Bản sửa tìm công cụ theo PATH. Khi thiếu cả hai công cụ, lệnh thoát mã
  1 và chỉ cách dùng sudo. Trên GUI, lỗi hiện ở màn hình chính và người
  dùng có thể thử lại.
- Thử CLI với PATH cô lập và helper mô phỏng. Các trường hợp gồm đã là
  root, có cả hai công cụ, chỉ có sudo, thiếu cả hai, không có terminal,
  công cụ biến mất trước khi chạy, người dùng hủy và nhận SIGTERM trong
  khi chờ xác thực. Helper chỉ nhận Start sau khi đã báo IDLE. Dry-run
  bình thường luôn bỏ qua xác thực.
- Dùng GNU screen thật với locale C, AppImage thật và lệnh sudo mô
  phỏng. Lời nhắc được gửi tới /dev/tty và nhận phản hồi qua terminal.
  Luồng lệnh JSON vẫn riêng biệt. Đã kiểm tra tiếng Việt, nhận lease
  mô phỏng và dọn dẹp qua Ctrl+C.
- Trước khi nghiệm thu, thử thêm trên máy Debian không cài polkit.
  Kết nối bằng `ssh -t`, tạo phiên `LC_ALL=C.UTF-8 screen -U -S iphone`,
  chạy `./Share-iPhone-x86_64.AppImage --cli` khi chưa là root. Thử hủy,
  sau đó chạy lại và xác thực sudo thật. Kiểm tra không có thay đổi mạng
  khi hủy, rồi làm theo checklist máy thật bên dưới. Không ghi mật khẩu
  vào log hay báo cáo.

## Bản Codex • 22/12/2026

Đây là kết quả chạy mô phỏng trên Linux x86-64. Các mục lịch sử từ
12/12 bên dưới mô tả từng bản cũ. Không áp dụng lại cờ hạ quyền usbmuxd
hay thao tác ghi `authorized` trong các bản thử trước đây.

### Kết quả cục bộ

- AppImage DwarFS 16.417.305 byte. SHA256
  `3e9ae4d5a3e5676df3990e30c3f576e91779f92b8f910380d4014b9c0cd0e813`.
  Dùng tệp .sha256 đi kèm cho từng bản build trên Actions.
- Self-check trước đóng gói và sau giải nén đều đạt. Đã kiểm tra 41
  ELF, GLIBC cao nhất 2.35, RUNPATH và libudev từ host. Python, Tk và
  glibc riêng được xác nhận qua /proc/self/maps. Không strip Python.
- Ruff, mypy strict trên 12 tệp Python, ShellCheck mức warning đều đạt.
  Bandit trên ứng dụng có 0 Medium, 0 High. 33 unit/integration test đạt.
- GUI chạy bằng Python và mã trong gói dưới Xvfb. 20 vòng Start →
  RUNNING → Restart → Kill, một helper. Từ vòng 5 đến vòng 20 RSS GUI
  39.444 → 39.448 KiB, FD 10 → 10, luồng 3 → 3. Bài đo riêng cho
  client và helper cộng lại 58.920 → 58.944 KiB, FD 10 → 10, luồng 3 → 3.
- Đẩy 50.000 dòng vào khung Debug log, RSS ở 10.000 và 50.000 dòng
  đều 39.712 KiB. Copy Log khớp đúng 2.000 dòng cuối. Đã thử tắt cuộn,
  chọn uplink, bật Tailscale, Escape, Kill và đóng cửa sổ. SIGKILL GUI
  khi RUNNING khiến helper thoát qua EOF với mã 0, xóa stage và được thu hồi.
- Tk cũ không có Xft nên một số chữ tiếng Việt trong ảnh chụp Xvfb
  hiện thành mã Unicode. Bản mới dùng Tk 8.6.12 có Xft, bộ font của
  desktop và font cố định cho log. Đã kiểm tra ảnh chụp chữ có dấu.
- Không có /dev/fuse, không tạo được ánh xạ UID. AppImage tự giải nén
  khi chạy trực tiếp, dọn thư mục sau Ctrl+C trong screen. Chế độ ép
  giải nén cũng qua SIGTERM ở cả UTF-8 và ASCII. uruntime có thể giữ lại
  tệp khóa 0 byte. Xem [đánh giá AnyLinux](ANYLINUX.md).
- Với locale C và cửa sổ screen không bật UTF-8, log gốc chứa byte
  `43 e1 ba af 6d` cho “Cắm” nhưng PTY khi gắn lại nhận
  `43 c3 a1 c2 ba c2 af 6d`. Với `screen -U` lúc tạo và gắn lại,
  cả log và PTY chứa đúng “THÀNH CÔNG: iPhone nhận IP 10.42.0.26”
  trong ba trường hợp C.UTF-8, C và không đặt locale. Đã tắt cơ chế
  tự chuyển locale và UTF-8 của Python trong bài thử.
- Thử riêng tmux 3.5a với AppImage thật, không có DISPLAY. Đọc đúng
  thông báo DHCP mô phỏng có dấu và không còn thư mục tạm sau Ctrl+C.
- Đã chạy Python, dnsmasq và usbmuxd từ stage 0700, thư mục làm việc
  `/`, chỉ đặt PATH và LANG=C. Qua bài kiểm tra EOF sau lease mô phỏng.
  Cũng đã kiểm tra tín hiệu dừng trong lúc giải nén, trường hợp thiết bị
  đến muộn, nhắc cắm lại sau 3 giây và báo mất USB sau ba lần kiểm tra.
  Đây là kiểm thử môi trường tối giản và sysfs giả. Chưa chạy pkexec thật.

- Đã mô phỏng trường hợp máy không có usbmuxd.socket, dừng socket lỗi,
  và lỗi NAT sau khi đã dừng cả socket lẫn service. Kiểm tra thứ tự khôi
  phục và tệp cấu hình NM trong thư mục tạm với một giao diện ban đầu
  unmanaged. Đã chạy AppImage trực tiếp dưới Xvfb khi thiếu FUSE, mở
  Debug log, Restart, Kill và đóng cửa sổ. Thư mục tạm được dọn sạch.

### Checklist nghiệm thu trên máy thật

- [ ] So sánh trước/sau bằng iptables-save, ip addr, ip route, sysctl
  net.ipv4.ip_forward, trạng thái usbmuxd.service/socket, uid:gid của
  /var/lib/lockdown, trạng thái managed của từng giao diện NM và tùy chọn
  Tailscale LAN. Không chia sẻ log thô
  có thông tin cá nhân.
- [ ] Chạy GUI thường trên X11 và Wayland có XWayland. Thử đường FUSE,
  namespace nếu có và ép giải nén. Xác nhận pkexec hỏi một lần, helper
  có quyền root trên host, không yêu cầu mật khẩu khi Restart và Kill.
- [ ] Cắm sau Start rồi thử lại khi đã cắm sẵn. Kiểm tra sạc, Trust,
  config 5 và cdc_ncm 02/04. Nếu còn config 4, xác nhận nhắc rút cắm
  sau khoảng 3 giây. Rút cắm 5 lần và đổi cổng.
- [ ] Tắt Wi-Fi và dữ liệu di động trên iPhone. Kiểm tra DHCPACK dưới
  15 giây, DNS, Safari, NAT qua uplink và exit node, tải liên tục 30 phút.
  Thử subnet 10.42 đã bận và Debian không cài nmcli.
- [ ] Đối chiếu snapshot sau Kill, đóng cửa sổ, Ctrl+C/SIGTERM và khi
  GUI chết. Xác nhận không còn tiến trình con, stage, chain IOS_TETHER_*,
  IP gateway hay cấu hình NM tạm. Kiểm tra Files truy cập ảnh như trước.

## Lịch sử các bản trước

Ngày: 2026-12-12. Kiến trúc theo chốt của Neon (Gemini 4 Neon Extra High,
URL context bật, chat AI Studio `15xfv2ocXZSgXkvb0ZNtRSlPfcub8d3Y6`),
chi tiết trong `NEON-DECISIONS.md`.

## Sản phẩm

- `Share-iPhone-x86_64.AppImage` — 17 MB
- SHA256: `1ad455961b401b990af22b0396131493bf447537f92452d0e04225b3239df987` (v3.6)
- Extract ra 50 MB. Chạy: `chmod +x Share-iPhone-x86_64.AppImage && ./Share-iPhone-x86_64.AppImage`

## Kiến trúc

- GUI Python 3.12 + Tkinter/ttk (theme clam), đóng gói python-build-standalone
  ngay trong AppImage, không PyInstaller. Cửa sổ 560×460, 5 trạng thái
  IDLE/STARTING/RUNNING/STOPPING/ERROR, 4 badge (Service, iPhone USB,
  Client IP, Uplink), dropdown uplink (Auto), checkbox Tailscale LAN access,
  nút Start/Restart/Kill/Copy Log, log ring-buffer tối đa 2.000 dòng.
- GUI chạy user thường; một root helper sống dài qua `pkexec`, giao tiếp
  JSON-lines qua stdin/stdout. Nhập mật khẩu 1 lần; Restart/Kill không hỏi lại.
  Helper thấy stdin EOF (GUI crash/kill -9) thì tự cleanup rồi thoát.
- Trước khi pkexec, GUI stage backend + helper + Python vào
  `$XDG_RUNTIME_DIR/ios-tether-<pid>-*/` (0700, tmpfs thật) vì root không
  đọc được FUSE mount của AppImage. Không cài polkit policy, portable 100%.
- Kill = cleanup đầy đủ nhưng helper vẫn sống (IDLE) để Start lần sau không
  hỏi mật khẩu. Đóng cửa sổ = quit, helper cleanup + thoát, xóa thư mục stage.

## Đóng gói cô lập (không đụng driver iPhone native systemwide)

Bundle trong `usr/backend/` (build từ source, RUNPATH `$ORIGIN/../lib` cho
binary, `$ORIGIN` cho thư viện, không `LD_LIBRARY_PATH` global):

- usbmuxd `78a75a3`, libplist `978fe42`, libimobiledevice-glue `864943c`,
  libusbmuxd `9e277ff`, libtatsu `5d31f58`, libimobiledevice `0d84d1c`,
  libusb `2958bdb`, dnsmasq 2.91 (COPTS tối thiểu: no TFTP/DHCPv6/script/
  auth/ipset/loop/dumpfile/inotify).
- Dùng của host: iptables, ip, nmcli, systemctl, tailscale; thư viện generic
  của host: libc, libssl/libcrypto, libcurl, libm.
- Socket `/var/run/usbmuxd` và pairing `/var/lib/lockdown` dùng chung có chủ
  đích để giữ Trust cũ. Khi chạy: `systemctl mask --runtime` + stop
  usbmuxd.service/.socket của hệ thống (chặn udev bật lại khi iPhone
  re-enumerate mode 3), chạy usbmuxd bundle với
  `USBMUXD_DEFAULT_DEVICE_MODE=3` và `-U usbmux` nếu user tồn tại.
  Kill/quit/EOF: unmask + start lại service hệ thống nếu trước đó đang chạy,
  trigger udev Apple `05ac` để Files/Nautilus thấy iPhone như cũ.
- Nhận diện interface động qua sysfs (driver cdc_ncm, idVendor 05ac,
  bConfigurationValue 5, bInterfaceNumber 02; bỏ qua 04), không hardcode
  tên interface hay bus/port.
- NetworkManager: file runtime `/run/NetworkManager/conf.d/99-ios-tether.conf`
  unmanage đúng interface USB + `nmcli device set managed no`; cleanup gỡ cả hai.
- iptables: chain riêng IOS_TETHER_IN/FWD/NAT/MANGLE, jump insert đầu chain,
  NAT + MSS clamp cho cả uplink Wi-Fi và tailscale0. Snapshot và khôi phục
  đúng `net.ipv4.ip_forward` và Tailscale `--exit-node-allow-lan-access` cũ,
  không hardcode. Startup idempotent: dọn tàn dư trước khi setup.
- dnsmasq bundle: `--bind-interfaces --interface=<usb> --except-interface=lo
  --listen-address=10.42.0.1`, DHCP 10.42.0.10–254, gateway 10.42.0.1,
  DNS client 1.1.1.1/8.8.8.8. Monitor tự gắn lại IP gateway nếu link flap
  làm mất, flap lần 2 sau 20s nếu chưa có lease.

Build bằng zig cc `-target x86_64-linux-gnu.2.35` thay container Ubuntu 22.04
(VM build không có container runtime). GLIBC yêu cầu cao nhất đo được:
backend 2.34, Python 2.17 → chạy từ Ubuntu 22.04 / Zorin 17 trở lên.

Lưu ý build: tuyệt đối không `strip` binary/thư viện python-build-standalone
(strip làm hỏng ELF relocatable, đã verify live). `package.sh` có self-check
chạy Python + import tkinter + backend `--help/--version` trước khi đóng gói.

## Kết quả test (VM build, 2026-12-12)

### Static

- ruff check: PASS. mypy --strict (app.py, helper.py): PASS, 0 lỗi.
- bandit -r app/: 0 Medium, 0 High; 5 Low (subprocess không shell, informational).
  Không `shell=True`, không path /tmp cố định.
- shellcheck -S warning (package.sh, build-stack.sh, build-dnsmasq.sh, AppRun): PASS.
- cppcheck --enable=warning,performance,portability trên code C upstream
  (không có code C tự viết): usbmuxd 8 cảnh báo portability `varFuncNullUB`
  trong conf.c (truyền NULL cho variadic string_concat — upstream, thực tế
  chạy đúng trên x86_64); dnsmasq có cảnh báo upstream trong cache.c/
  dhcp-common.c/forward.c (printf type, nullPointer...) — chạy dở thì dừng
  vì quá chậm, log ở `logs/cppcheck-*.txt`. Không giấu: tiêu chí "0 error"
  của Neon đạt cho code tự viết (Python/shell), code C upstream còn cảnh báo
  như trên.
- ELF audit bản extract: RUNPATH đúng cho mọi backend binary/lib;
  GLIBC max backend 2.34, Python 2.17; `ldd` usbmuxd resolve thư viện iPhone
  từ backend/lib không cần LD_LIBRARY_PATH; 0 hardcoded path máy build.

### Unit / integration / dry-run (9 test, PASS)

- Parse lease IP, default uplink (loại tailscale0), nhận diện interface
  sysfs giả (02 thật, 04 phụ, vendor 05ac, config 5, cdc_ncm).
- Log ring-buffer: bơm 50.000 dòng, cap đúng 2.000, RAM traced < 5 MB.
- Helper dry-run Start → RUNNING → IP giả 10.42.0.26 → Restart → Stop → IDLE;
  lệnh ghi lại gồm mask --runtime, chain NAT riêng, ip_forward=1 rồi khôi
  phục snapshot, Tailscale allow-lan khôi phục, unmask, xóa chain.
- Cleanup idempotent (gọi 2 lần không lỗi).
- Helper subprocess: protocol JSON + quit exit 0; EOF watchdog: đóng stdin
  khi đang RUNNING → helper tự cleanup, exit 0.
- 20 vòng Start → Restart → Stop qua HelperClient: RSS vòng 5 = 21.508 KB,
  vòng 20 = 21.528 KB (tăng 20 KB, ngưỡng Neon < 3 MB); FD 6 → 6;
  thư mục stage bị xóa, không còn helper mồ côi.

### GUI E2E (Xvfb, Python trích từ chính AppImage, dry-run)

- Start → RUNNING + badge DHCP 10.42.0.26; trạng thái nút đúng.
- Restart ×5 OK. Bơm 5.000 dòng log, cap ring-buffer giữ đúng.
- Kill → IDLE. Đóng cửa sổ → stage cleanup. `GUI_XVFB_PASS`.
- Kill -9 GUI khi đang RUNNING: helper tự thoát qua EOF watchdog,
  không orphan (verify bằng PID thật).

### Memory leak child process

- Valgrind --leak-check=full: dnsmasq `--version` definitely lost 0 bytes,
  ERROR SUMMARY 0; usbmuxd `--help` no leaks possible, ERROR SUMMARY 0.
- ASAN+LeakSanitizer build dnsmasq chạy `--version`: sạch, exit 0.
- Chưa làm được trong VM: ASAN usbmuxd + 5 lần rút/cắm cáp thật.

## Chưa verify — cần test trên IdeaPad + iPhone 7 Plus thật

Dry-run/VM không chứng minh được các mục này, không tuyên bố đã pass:

1. pkexec/polkit agent + GNOME Wayland/XWayland trên máy Morton; Python
   stage chạy dưới root.
2. DHCP thật < 15s, iPhone vào mạng, IP public qua Tailscale exit node,
   tải liên tục 30 phút, cắm cổng USB khác vẫn nhận đúng interface.
3. Snapshot hệ thống trước/sau Kill khớp 100%: iptables không còn
   IOS_TETHER_* (rule Tailscale/UFW nguyên vẹn), ip_forward giữ nguyên,
   mất IP 10.42.0.1/24, NM managed lại, usbmuxd hệ thống unmasked và
   Files mở được ảnh iPhone, owner /var/lib/lockdown đúng.
4. Hành vi Trust prompt, NM runtime conf trên đúng bản NetworkManager của máy.
5. File cấu hình vĩnh viễn còn sót từ guide cũ (udev/systemd/dispatcher)
   nếu còn trên máy có thể ảnh hưởng test — chưa xác nhận đã gỡ.

## Cách dùng

```bash
chmod +x Share-iPhone-x86_64.AppImage
./Share-iPhone-x86_64.AppImage
```

Cắm iPhone đã mở khóa (tắt Wi-Fi/mobile data để test chắc), bấm Start,
nhập mật khẩu 1 lần, chờ badge Client IP hiện 10.42.0.x rồi mở Safari.
Restart khi cần làm lại phiên; Kill để dừng và khôi phục trạng thái hệ thống.

## v2 — fix Errno 103 khi Start (2026-12-12 18:38, Morton test thật)

Bản v1 lỗi ngay khi bấm Start trên máy Morton:
`[Errno 103] Software caused connection abort: '/tmp/.mount_Share-.../usr/backend/bin/usbmuxd'`
— copy backend từ FUSE mount của AppImage sang $XDG_RUNTIME_DIR bị abort
trước cả pkexec. Fix v2:

- Stage eager trong background thread ngay khi GUI mở (có lock, Start chờ
  staging xong nếu bấm sớm), log "Backend đã stage xong".
- Đường chính: extract thẳng từ file `$APPIMAGE` bằng
  `--appimage-extract` từng pattern (`usr/backend/*`, `usr/python/*`,
  `usr/share/ios-tether/*`) vào stage dir rồi rename vào chỗ — không đọc
  FUSE mount nữa. Extract fail thì fallback copy từ AppDir.
- Copy fallback dùng copyfile+copymode retry 3 lần (copy2 metadata dễ fail
  trên FUSE), verify size + executable sau stage.
- Regression test mới `TestStaging`: stage qua extract với APPDIR trỏ vào
  mount không tồn tại vẫn OK; APPIMAGE bogus thì fallback copy OK.
  Tổng 11 unit test PASS, GUI Xvfb dry-run với APPIMAGE env PASS.

### v2.1 — harden theo review Neon (cùng ngày)

Neon review plan fix: root cause 103 là FUSE daemon chết giữa syscall
(không phải metadata copy2); AppRun đã `exec` thẳng GUI nên không đóng
keepalive sớm. Bổ sung: sanitize env khi gọi --appimage-extract
(gỡ APPDIR/APPIMAGE/LD_*/PYTHON*, stdout DEVNULL), pre-check APPIMAGE +x,
copy chunked read/write tránh sendfile + fail-fast khi 103/107, verify
broken symlink + exec smoke usbmuxd/dnsmasq/python trong stage (bắt
noexec tmpfs), fallback stage sang ~/.cache/ios-tether nếu
$XDG_RUNTIME_DIR lỗi/ENOSPC/noexec, log diagnostic APPDIR khi stage fail.
Extract từng pattern riêng (runtime chỉ nhận 1 pattern/lần) và bảo toàn
symlink đã có từ v2. 11 unit test + GUI Xvfb PASS lại trên v2.1.

## v3 — fix kẹt chờ cdc_ncm, mất sạc (2026-12-12 18:46, Morton test thật)

v2.1 qua được staging/pkexec/helper, mask+stop usbmuxd hệ thống, chạy
usbmuxd đóng gói Mode 3, rồi kẹt chờ interface :5.2; iPhone mất trạng
thái sạc. Nguyên nhân khả dĩ nhất: libusb đóng gói build --disable-udev
(hotplug netlink) + usbmuxd drop -U usbmux -> không nhận iPhone
re-enumerate sau mode switch, không set config 5. Manual script chạy
root với usbmuxd tự build nên không dính. Fix v3: rebuild libusb bật
udev (link libudev/libcap host, GLIBC 2.17), bỏ -U chạy root như manual
+ cleanup chown -R usbmux:usbmux /var/lib/lockdown, GUI log thêm tail
usbmuxd.log + tóm tắt Apple USB sysfs mỗi 5s khi chờ. 11 unit test +
GUI Xvfb PASS; ldd verify libudev.so.1 resolve từ host.

### v3.1 — Neon review cycle 2 (GO)

Neon chỉnh cơ chế: race libusb netlink vs 39-usbmuxd.rules — re-enumerate
thì node USB mới root:root, usbmux user ăn EACCES, sau đó udev rule đặt
bConfigurationValue=0 nên mất sạc, kẹt config 0. Bật udev cho libusb để
chỉ nhận arrival sau khi rules chạy xong. Bổ sung: snapshot uid:gid
/var/lib/lockdown để chown trả đúng (không hardcode usbmux), dọn stale
/run/usbmuxd.pid, modprobe cdc_ncm best-effort, usbmuxd -f -vv (không
-u/-z/--systemd), timeout thì log thêm dmesg usb/cdc_ncm. libudev.so.1
không bundle, link host. 11 unit + GUI Xvfb PASS.

## v3.2 — get_mode timeout khi cắm sẵn trước Start (2026-12-12 18:54)

Log thật v3.1: iPhone 3-2 pid=12a8 config=4 configs=4, vẫn sạc;
usbmuxd Found device, Requesting current mode, control transfer timeout
1000ms, Failed get mode, completing current mode, lang ID timeout,
device removed. Script thủ công proven yêu cầu cắm cáp SAU khi usbmuxd
Mode 3 đã chạy, cắm sẵn thì rút/cắm lại. Morton: PC chưa build driver
đời mới nên không test script thủ công được. Fix v3.2: helper tự toggle
sysfs authorized 0->1 một lần sau 3s chờ nếu Apple device còn initial
mode (<=4 configs), giả lập replug; log GUI nhắc rút/cắm lại. 12 unit
test + GUI Xvfb PASS.

## v3.3 — replug lên config 5, bug detect symlink (2026-12-12 18:57)

Morton rút/cắm lại lúc chờ: Trust popup lóe 0.25s, log cho thấy
config=5 configs=5 (mode switch thành công), vẫn sạc, nhưng helper vẫn
chờ cdc_ncm. Root cause: find_iphone_ifaces đi .parent theo đường
symlink /sys/class/net thay vì cây USB thật nên không thấy idVendor.
Fix: resolve() device trước khi leo parent, thêm regression test sysfs
symlink. Neon cycle 3: EP0 treo (lang ID cũng timeout), authorized
toggle NO-GO, SET_MODE fallback HARD NO-GO; chỉ replug vật lý, helper
log nhắc rút/cắm lại sau 3s nếu còn initial mode. Giảm usbmuxd -v,
lọc libusb debug khỏi GUI log. 13 unit + GUI Xvfb PASS (trước khi gỡ
toggle; parsing/initial-device test chạy lại sau gỡ).

## v3.4 — headless CLI (2026-12-13)

Morton xác nhận app dùng tốt trên phần cứng thật, hỏi terminal headless.
Thêm `--cli` foreground (Ctrl+C/SIGTERM dừng + cleanup), `--uplink`,
`--no-tailscale`, `--help`; không DISPLAY vẫn chạy, dùng chung staging +
pkexec helper. Dry-run CLI không DISPLAY: RUNNING + DHCP 10.42.0.26,
SIGINT rc=0. 13 unit PASS, AppImage --help qua extract-and-run PASS.
Lưu ý: pkexec vẫn có thể hiện hộp thoại polkit nếu chạy user thường
không có agent; chạy sudo thì helper trực tiếp root.

## v3.5 — Debian headless không NetworkManager (2026-12-13)

headless-debian sudo --cli: interface + uplink enp1s0 OK, dnsmasq thoát sớm,
nmcli Errno 2 x2, log tiếng Việt mojibake. Fix: nmcli optional (which
check, bỏ qua NM conf), dnsmasq --user=root (lease/pid trong stage 0700,
tránh drop nobody), đẩy tail dnsmasq/usbmuxd log ra GUI/CLI khi child
chết, CLI ép stdout UTF-8. 13 unit PASS. Chưa rõ dnsmasq chết vì
nobody hay nguyên nhân khác; bản này in log dnsmasq để chốt nếu còn lỗi.

## v3.6 — tự xoay subnet + dnsmasq --port=0 (2026-12-13)

headless-debian: dnsmasq failed to create listening socket for 10.42.0.1:
Address already in use (cổng 53 bị chiếm). Morton: tự xoay IP khác.
Fix: choose_subnet_base quét ip addr/route, chọn 10.42..10.49.0/24
trống đầu tiên, gateway/NAT/DHCP range/lease parse theo subnet đã chọn;
dnsmasq --port=0 tắt DNS server (client nhận 1.1.1.1 trực tiếp) nên
không còn tranh cổng 53. 13 unit PASS.
