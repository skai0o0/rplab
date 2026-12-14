# Deploy RP Lab V4 lên VPS Debian 12

Mô hình: một VPS Debian 12 chạy `web/v4_app.py` (FastAPI) ở `127.0.0.1:7861`, Cloudflare Tunnel đưa
`rplab.skai0o0.id.vn` về cổng đó. Không mở cổng web nào ra Internet; SSH đi qua Tailscale
(`ssh root@vietrp-server`).

```
Trình duyệt ──HTTPS──> Cloudflare ──tunnel──> cloudflared-rplab.service ──> 127.0.0.1:7861 (rplab.service)
```

## Cập nhật hằng ngày (máy chủ đã cài sẵn)

```bash
ssh root@vietrp-server 'bash /opt/rplab/deploy/update.sh'
```

Script sao lưu `data/rplab.db` vào `/root/backups`, `git pull --ff-only`, cài gói Python vào `.venv-v4`,
`npm ci` + `npm run build`, khởi động lại `rplab.service` rồi gọi thử `/v4/vault/status` và `/app/`.
Phần dưới là cách dựng từ đầu trên một VPS trống.

### Hiện trạng `vietrp-server` (14/12/2026)

| Thành phần | Giá trị |
|---|---|
| Thư mục | `/opt/rplab` (clone `git@github.com:skai0o0/rplab.git`, chạy bằng root) |
| Python | 3.11, venv `/opt/rplab/.venv-v4` |
| Node | v25 qua nvm (`/root/.nvm`) |
| Dịch vụ | `rplab.service` (cổng 7861), `cloudflared-rplab.service` (token `/etc/cloudflared/rplab.token`) |
| Dữ liệu | `/opt/rplab/data/rplab.db`, khóa trong `/opt/rplab/.env` |

Máy này còn chạy nhiều dịch vụ khác (nginx, chronicle-engine, omniroute, rp-engine…): chỉ đụng tới
`rplab` và `cloudflared-rplab`.

## 1. Cài gói hệ thống (một lần)

```bash
apt update && apt install -y git python3 python3-venv python3-pip curl ca-certificates
# Vite 7 cần Node >= 20.19; Debian 12 chỉ có Node 18, nên lấy Node 22 từ NodeSource.
curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
apt install -y nodejs
node --version   # phải là v22.x
```

## 2. Lấy code và tạo môi trường (một lần)

```bash
git clone https://github.com/skai0o0/rplab.git /opt/rplab
cd /opt/rplab
python3 -m venv .venv-v4
.venv-v4/bin/pip install -r requirements.txt
cd webapp && npm ci && npm run build && cd ..
```

`webapp/dist` không nằm trong git: **mỗi lần cập nhật đều phải build lại** (script ở mục 6 làm việc này).

## 3. Khóa API và dữ liệu

- Khóa của chủ server nằm trong `/opt/rplab/.env` (không commit):

  ```bash
  tee /opt/rplab/.env >/dev/null <<'EOF'
  OPENROUTER_API_KEY=sk-or-...
  GEMINI_API_KEY=...
  EOF
  chmod 600 /opt/rplab/.env
  ```

- Database nằm ở `/opt/rplab/data/rplab.db` (đổi được bằng biến `RPLAB_DB`). Muốn mang dữ liệu từ máy
  Windows lên: dừng server ở cả hai nơi rồi chép `data/rplab.db` sang.
- Bạn bè dùng khóa API riêng, lưu mã hóa trong vault của họ; vault của bạn bè không bao giờ đọc `.env`.

## 4. Tạo vault (một lần cho mỗi người)

```bash
cd /opt/rplab
.venv-v4/bin/python web/v4_app.py vault create --name "Nem" --owner   # vault chủ
.venv-v4/bin/python web/v4_app.py vault create --name "Tên bạn"         # mỗi người bạn
.venv-v4/bin/python web/v4_app.py vault list
```

Khóa chỉ in **một lần**; quên thì `vault rekey <vault_id>`.

## 5. Chạy như dịch vụ

`deploy/rplab.service` là bản sao đúng unit đang chạy trên `vietrp-server`.

```bash
cp /opt/rplab/deploy/rplab.service /etc/systemd/system/rplab.service
systemctl daemon-reload
systemctl enable --now rplab
curl -s http://127.0.0.1:7861/v4/vault/status   # {"open": false} là chạy đúng
journalctl -u rplab -f                           # xem log
```

### Cloudflare Tunnel

```bash
curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o /usr/share/keyrings/cloudflare-main.gpg
echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared bookworm main" \
  > /etc/apt/sources.list.d/cloudflared.list
apt update && apt install -y cloudflared
cloudflared service install <TOKEN>   # token lấy ở Cloudflare Zero Trust > Networks > Tunnels
```

Trong trang tunnel, thêm Public Hostname `rplab.skai0o0.id.vn` → `http://127.0.0.1:7861`.
Server đã đọc IP thật từ header của Cloudflare và chỉ tin proxy header từ `127.0.0.1`.

## 6. Cập nhật lên commit mới nhất

```bash
bash /opt/rplab/deploy/update.sh
```

Đổi đường dẫn khi cần: `APP_DIR`, `VENV`, `PORT`, `BACKUP_DIR` (mặc định `/opt/rplab`, `.venv-v4`, `7861`,
`/root/backups`).

## 7. Kiểm tra sau khi deploy

1. Mở `https://rplab.skai0o0.id.vn`, nhập khóa vault.
2. Model đang dùng nằm trong bảng `settings` (scope `group` cho vault chủ, `vault:<id>:group` cho vault bạn bè).
   Logic có thể đi qua OpenRouter (DeepSeek) hoặc qua gateway riêng (`agy_byom`): khi đó nó **không** hiện
   trong log OpenRouter, xem bằng Debug.
3. Gửi một lượt, bật **Debug** (biểu tượng con bọ): dòng **Phân tích** phải là `logic_llm`. Nếu có dòng vàng
   "Logic không chạy…" hoặc "Logic đang tắt…", sửa cài đặt Logic (nhà cung cấp, model, khóa) rồi thử lại.

## Sự cố thường gặp

| Triệu chứng | Nguyên nhân / cách xử lý |
|---|---|
| Trang trắng hoặc 404 ở `/app/` | Chưa `npm run build` (thiếu `webapp/dist`). |
| `npm run build` báo lỗi phiên bản Node | Node < 20.19: cài Node 22 như mục 1. |
| `ModuleNotFoundError: fastapi` | Dịch vụ không chạy bằng `.venv-v4/bin/python`; xem `ExecStart`. |
| Không vào được qua domain, nội bộ vẫn chạy | `systemctl status cloudflared`, kiểm tra Public Hostname. |
| SSH qua Tailscale bị timeout | `tailscale status` trên máy bạn; máy chủ phải đang online trong tailnet. |
