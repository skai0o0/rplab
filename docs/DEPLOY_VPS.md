# Deploy RP Lab V4 lên VPS Debian 12

Mô hình: một VPS Debian 12 chạy `web/v4_app.py` (FastAPI) ở `127.0.0.1:8800`, Cloudflare Tunnel đưa
`rplab.skai0o0.id.vn` về cổng đó. Không mở cổng web nào ra Internet; SSH đi qua Tailscale.

```
Trình duyệt ──HTTPS──> Cloudflare ──tunnel──> cloudflared (VPS) ──> 127.0.0.1:8800 (rplab.service)
```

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
useradd --system --create-home --home-dir /opt/rplab --shell /usr/sbin/nologin rplab
sudo -u rplab git clone https://github.com/skai0o0/rplab.git /opt/rplab
cd /opt/rplab
sudo -u rplab python3 -m venv .venv
sudo -u rplab .venv/bin/pip install -r requirements.txt
cd webapp && sudo -u rplab npm ci && sudo -u rplab npm run build && cd ..
```

`webapp/dist` không nằm trong git: **mỗi lần cập nhật đều phải build lại** (script ở mục 6 làm việc này).

## 3. Khóa API và dữ liệu

- Khóa của chủ server nằm trong `/opt/rplab/.env` (không commit):

  ```bash
  sudo -u rplab tee /opt/rplab/.env >/dev/null <<'EOF'
  OPENROUTER_API_KEY=sk-or-...
  GEMINI_API_KEY=...
  EOF
  chmod 600 /opt/rplab/.env
  ```

- Database nằm ở `/opt/rplab/data/rplab.db` (đổi được bằng biến `RPLAB_DB`). Muốn mang dữ liệu từ máy
  Windows lên: dừng server ở cả hai nơi rồi chép `data/rplab.db` sang, `chown rplab:rplab`.
- Bạn bè dùng khóa API riêng, lưu mã hóa trong vault của họ; vault của bạn bè không bao giờ đọc `.env`.

## 4. Tạo vault (một lần cho mỗi người)

```bash
cd /opt/rplab
sudo -u rplab .venv/bin/python web/v4_app.py vault create --name "Nem" --owner   # vault chủ
sudo -u rplab .venv/bin/python web/v4_app.py vault create --name "Tên bạn"         # mỗi người bạn
sudo -u rplab .venv/bin/python web/v4_app.py vault list
```

Khóa chỉ in **một lần**; quên thì `vault rekey <vault_id>`.

## 5. Chạy như dịch vụ

```bash
cp /opt/rplab/deploy/rplab.service /etc/systemd/system/rplab.service
systemctl daemon-reload
systemctl enable --now rplab
curl -s http://127.0.0.1:8800/v4/vault/status   # {"open": false} là chạy đúng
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

Trong trang tunnel, thêm Public Hostname `rplab.skai0o0.id.vn` → `http://127.0.0.1:8800`.
Server đã đọc IP thật từ header của Cloudflare và chỉ tin proxy header từ `127.0.0.1`.

## 6. Cập nhật lên commit mới nhất

```bash
bash /opt/rplab/deploy/update.sh
```

Script: `git pull --ff-only` → cài lại gói Python → `npm ci` + `npm run build` → restart dịch vụ → gọi thử
`/v4/vault/status`.

## 7. Kiểm tra sau khi deploy

1. Mở `https://rplab.skai0o0.id.vn`, nhập khóa vault.
2. Tab **Thế giới**: kiểm tra model. Nếu Decision hiện là `Microsoft-Decision` mà bạn chưa chọn, nghĩa là
   cài đặt nhóm của vault đó đang trống (vault không phải chủ có bộ cài đặt riêng).
3. Gửi một lượt, bật **Debug** (biểu tượng con bọ): dòng **Phân tích** phải là `logic_llm`. Nếu có dòng vàng
   "Logic không chạy…" hoặc "Logic đang tắt…", sửa cài đặt Logic (nhà cung cấp, model, khóa) rồi thử lại.

## Sự cố thường gặp

| Triệu chứng | Nguyên nhân / cách xử lý |
|---|---|
| Trang trắng hoặc 404 ở `/app/` | Chưa `npm run build` (thiếu `webapp/dist`). |
| `npm run build` báo lỗi phiên bản Node | Node < 20.19: cài Node 22 như mục 1. |
| `ModuleNotFoundError: fastapi` | Dịch vụ không chạy bằng `.venv/bin/python`; xem `ExecStart`. |
| Không vào được qua domain, nội bộ vẫn chạy | `systemctl status cloudflared`, kiểm tra Public Hostname. |
| SSH qua Tailscale bị timeout | `tailscale status` trên máy bạn; máy chủ phải đang online trong tailnet. |
