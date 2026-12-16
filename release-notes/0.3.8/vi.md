### Đã thêm

- Thông báo cập nhật hiển thị ghi chú của nó bằng ngôn ngữ của giao diện.
- Đổi âm thanh giờ có mọi nhạc cụ: track có cao độ có thể dùng bất kỳ nhạc cụ có cao độ nào, xếp theo họ, còn bộ gõ không có cao độ chỉ có các bộ trống.
- Sắp tới có một điều khiển duy nhất trên thanh của trình xem, Không báo trước, Hiện dần hoặc Vòng, với khoảng gợi ý chỉnh được từ 0,25 đến 2 giây (mặc định 0,5 giây), quyết định tín hiệu hiện trước một nốt bao lâu.

### Đã thay đổi

- Bản cập nhật engine AI cho biết nó đang làm gì ở mỗi bước, với thanh bước chuyển động, tiến độ thật, thời gian đã trôi qua và một dòng bằng lời đơn giản cho mỗi giai đoạn.
- Tín hiệu của Sắp tới là các vòng ngắn, sắc nét, chỉ khép lại trên cú gõ kế tiếp, và chỉ xuất hiện trên hình vẽ của nhạc cụ (phím, bộ trống, dây và kèn); các chế độ xem cuộn và nốt rơi không còn thay đổi theo chúng.
- Hai bước phổ đồ được gọi là "bản phối đầy đủ" và "track đã tách", và bước sau đếm số track đã xong.

### Đã sửa

- Mỗi track cuối cùng nhận phổ đồ sau các lần tách tinh và sau khi tách thủ công, và đến lúc đó bước này hiển thị là chưa xong.
- "trên CPU (chậm hơn)" chỉ hiện khi một bước dành cho card đồ họa chạy trên bộ xử lý; các bước vốn được thiết kế chạy trên bộ xử lý chỉ ghi "trên CPU".
- Bật tắt Sắp tới hoặc nhấn S hay M trong trình xem trống không còn bị treo, và trình xem không còn nhảy.
- Việc kiểm tra engine dừng các tiến trình nó đã khởi chạy khi hết thời gian, và card đồ họa không qua được kiểm tra sẽ được báo trước khi bản cập nhật chuyển sang bộ xử lý.
