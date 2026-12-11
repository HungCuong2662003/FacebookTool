# FacebookTool

Source FacebookTool và Portable Account Browser (PAB). Giữ hai thư mục cạnh nhau vì FacebookTool và script build tham chiếu PAB cùng cấp.

- [FacebookTool source và hướng dẫn](FacebookTool/README.md)
- [Portable Account Browser source và hướng dẫn](PortableAccountBrowser-main/README.md)
- [FaceAutoVN: repo riêng](https://github.com/HungCuong2662003/FaceAutoVN)

## Chạy source trên Windows

1. Theo hướng dẫn PAB, chạy `PortableAccountBrowser-main/setup_dev.bat`, sau đó `run_dev.bat` để tạo profile và đăng nhập trên máy dùng.
2. Đóng cửa sổ profile trước khi FacebookTool sử dụng profile đó.
3. Chạy `FacebookTool/setup.bat`, sau đó `run.bat`.

Không kèm profile, cookie, dữ liệu tài khoản, dữ liệu crawl, lịch sử chạy, môi trường Python hoặc Chromium runtime. Bộ ZIP chạy sẵn phát hành qua GitHub Releases sau khi kiểm tra dữ liệu riêng.

Giữ LICENSE và thông báo bản quyền của từng dự án; xem [PAB LICENSE](PortableAccountBrowser-main/LICENSE), [THIRD_PARTY_NOTICES](PortableAccountBrowser-main/THIRD_PARTY_NOTICES.md) và [source notes](FacebookTool/sources/README.md).
