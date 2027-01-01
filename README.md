# GenWay Video

Trang web nhỏ chạy trên máy bạn để tạo video bằng [GenWay](https://genway.io) API:

- nhập prompt, tải ảnh tham chiếu (chọn file, kéo thả hoặc dán), chọn model / độ dài / khung hình, thấy giá trước khi bấm;
- theo dõi tiến độ từng video đang tạo;
- xem, tải về mọi video của tài khoản GenWay, kể cả video tạo trên trang GenWay.

## Chạy

Cần [uv](https://docs.astral.sh/uv/). Không cần Node, không cần build.

```bash
./run.sh              # http://localhost:8770
PORT=9000 ./run.sh    # cổng khác
```

Lần đầu mở trang, dán API key lấy ở https://console.genway.io/api. Key lưu ở `data/key.json` (không vào git).
Cũng có thể đặt biến môi trường `GENWAY_API_KEY`; khi đó biến này được dùng thay cho key đã lưu.

App chỉ nghe ở máy này (127.0.0.1) và không có đăng nhập: đừng mở ra mạng ngoài, ai vào được cũng tiêu được credit.

## Dùng

- **Ảnh tham chiếu**: bấm vào ảnh để chèn `@Image1`, `@Image2`… vào prompt. Xóa một ảnh thì số trong prompt tự sửa theo.
- **Đang tạo**: cập nhật mỗi 4 giây. Đóng trang video vẫn tạo tiếp trên GenWay, mở lại là thấy.
- **Mất kết nối lúc gửi**: bấm Tạo video lần nữa, giữ nguyên nội dung. App gửi lại cùng mã nên không bị trừ credit hai lần
  (GenWay nhớ mã trong 24 giờ).
- **Dùng lại prompt**: đưa prompt, ảnh và tùy chọn của video cũ vào form.

## Code

| File | Việc |
|---|---|
| `genway.py` | gọi GenWay API, lưu key, dịch mã lỗi sang tiếng Việt |
| `server.py` | FastAPI: `/api/*` + phục vụ `static/` |
| `static/` | giao diện (HTML, CSS, JavaScript thuần) |
| `tests/` | `uv run pytest`: dùng GenWay giả, không tốn credit (cần ffmpeg) |

Không có cơ sở dữ liệu: danh sách và tiến độ luôn lấy từ GenWay.
