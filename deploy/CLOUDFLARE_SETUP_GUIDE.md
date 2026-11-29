# Hướng Dẫn Cấu Hình Cloudflare Free & Tối Ưu VPS Google Cloud (2 vCPU / 4 GB RAM)

Tài liệu này được viết theo kiểu **cầm tay chỉ việc** dành cho người mới chưa từng dùng Cloudflare, giúp bạn triển khai MeoPhim chạy mượt hàng nghìn người xem đồng thời trên VPS **Google Cloud (2 vCPU / 4 GB RAM)** với chi phí thấp nhất.

---

## Tại sao kết hợp Google Cloud + Cloudflare Free + `CDN_HLS_SEGMENT_MODE=direct` tiết kiệm tới 99% hóa đơn GCP Egress?

Google Cloud (GCP) tính phí băng thông chiều ra (**Network Egress**) khá cao: khoảng **$0.12 – $0.19 / GB** (tùy khu vực châu Á / Việt Nam). Nếu một website xem phim truyền trực tiếp toàn bộ video, ảnh và HTML qua VPS Google Cloud:
- 1 người xem 1 tập phim HD (~1 GB) -> VPS tốn ~1 GB Egress (~$0.15).
- 1.000 người xem/ngày -> ~1.000 GB/ngày -> **$3.600 – $5.700/tháng** chỉ riêng tiền băng thông!

Giải pháp 3 lớp của MeoPhim triệt tiêu gần như hoàn toàn chi phí này:
1. **`CDN_HLS_SEGMENT_MODE=direct` (trong `.env` & `docker-compose.yml`)**:
   - VPS chỉ làm nhiệm vụ proxy file danh sách phát `.m3u8` siêu nhẹ (vài KB, được cache 15 giây tại Nginx + Cloudflare).
   - Toàn bộ các mảnh video nặng `.ts` / `.m4s` (chiếm **99%+ lưu lượng**) được trình duyệt người xem tải **trực tiếp** từ nguồn CDN upstream, **không đi qua VPS Google Cloud**.
2. **Cloudflare Free (Edge Cache toàn cầu — $0/tháng)**:
   - Hấp thụ tới 85–95% request trang web HTML SSR, API danh sách/chi tiết phim, ảnh poster `/px/i/*` và file JS/CSS tĩnh ngay tại máy chủ biên (Edge) của Cloudflare tại Việt Nam/Singapore.
   - Request đã có trong cache Cloudflare **không bao giờ chạm vào VPS** -> vừa không tốn GCP Egress, vừa giảm tải CPU/RAM cho VPS 4 GB.
3. **Cloudflare Free WAF & Rate Limiting**:
   - Chặn bot rác, crawler tự động và brute-force đăng nhập trước khi tới Nginx.

> **Lưu ý:** Toàn bộ hướng dẫn bên dưới dùng tên miền ví dụ `yourdomain.com` và IP ví dụ `<VPS_PUBLIC_IP>`. Hãy thay bằng tên miền và địa chỉ IP thực tế của VPS Google Cloud của bạn.

---

## Bước 1: Tạo tài khoản Cloudflare gói Free & thêm tên miền

1. Truy cập [https://dash.cloudflare.com/sign-up](https://dash.cloudflare.com/sign-up).
2. Nhập **Email** và **Mật khẩu** để đăng ký tài khoản miễn phí -> xác thực email.
3. Sau khi đăng nhập, ở góc trên bên phải (hoặc màn hình chào mừng), bấm **Add a domain** (hoặc **Onboard a domain**).
4. Nhập tên miền gốc của bạn (ví dụ: `yourdomain.com` — **không** nhập `https://` hay `www.`).
5. Chọn chế độ quét DNS **Quick scan for DNS records** -> bấm **Continue**.
6. Ở màn hình chọn gói dịch vụ (**Select a plan**):
   - Cuộn xuống dưới cùng, chọn gói **Free ($0 / month)** -> bấm **Continue**.
7. Cloudflare sẽ hiển thị danh sách bản ghi DNS quét được (nếu tên miền mới tinh có thể chưa có bản ghi nào) -> bấm **Continue to activation**.

---

## Bước 2: Đổi 2 Nameserver ở nhà cung cấp tên miền

Cloudflare sẽ cấp cho bạn **2 địa chỉ Nameserver** có dạng:
- `alice.ns.cloudflare.com`
- `bob.ns.cloudflare.com`
*(Tên cụ thể của bạn sẽ khác — hãy copy chính xác 2 dòng hiển thị trên màn hình Cloudflare).*

Tiếp theo, đăng nhập vào trang quản trị nơi bạn đã mua tên miền để thay đổi Nameserver:

- **Mắt Bão (MatBao)**:
  - Vào **Tên miền** -> chọn tên miền -> mục **DNS / Nameserver** -> chọn **Sử dụng Nameserver riêng (Custom Nameserver)** -> xóa hết NS cũ, dán 2 NS của Cloudflare -> bấm **Lưu**.
- **Tenten / iNET / PA Vietnam**:
  - Vào **Quản lý tên miền** -> bấm vào tên miền -> chọn **Đổi Nameserver** -> chọn **Nameserver khác** -> nhập 2 NS Cloudflare vào ô NS1 và NS2 -> bấm **Cập nhật**.
- **Namecheap**:
  - Vào **Domain List** -> bấm **Manage** -> mục **Nameservers** -> đổi từ *Namecheap BasicDNS* sang **Custom DNS** -> dán 2 NS Cloudflare -> bấm dấu tích xanh (**Save**).
- **GoDaddy**:
  - Vào **My Products** -> bấm **DNS** cạnh tên miền -> tab **Nameservers** -> bấm **Change Nameservers** -> chọn **I'll use my own nameservers** -> dán 2 NS Cloudflare -> bấm **Save**.

Quay lại Cloudflare bấm **Done, check nameservers now**. Chờ **5 – 30 phút** (tối đa 24h) cho tới khi trạng thái tên miền trên Cloudflare chuyển sang màu xanh **Active**.

---

## Bước 3: Cấu hình DNS bản ghi `A` & bật SSL/TLS `Full (strict)`

### 3.1. Trỏ DNS về IP VPS Google Cloud
1. Trong Cloudflare Dashboard, chọn tên miền -> vào menu bên trái **DNS -> Records**.
2. Bấm **Add record** để tạo (hoặc sửa) các bản ghi sau:

| Type | Name | Content (IPv4 address) | Proxy status | TTL |
| :--- | :--- | :--- | :--- | :--- |
| `A` | `@` | `<VPS_PUBLIC_IP>` | **Proxied (Đám mây màu cam)** | Auto |
| `A` | `www` | `<VPS_PUBLIC_IP>` | **Proxied (Đám mây màu cam)** | Auto |
| `A` | `cdn` *(tùy chọn nếu dùng subdomain CDN)* | `<VPS_PUBLIC_IP>` | **Proxied (Đám mây màu cam)** | Auto |

> **Quan trọng:** Cột **Proxy status** BẮT BUỘC phải là **Proxied (biểu tượng đám mây màu cam)** để traffic đi qua Cloudflare Cache & giấu IP thật của VPS. Nếu để *DNS only (mây xám)*, Cloudflare sẽ không cache và không bảo vệ VPS.

### 3.2. Thiết lập SSL/TLS chế độ `Full (strict)`
1. Vào menu **SSL/TLS -> Overview**.
2. Chọn chế độ mã hóa: **Full (strict)**.
3. Vào **SSL/TLS -> Edge Certificates**, đảm bảo bật:
   - **Always Use HTTPS**: `ON`
   - **Automatic HTTPS Rewrites**: `ON`
   - **Minimum TLS Version**: `TLS 1.2`

> **Lưu ý về chứng chỉ trên VPS:** Để `Full (strict)` hoạt động (không bị lỗi `526 Invalid SSL Certificate`), máy chủ Nginx ngoài cùng (host Nginx / Caddy / Reverse Proxy port 443 trên VPS) cần có chứng chỉ SSL hợp lệ cho `yourdomain.com`:
> - Cách nhanh nhất: Vào **SSL/TLS -> Origin Server -> Create Certificate** trên Cloudflare (miễn phí, hạn 15 năm), lưu `cert.pem` và `key.pem` lên VPS để host Nginx terminate HTTPS 443 và proxy về `http://127.0.0.1:8080` (`nginx_cdn` trong Docker).
> - Hoặc dùng **Let's Encrypt (Certbot)** trên host VPS.

---

## Bước 4: Tạo 2 Cache Rules miễn phí trên Cloudflare Dashboard

Gói Cloudflare Free hỗ trợ tạo miễn phí **10 Cache Rules**. Chúng ta chỉ cần tạo **2 Rule** cực kỳ quan trọng sau tại **Caching -> Cache Rules -> Create rule**.

### Rule 1: Cache Trang HTML SSR (Bypass cho người đã đăng nhập)
- **Rule name**: `MeoPhim - SSR HTML Cache`
- **When incoming requests match...**: chọn **Custom filter expression** -> bấm **Edit expression** và dán chính xác biểu thức sau:
  ```text
  (http.request.uri.path eq "/" or http.request.uri.path eq "/phimhay" or starts_with(http.request.uri.path, "/movie/") or starts_with(http.request.uri.path, "/loc-phim")) and not (http.cookie contains "sessionid" or http.cookie contains "access_token")
  ```
- **Then... (Cache eligibility)**: chọn **Eligible for cache**.
- **Edge TTL**: chọn **Use cache-control header if present, bypass cache if not** *(để Cloudflare tôn trọng chính xác header `s-maxage` mà Next.js/Nginx trả về)*.
- **Browser TTL**: chọn **Respect origin TTL**.
- Bấm **Deploy**.

### Rule 2: Cache Public API & Ảnh Proxy (`/px/i/*`)
- **Rule name**: `MeoPhim - Public API & Image Proxy`
- **When incoming requests match...**: chọn **Custom filter expression** -> bấm **Edit expression** và dán chính xác biểu thức sau:
  ```text
  ((starts_with(http.request.uri.path, "/api/movies/") and not contains(http.request.uri.path, "telemetry") and not contains(http.request.uri.path, "progress")) or starts_with(http.request.uri.path, "/api/v1/layout/placements") or starts_with(http.request.uri.path, "/api/site-config") or starts_with(http.request.uri.path, "/px/i/")) and http.request.method eq "GET"
  ```
- **Then... (Cache eligibility)**: chọn **Eligible for cache**.
- **Edge TTL**: chọn **Use cache-control header if present, bypass cache if not** *(tôn trọng `s-maxage` / `max-age` từ origin)*.
- **Browser TTL**: chọn **Respect origin TTL**.
- Bấm **Deploy**.

> **Kiểm tra nhanh sau khi bật:** Mở trình duyệt (Tab Ẩn danh) -> mở F12 -> tab **Network** -> tải lại trang `/phimhay` 2 lần -> kiểm tra Response Header có dòng `cf-cache-status: HIT` là đã thành công!

---

## Bước 5: Bật Tiered Cache, Bot Fight Mode & Rate Limit cho Login

### 5.1. Bật Tiered Cache (Miễn phí — giảm thêm 50–70% request về VPS)
1. Vào menu **Caching -> Tiered Cache**.
2. Bật **Smart Tiered Caching Topology** = **ON**.
   *(Khi bật tính năng này, các data center Cloudflare trên toàn cầu sẽ lấy cache từ trung tâm tầng trên của Cloudflare thay vì gọi trực tiếp về VPS Google Cloud).*

### 5.2. Bật Bot Fight Mode (Miễn phí)
1. Vào menu **Security -> Bots**.
2. Bật **Bot Fight Mode** = **ON**.

### 5.3. Tạo Rate Limiting Rule cho `/api/users/login` (Miễn phí 1 rule trên gói Free)
1. Vào menu **Security -> WAF -> Rate limiting rules -> Create rule**.
2. **Rule name**: `Protect Login Brute Force`
3. **When incoming requests match...** (Edit expression):
   ```text
   (http.request.uri.path contains "/api/users/login" or http.request.uri.path contains "/api/admin/auth/login") and http.request.method eq "POST"
   ```
4. **With the same characteristics**: chọn `IP`.
5. **When rate exceeds...**:
   - Requests: `10`
   - Period: `10 seconds` *(gói Free hỗ trợ chu kỳ 10 giây)*
6. **Then take action...**: chọn **Block** (Duration: `10 seconds`).
7. Bấm **Deploy**.

---

## Bước 6: Tối ưu hệ điều hành Ubuntu trên Google Cloud VPS (2 vCPU / 4 GB RAM)

SSH vào VPS Google Cloud Ubuntu và chạy lần lượt các lệnh dưới đây (với quyền `sudo`).

### 6.1. Tạo Swap 2 GB làm vùng đệm an toàn chống OOM Killer
```bash
# Kiểm tra xem đã có swap chưa
swapon --show

# Tạo file swap 2 GB
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile

# Tự động bật swap sau mỗi lần reboot VPS
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

# Kiểm tra lại RAM & Swap
free -h
```

### 6.2. Tinh chỉnh Kernel (`vm.swappiness=10` & `net.core.somaxconn=4096`)
```bash
cat <<'EOF' | sudo tee /etc/sysctl.d/99-meophim-tuning.conf
# Chỉ dùng swap khi RAM gần đầy, giữ hiệu năng cao cho PostgreSQL/Redis
vm.swappiness=10

# Tăng hàng đợi kết nối TCP đồng thời cho Nginx khi có lượng truy cập lớn
net.core.somaxconn=4096
net.ipv4.tcp_max_syn_backlog=4096
EOF

# Áp dụng cấu hình ngay lập tức
sudo sysctl --system

# Xác nhận giá trị đã áp dụng
sysctl vm.swappiness net.core.somaxconn
```

### 6.3. Kiểm tra phân bổ RAM thực tế của Docker containers
Trong `docker-compose.yml`, tổng giới hạn RAM (`mem_limit`) của toàn bộ 9 containers đã được tính toán an toàn ở mức **~3.67 GB** (chừa ~400 MB cho hệ điều hành + 2 GB Swap dự phòng):

| Container | `mem_limit` | Ghi chú tối ưu |
| :--- | :--- | :--- |
| `postgres` | `900m` | `shared_buffers=384MB`, `effective_cache_size=1GB`, `max_connections=60`, `work_mem=4MB` |
| `backend` | `700m` | Gunicorn `3 workers x 4 threads`, `CDN_HLS_SEGMENT_MODE=direct` |
| `frontend` | `600m` | `NODE_OPTIONS=--max-old-space-size=448` |
| `celery_worker` | `350m` | `--concurrency=1 --max-tasks-per-child=200` |
| `redis_core` | `320m` | `maxmemory 256mb` (`noeviction` + AOF) |
| `redis_cache` | `256m` | `maxmemory 192mb` (`allkeys-lru`) |
| `nginx_cdn` | `256m` | Edge proxy + Telemetry Shield (`2r/s`, drop `204`) |
| `celery_beat` | `160m` | Lịch trình đồng bộ tự động |
| `pgbouncer` | `128m` | `DEFAULT_POOL_SIZE=20` (khớp `max_connections=60`) |

Chạy lệnh sau trên VPS để theo dõi RAM/CPU thực tế của từng container:
```bash
# Xem nhanh 1 lần
docker stats --no-stream --format "table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}"

# Hoặc theo dõi thời gian thực (bấm Ctrl+C để thoát)
docker stats
```
