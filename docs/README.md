# Tài Liệu Kỹ Thuật Hệ Thống

Thư mục này gom các tài liệu thiết kế kỹ thuật, đánh giá mô hình và vận hành hệ thống dự báo nhu cầu - tối ưu danh mục sản phẩm.

## Thứ tự đọc đề xuất

1. [Chiến lược dữ liệu](data_strategy.md)
2. [Thiết kế hệ thống](system_design.md)
3. [Đánh giá mô hình](model_evaluation.md)
4. [Dashboard data dictionary](dashboard_data_dictionary.md)
5. [Market Forecasting](market_forecasting.md)

## Vai trò từng tài liệu

| File | Nội dung chính |
| --- | --- |
| `data_strategy.md` | Vai trò của dữ liệu Olist đối với kiểm định mô hình forecasting. |
| `system_design.md` | Kiến trúc pipeline, module code, luồng dữ liệu, output và giới hạn hệ thống. |
| `model_evaluation.md` | Cách benchmark mô hình, metrics, kết quả category-level và diễn giải SKU-level. |
| `dashboard_data_dictionary.md` | Từ điển dữ liệu cho các file raw, processed, outputs và dashboard-ready. |
| `market_forecasting.md` | Luồng snapshot, demand proxy, forecast 7/30/90 ngày và evaluation độc lập với Olist. |

## Nguyên tắc thiết kế & vận hành

- Olist là nguồn dữ liệu chính để đánh giá forecasting vì có lịch sử đơn hàng theo thời gian.
- Market Forecasting tích lũy snapshot công khai tại Việt Nam trong kho riêng; không trộn vào Olist training hoặc backtest.
- Forecast thị trường là demand proxy; cần nhiều lần crawl để có đánh giá walk-forward.
- Category-level forecast dùng để kiểm định độ chính xác tổng thể mô hình vì chuỗi dữ liệu ổn định hơn.
- SKU-level forecast dùng chủ yếu cho ranking, portfolio scoring và chính sách tồn kho vì nhu cầu SKU trong e-commerce thường thưa và gián đoạn.
