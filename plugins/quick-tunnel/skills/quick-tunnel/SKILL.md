---
name: quick-tunnel
description: >-
  Expose any local localhost port publicly via Cloudflare Tunnel with automatic
  subdomain inference, multi-domain selection, persistent last-used domain memory,
  and active tunnel lifecycle management (list, stop, restart, logs).
  Use when the user asks to open/expose a localhost port publicly, create a tunnel,
  share a local dev server, list active tunnels, stop one or all tunnels, check tunnel
  logs, or switch domains ("mở public qua tunnel", "bật tunnel", "public localhost",
  "share port", "list tunnel", "xem tunnel đang bật", "tắt tunnel", "tắt 1 tunnel",
  "đổi domain tunnel", "restart tunnel", "log tunnel").
---

# Quick Tunnel

Bật nhanh public URL cho bất kỳ cổng `localhost` nào bằng `cloudflared`, tự động phân tích tên subdomain, gắn lên domain mong muốn, nhớ domain đã chọn gần nhất cho các lần sau và không bao giờ ghi đè `~/.cloudflared/config.yml` sẵn có của người dùng.

Helper script: [tunnel_ctl.py](./scripts/tunnel_ctl.py) (gọi bằng `python3 <SKILL_DIR>/scripts/tunnel_ctl.py ...`, trong đó `<SKILL_DIR>` là thư mục chứa file `SKILL.md` này).
State file: `~/.config/quick-tunnel/state.json` (lưu `domains`, `last_domain`, `domain_certs`, và các route/daemon đang chạy).

---

## Quy trình chuẩn khi người dùng yêu cầu mở tunnel

### Bước 1: Khảo sát ngữ cảnh (`discover`)
Chạy lệnh sau với `--cwd` là thư mục workspace hiện tại (nếu có) và `--port` nếu người dùng đã nêu cổng:

```bash
python3 <SKILL_DIR>/scripts/tunnel_ctl.py discover --cwd "<WORKSPACE_OR_CWD>" [--port <PORT>]
```

Kết quả JSON trả về:
- `domains`: danh sách domain khả dụng (quét từ `state.json`, `~/.cloudflared/config.yml`, `~/.cloudflared/cert-*.pem`, và Cloudflare API nếu có `CLOUDFLARE_API_TOKEN`).
- `last_domain`: domain người dùng chọn gần nhất.
- `need_domain_choice`: `true` nếu có nhiều hơn 1 domain và chưa có `last_domain`.
- `suggested_subdomain` & `subdomain_reason`: tên subdomain suy luận tự động từ `package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`, tên thư mục dự án, hoặc `app-<port>`.
- `listening_ports`: danh sách các cổng localhost đang mở.

### Bước 2: Xác định Port, Subdomain và Domain

1. **Port**:
   - Nếu người dùng đã nêu cổng (ví dụ `3000`, `localhost:5173`) -> dùng ngay cổng đó.
   - Nếu chưa nêu cổng: kiểm tra `listening_ports`. Nếu có đúng 1 dev server rõ ràng -> dùng luôn; nếu có nhiều cổng dev -> hỏi người dùng chọn cổng (dùng công cụ hỏi lựa chọn nếu agent hỗ trợ, hoặc liệt kê trực tiếp).

2. **Subdomain**:
   - Nếu người dùng nêu rõ subdomain (ví dụ "lên `demo`", "subdomain `api-v2`") -> dùng tên đó.
   - Nếu không nêu -> dùng `suggested_subdomain` (hoặc tinh chỉnh ngắn gọn, rõ nghĩa từ ngữ cảnh cuộc trò chuyện nếu dự án đang làm có tên cụ thể, đảm bảo chuẩn DNS slug `a-z0-9-`).

3. **Domain (Quy tắc chọn & ghi nhớ)**:
   - **Người dùng nêu rõ domain** trong yêu cầu -> dùng domain đó (`--domain <domain>`). Script sẽ tự động lưu lại làm `last_domain`.
   - **Người dùng yêu cầu đổi domain** ("đổi domain", "chọn domain khác") -> hiển thị danh sách `domains` cho người dùng chọn (cộng thêm tùy chọn link tạm `trycloudflare.com` nếu cần).
   - **Người dùng không nói gì về domain**:
     - Nếu `last_domain` đã có giá trị -> **dùng tiếp `last_domain` ngay**, không hỏi lại.
     - Nếu `last_domain` chưa có và `domains` có đúng 1 domain -> dùng luôn domain đó (tự lưu thành `last_domain`).
     - Nếu `last_domain` chưa có và `domains` có **nhiều hơn 1 domain** (`need_domain_choice: true`) -> **bắt buộc hiển thị danh sách các domain để người dùng chọn** (dùng công cụ hỏi lựa chọn nếu có, hoặc liệt kê trực tiếp), rồi truyền `--domain <chosen>` để lưu lại cho các lần sau.
     - Nếu `domains` rỗng -> hỏi người dùng nhập domain (để thêm bằng `domains add`) hoặc dùng chế độ `--quick` (`*.trycloudflare.com`).

### Bước 3: Bật tunnel (`start`)

```bash
python3 <SKILL_DIR>/scripts/tunnel_ctl.py start \
  --port <PORT> \
  --subdomain <SUBDOMAIN> \
  [--domain <DOMAIN>] \
  [--protocol http|https] \
  [--cwd "<WORKSPACE_OR_CWD>"]
```

Hoặc chế độ tạm không cần domain:
```bash
python3 <SKILL_DIR>/scripts/tunnel_ctl.py start --port <PORT> --quick
```

Script sẽ tự động:
1. Kiểm tra/tạo Named Tunnel riêng (`quick-tunnel`) mà không đụng vào các tunnel hiện có của người dùng.
2. Chạy `cloudflared tunnel route dns --overwrite-dns` để gắn CNAME `<subdomain>.<domain>`.
3. Ghi file config riêng tại `~/.config/quick-tunnel/configs/` (hỗ trợ mở đồng thời nhiều localhost lên nhiều subdomain cùng lúc).
4. Khởi chạy `cloudflared` ở chế độ daemon nền và xác nhận kết nối thành công.

### Bước 4: Phản hồi cho người dùng
Trả về ngắn gọn, rõ ràng:
- **Public URL**: `https://<subdomain>.<domain>` (clickable link)
- **Local target**: `http://localhost:<port>`
- **Domain đang dùng**: `<domain>` (ghi chú ngắn rằng đã lưu làm mặc định cho lần sau, có thể nói "đổi domain" bất cứ lúc nào)
- Cách tắt nhanh khi dùng xong (nói "tắt tunnel" hoặc "tắt tunnel port `<port>`").

---

## Quản lý các tunnel đang bật

### 1. Liệt kê các tunnel đang bật (`list`)
Khi người dùng hỏi "list tunnel", "xem các tunnel đang chạy", "tunnel nào đang bật":
```bash
python3 <SKILL_DIR>/scripts/tunnel_ctl.py list
```
(Hoặc thêm `--table` để in dạng bảng text).

Kết quả trả về **2 nhóm rõ ràng**:
- `managed_tunnels`: các tunnel do `quick-tunnel` quản lý (gồm URL, local port, loại `named`/`quick`, PID, uptime).
- `external_tunnels`: các tiến trình `cloudflared tunnel` khác đang chạy trên máy bên ngoài skill (gồm PID, uptime, câu lệnh chạy).

Trình bày lại cho người dùng dưới dạng bảng Markdown gọn gàng (URL, Local, PID, Uptime, Nguồn) kèm domain mặc định hiện tại (`last_domain`).

### 2. Tắt 1 tunnel hoặc tắt toàn bộ (`stop`)
- **Nếu người dùng nêu rõ mục tiêu** (theo port, subdomain, URL hoặc PID):
  ```bash
  python3 <SKILL_DIR>/scripts/tunnel_ctl.py stop --port <PORT>
  python3 <SKILL_DIR>/scripts/tunnel_ctl.py stop --subdomain <SUBDOMAIN_OR_FQDN>
  python3 <SKILL_DIR>/scripts/tunnel_ctl.py stop --url "<PUBLIC_URL>"
  python3 <SKILL_DIR>/scripts/tunnel_ctl.py stop --pid <PID>
  ```
- **Nếu người dùng chỉ nói chung chung "tắt tunnel" / "tắt 1 tunnel" mà không nói rõ cái nào**:
  1. Chạy `list` trước.
  2. Nếu chỉ có đúng **1 tunnel do skill quản lý** -> tắt ngay tunnel đó và báo kết quả.
  3. Nếu có **nhiều hơn 1 tunnel đang bật** -> hiển thị danh sách (URL, port, PID, nguồn) cho người dùng chọn cái muốn tắt (hoặc chọn tắt tất cả), rồi mới chạy `stop`.
  4. **An toàn với tunnel bên ngoài**: `stop --all` chỉ tắt các tunnel do `quick-tunnel` quản lý, không tắt `external_tunnels`. Chỉ tắt tunnel bên ngoài bằng `--pid <PID>` khi người dùng xác nhận chọn đúng PID đó.
- **Tắt toàn bộ tunnel do skill quản lý**:
  ```bash
  python3 <SKILL_DIR>/scripts/tunnel_ctl.py stop --all
  ```

### 3. Xem log & Khởi động lại (`logs`, `restart`)
- **Xem log gần nhất** (hữu ích khi lỗi 502, lỗi DNS hoặc mất kết nối):
  ```bash
  python3 <SKILL_DIR>/scripts/tunnel_ctl.py logs [--port <PORT>] [--tunnel <NAME>] [--lines 40]
  ```
- **Khởi động lại daemon tunnel** (sau khi máy sleep hoặc đổi mạng):
  ```bash
  python3 <SKILL_DIR>/scripts/tunnel_ctl.py restart [--tunnel <NAME>]
  ```

### 4. Quản lý danh sách domain (`domains`)
```bash
python3 <SKILL_DIR>/scripts/tunnel_ctl.py domains list
python3 <SKILL_DIR>/scripts/tunnel_ctl.py domains add <domain> [--cert ~/.cloudflared/cert-<domain>.pem] [--select]
python3 <SKILL_DIR>/scripts/tunnel_ctl.py domains select <domain>
python3 <SKILL_DIR>/scripts/tunnel_ctl.py domains remove <domain>
```

## Lưu ý nhiều domain với Cloudflare `cert.pem`
Mỗi file `cert.pem` do `cloudflared tunnel login` tạo ra chỉ có quyền DNS cho **1 zone (1 domain)** được chọn lúc đăng nhập.
Nếu người dùng muốn dùng nhiều domain Cloudflare khác nhau:
1. Chạy `cloudflared tunnel login`, chọn domain mới, sau đó lưu/đổi tên `~/.cloudflared/cert.pem` thành `~/.cloudflared/cert-<domain>.pem` (hoặc truyền `--cert <path>` khi `domains add`).
2. Script sẽ tự động nhận diện `cert-<domain>.pem` và gắn `--origincert` tương ứng cho từng domain.
3. Nếu lỗi `route dns` báo không có quyền zone cho domain mới, hướng dẫn người dùng đăng nhập lấy cert cho domain đó hoặc dùng `--quick` tạm thời.
