# FacebookTool

Tool Windows cho Facebook group, dùng profile đã đăng nhập trong Portable Account Browser. Tool không đọc/export cookie; mở trực tiếp Chromium profile để giữ session.

## Cài đặt

Bản gửi sang máy khác: dùng `FacebookSuite_Windows_x64.zip` trong `release`. Giải nén toàn bộ, chạy `CHAY_TOOL.bat`; không cần cài Python. Windows 10/11 x64. Bấm `Mở PAB / đăng nhập`, tạo profile Facebook và đăng nhập trên máy nhận, đóng profile rồi bấm `Tải lại tài khoản`.

Build lại bộ portable từ source trên máy dev:

```powershell
.\build_portable.bat
```

Build chứa FacebookTool.exe, PortableAccountBrowser.exe, Python/Playwright runtime và Chromium. Không kèm profile, cookie, dữ liệu crawl hoặc journal của máy build. Dữ liệu mới lưu cạnh executable. Giữ hai thư mục ứng dụng cạnh nhau.

Hướng dẫn dưới dành cho chạy source.

```powershell
cd D:\ZaloCRM-main\FacebookTool
.\setup.bat
```

Đóng profile Facebook trong Portable Account Browser trước khi chạy tool. Không chạy hai Chromium trên cùng profile.

## Chạy

```powershell
.\run.bat
```

Chọn thư mục `D:\ZaloCRM-main\PortableAccountBrowser-main`, chọn `fb1` hoặc `fb2`, nhập URL dạng `https://www.facebook.com/groups/<ID>/members/`, nhập số member cần lấy.

Tool crawl dữ liệu hiển thị cho tài khoản, loại trùng, lưu JSON/CSV/XLSX trong `data/runs`. Excel giữ UID dạng chữ. Mỗi nick có danh sách tick riêng, khoảng gửi riêng (1–100) và bật/tắt riêng trong bảng chiến dịch. Tick tự lưu theo nick; đổi nick rồi chọn danh sách khác.

Nút `Kiểm tra bạn bè` chỉ đọc trạng thái theo giao diện Facebook và ghi riêng vào cột quan hệ: `Đã là bạn`, `Đang chờ`, `Chưa là bạn`, `Chưa xác định`. Trạng thái này không tự gửi lời mời.

Nút kết bạn nhận cả tên truy cập như `Kết bạn với <Tên>`. Nếu trang không có nút hoặc không xác định duy nhất nút, lượt gửi bỏ qua người đó và tiếp tục; cột quan hệ ghi `Không có nút kết bạn` hoặc `Chưa xác định`. Trường hợp chưa bấm gửi không bị ghi thành lời mời thất bại. Checkpoint, giới hạn Facebook và lỗi sau khi bấm gửi vẫn dừng lượt.

Nhận diện chỉ dùng hàng nút trang cá nhân cạnh `Xem đề xuất`, bỏ qua nút kết bạn trong danh sách người gợi ý. Nút `Hủy lời mời <Tên>` xác nhận đang chờ. `Kiểm tra bạn bè` cập nhật lịch sử `unknown/submitting` thành `pending/already_friend` khi thấy trạng thái rõ ràng; không tự gửi lại.

Thanh `Cửa sổ trình duyệt` phía trên các tab: nhập rộng/cao theo pixel, tick `Tự xếp cạnh nhau`, bấm `Lưu kích thước`. Cấu hình lưu trong `data/browser.json`, áp dụng cho browser do tool mở. Khi chạy song song, cửa sổ tự thu nhỏ vừa vùng màn hình chính và giữ vị trí theo từng slot. Màn hình không đủ chỗ thì giảm `Mở cùng lúc` hoặc tắt tự xếp. Cửa sổ từng phóng to được đưa về kích thước cấu hình.

`Nghỉ giữa các đích` phía trên các tab: nhập từ–đến theo giây (1–3600), mặc định 30–60. Mỗi nick chọn thời gian ngẫu nhiên sau mỗi đích, không nghỉ trước đích đầu tiên; nick song song có thời gian nghỉ độc lập. Cấu hình lưu cùng `data/browser.json`, áp dụng cả danh sách riêng, chia người chung và gửi nhanh. Bấm Dừng sẽ ngắt thời gian nghỉ trong tối đa một giây.

Tab `4. Lịch sử kết bạn` ghi rõ nick gửi, người nhận, UID, kết quả và quan hệ gần nhất; có lọc theo nick và xem chi tiết lỗi. Lịch sử cập nhật khi đang chạy. `Đã gửi` là kết quả tool đã xác nhận; `Đang chờ` là lời mời thấy trên Facebook; `Chưa xác định` giữ khỏi việc tự gửi lại. Thời gian cột lịch sử là lần cập nhật quan hệ (UTC), không phải thời điểm gửi ban đầu nếu đã kiểm tra lại.

Trước mỗi lần bấm gửi, tool đóng cửa sổ chat che nút, cuộn nút vào giữa màn hình và kiểm tra khả năng bấm. Nếu vẫn bị che, ghi `Nút bị che · chưa gửi`, bỏ qua và tiếp tục; không ép bấm xuyên lớp che. Lỗi sau bước gửi vẫn dừng để tránh trùng. Thông báo lỗi dài được rút gọn trên giao diện, bản đầy đủ lưu trong `data/last-error.txt`.

`Preview + chạy nick đã bật` bốc số lượng ngẫu nhiên trong khoảng từng nick, hiển thị đúng đích sẽ chạy, rồi chờ xác nhận. Sau xác nhận, tool chạy tuần tự từng nick; đóng toàn bộ profile trong PAB trước khi chạy. Kết quả `unknown` bị khóa khỏi lần chạy tự động tiếp theo để tránh gửi trùng.

Giao diện chia tab `Dữ liệu crawl`, `Auto kết bạn`, `Tương tác`. Bảng dữ liệu có phân trang 50/100/200 người. Ô `Chọn tất cả nhóm đang lọc · mọi trang` chỉ tick User khớp bộ lọc, qua tất cả trang. Bỏ chọn cũng chỉ bỏ nhóm đang lọc. Tick lưu riêng từng nick; đổi bộ lọc không xóa tick cũ. Bộ đếm ghi tổng dữ liệu, số đang lọc, số tick trong nhóm và số tick ẩn. Người tick bị ẩn không vào lượt gửi hoặc kiểm tra từ bảng dữ liệu.

Mặc định `Có thể gửi · chưa nick nào xử lý`: loại người có lần xử lý, bằng chứng gửi hoặc quan hệ đang chờ/đã là bạn ở bất kỳ nick nào. Đây là lựa chọn để gửi người mới bằng nhiều nick, chống trùng cả giữa các phiên. Dữ liệu tick cũ chỉ là lựa chọn đã lưu, không được coi là đã gửi. Trạng thái chưa bấm gửi như nút bị che/không có nút không khóa người khỏi lần sau.

`Chưa xử lý · nick hiện tại` chỉ loại lịch sử của nick hiện tại. Dùng gửi nhanh hoặc danh sách riêng với chế độ này có thể gửi tới người từng được nick khác xử lý; cột `Nick đã xử lý` cho thấy lịch sử đó. Chế độ chia người chung luôn loại người đã xử lý ở bất kỳ nick nào, dù đang chọn bộ lọc nào.

Các bộ lọc `Tool đã gửi`, `Đang chờ`, `Đã là bạn`, `Gửi chưa rõ` áp dụng cho nick hiện tại. `Đã xử lý · nick khác` hiện người có lịch sử ở nick khác, có thể đồng thời có lịch sử nick hiện tại. `Tất cả dữ liệu` dùng xem đầy đủ User/Page. Cột quan hệ và xử lý ghi riêng nick hiện tại; cột nick đã xử lý ghi các nick liên quan. Đúp dòng xem bằng chứng gửi, quan hệ và thời điểm kiểm tra từng nick. Không có bằng chứng gửi thì không ghi thành tool đã gửi; dữ liệu cũ thiếu thời điểm gửi không tạo thời gian giả.

Ví dụ nick A đã gửi cho X, nick B chưa gửi: lọc `Có thể gửi · chưa nick nào xử lý` ẩn X ở cả A/B; chọn nick A rồi lọc Tool đã gửi thấy X cùng tên A; chọn B rồi lọc `Chưa gửi bởi nick này · nick khác có thể đã xử lý` thấy X và lịch sử A. Muốn cập nhật lời mời của A thì chọn A, lọc Đang chờ, chọn dòng và bấm Kiểm tra bạn bè. Nút này chỉ đọc Facebook, không gửi lại.

Gửi nhiều nick: chọn nick giữ pool tick ở thanh trên, lọc `Có thể gửi · chưa nick nào xử lý`, chọn người hoặc tick tất cả nhóm; sang Auto kết bạn, tick nick chạy, nhập số nick/lượt, số mở cùng lúc và khoảng số người mỗi nick; xem phân công rồi xác nhận. Mỗi UID phân một nick. Danh sách riêng đã bật dùng tick đã lưu từng nick, áp dụng bộ lọc riêng từng nick; với `Có thể gửi · chưa nick nào xử lý` cũng loại trùng giữa các danh sách trong lượt. Gửi nhanh dùng tick trong nhóm lọc của nick hiện tại. Mọi chế độ vẫn kiểm tra lịch sử trước khi gửi; gửi chưa rõ không tự gửi lại.

Chế độ `Phân bổ pool tick` dùng khi muốn lấy một pool người đã crawl rồi chia tự động cho nhiều nick. Bấm ô `Chọn chạy` từng nick hoặc `Chọn tất cả nick`, không cần Ctrl/Shift. Có `Bỏ chọn tất cả nick` và bộ đếm. Lựa chọn nick được giữ khi tick người/lưu cấu hình. Nhập `Nick/phiên`, `Mở cùng lúc` và khoảng số lượng mỗi nick, rồi bấm `Xem phân công người cho nick`. `Nick/phiên` giới hạn số nick được phân trong lượt; `Mở cùng lúc = 1` chạy tuần tự và giảm RAM. Mỗi UID chỉ được phân cho một nick trong phiên; UID có lịch sử xử lý ở bất kỳ nick nào bị loại. Nick chạy xong sẽ đóng profile trước khi hàng đợi lấy nick tiếp theo.

Cột `Bật danh sách riêng` dùng cho chế độ chạy đích đã lưu riêng theo nick. Cột `Chọn chạy` dùng cho chế độ chia pool chung. Nút `Cấu hình nick ở dòng chọn` đổi nick hiện tại để xem và sửa danh sách riêng.

Phân công sau xác nhận lưu thành JSON trong `data/plans`; lịch sử chạy nằm trong `data/actions.sqlite3`. Chế độ pool giữ cấu hình tick thủ công theo nick. Preview chỉ lấy đích theo khoảng số lượng của mỗi nick; người chưa được phân vẫn có thể chọn cho phiên sau.

Giới hạn 100 người/nick/lượt, nghỉ 30 giây giữa thao tác, ghi journal chống gửi trùng, dừng khi Facebook báo checkpoint/giới hạn hoặc kết quả gửi không xác định.

`Crawl` và mở danh sách không tự gửi gì. Nút `Xem trước và xác nhận gửi` mới tạo thao tác gửi sau hộp xác nhận. Bài viết hỗ trợ `like` hoặc `comment` với confirmation riêng.

## Kiểm tra

Lỗi mạng `ERR_NAME_NOT_RESOLVED`, `ERR_NETWORK_CHANGED`, `ERR_CONNECTION_RESET` khi mở trang được thử lại tối đa 3 lần, nghỉ 2 rồi 4 giây. Áp dụng chung cho crawl, kiểm tra quan hệ, mở trang kết bạn và tương tác. Chỉ thử lại bước đọc trang trước thao tác; không bấm gửi, thích hoặc bình luận lần hai. Hết 3 lần vẫn lỗi thì lưu lỗi nick và tiếp tục nick khác. Checkpoint, giới hạn Facebook và lỗi chứng chỉ không được tự thử lại. Kiểm tra mạng thất bại giữ nguyên quan hệ và thời điểm đã xác minh trước đó.

Tab `5. Theo dõi nick`: tick nick hoặc `Chọn tất cả nick`, bấm `Kiểm tra lại lời mời · nick đã tick`. Chỉ đọc trang Facebook, không gửi lời mời; chạy tuần tự để giảm RAM, tối đa 100 người/nick/lượt, ưu tiên người lâu chưa kiểm tra. Bấm lại để kiểm tra các đợt tiếp theo.

Thống kê lấy toàn bộ DB, không bị giới hạn bởi 1.000 dòng lịch sử. `Đã gửi` đếm người nhận có bằng chứng lời mời của tool đã được xác nhận, kể cả lời mời không rõ kết quả lúc gửi nhưng sau đó xác minh đang chờ. `Đã thành bạn` chỉ đếm người trong số này đang được xác minh là bạn bè; bạn bè có sẵn hoặc lời mời có sẵn không cộng. Bản cũ không lưu thời điểm gửi nên không tạo thời gian gửi giả khi chuyển dữ liệu.

`Đang chờ`, `Đã thành bạn`, `Không còn lời mời`, `Gửi · chưa rõ quan hệ` chia trạng thái gần nhất của số đã gửi. Các số này phản ánh lần kiểm tra gần nhất, không phải dữ liệu Facebook thời gian thực. `Không còn lời mời` chỉ có nghĩa thấy nút Kết bạn, không suy đoán người nhận từ chối. `Gửi chưa xác định` là đích từng bấm gửi nhưng chưa xác minh được; không tự gửi lại. Không coi kiểm tra bị lỗi hoặc thiếu nút là được chấp nhận.

Lỗi khi chạy không bật hộp thoại chặn app. Nick gặp checkpoint, giới hạn hoặc lỗi gửi sẽ dừng riêng; nick khác và hàng đợi tiếp tục. Lỗi ghi đầy đủ theo nick trong `data/actions.sqlite3`, xem bằng `Chi tiết / lỗi nick`; nhật ký chạy lưu `data/run.log`. `Lỗi nick (lần)` đếm sự kiện lỗi đã ghi từ bản cập nhật này, không phải số lời mời thất bại hay tổng lỗi của các phiên cũ. Nếu DB không ghi được, dừng toàn bộ để không mất journal chống gửi trùng. Nút Dừng của người dùng vẫn dừng toàn bộ lượt.

PAB và FacebookTool ưu tiên Google Chrome cài trên máy, giữ profile riêng trong PAB; không dùng profile Chrome cá nhân. Nếu chưa cài Chrome, dùng Chromium portable kèm bộ tool. Đây là thay đổi tương thích trình duyệt, chưa xác nhận giải quyết vòng lặp 2FA; cần đăng nhập thử trên profile riêng.

```powershell
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe app.py --diagnose
.\.venv\Scripts\python.exe test_facebook_crawler.py
```

Source tham khảo MIT giữ tại `sources/member-scraper`. Source friend-request cũ chỉ để đối chiếu, không dùng cookie exporter, stealth flag hoặc proxy né checkpoint.
