# Load Balancing Demo - Hướng dẫn chi tiết

## 📋 Tổng quan

Demo này minh họa tính năng **Load Balancing tự động** trong hệ thống SDN WiFi Controller, thực hiện tự động cân bằng tải giữa các Access Point khi có AP bị quá tải.

## 🎯 Kịch bản Demo

### Trạng thái ban đầu
```
AP1 (30,40,0): H1, H2, H3     (3 clients)
AP2 (60,40,0): H4, H5, H6     (3 clients)
AP3 (90,40,0): H7, H8, H9     (3 clients)
```

### Bước 1: Di chuyển H3 và H8 vào vùng phủ AP2
- **H3**: `(40,50,0)` → `(55,45,0)` - Vào vùng overlap AP1-AP2
- **H8**: `(90,55,0)` → `(65,45,0)` - Vào vùng overlap AP2-AP3

**Tại sao chọn H3 và H8?**
- H3 ban đầu ở AP1, di chuyển đến vị trí gần AP2 hơn
- H8 ban đầu ở AP3, di chuyển đến vị trí gần AP2 hơn
- Cả 2 đều có RSSI tốt với AP2 sau khi di chuyển

### Bước 2: AP2 bị quá tải
Sau khi H3 và H8 kết nối vào AP2:
```
AP2: H3, H4, H5, H6, H8  (5 clients > 4 MAX) ⚠️ OVERLOADED!
```

### Bước 3: Load Balancing tự động
Controller phát hiện AP2 quá tải và thực hiện:

**Cơ chế offload:**
1. Sắp xếp clients theo RSSI (yếu nhất được xử lý trước)
2. Tìm clients trong vùng overlap (có thể kết nối AP khác)
3. Offload clients đến AP có load thấp nhất

**Kết quả:**
- **H4** (vùng overlap AP1-AP2) → Offload về **AP1**
- **H6** (vùng overlap AP2-AP3) → Offload sang **AP3**

### Kết quả cuối cùng ✅
```
AP1: H1, H2, H4  (3 clients)
AP2: H3, H5, H8  (3 clients)
AP3: H6, H7, H9  (3 clients)
```

## 🔧 Các thay đổi trong code

### 1. Thêm hằng số `MAX_CLIENTS_PER_AP` (`ryu_controller.py`)
```python
MAX_CLIENTS_PER_AP = 4  # số client tối đa mỗi AP
```

### 2. Phương thức mới trong `NetworkState` class

#### `_get_aps_in_range(client_pos)`
```python
def _get_aps_in_range(self, client_pos):
    """Lấy danh sách AP trong phạm vi của client (overlap zone)"""
```
- Tính khoảng cách từ client đến tất cả AP
- Trả về danh sách AP trong phạm vi (distance ≤ AP_RANGE)

#### `_trigger_load_balancing(overloaded_ap)`
```python
def _trigger_load_balancing(self, overloaded_ap):
    """Kích hoạt load balancing khi AP bị quá tải"""
```

**Logic:**
1. Lấy danh sách clients của AP quá tải
2. Sắp xếp theo RSSI (yếu → mạnh)
3. Tính số clients cần offload: `target = current_clients - MAX_CLIENTS_PER_AP`
4. Với mỗi client:
   - Tìm các AP trong vùng overlap
   - Chọn AP có load thấp nhất
   - Thêm vào queue `pending_reconnects`

#### `check_load_balancing_needed()`
```python
def check_load_balancing_needed(self):
    """Kiểm tra và thực hiện load balancing định kỳ"""
```
- Được gọi mỗi 2 giây bởi monitoring thread
- Kiểm tra tất cả AP, trigger load balancing nếu `clients > MAX_CLIENTS_PER_AP`

### 3. Cập nhật `update_client_state()`
```python
# Kiểm tra load balancing ngay khi client kết nối
if dpid in self.ap_info:
    current_load = self.ap_info[dpid]['clients']
    if current_load > MAX_CLIENTS_PER_AP:
        self._trigger_load_balancing(dpid)
```

### 4. Cập nhật monitoring thread
```python
def _monitor(self):
    # Thu thập port statistics
    # Kiểm tra roaming (RSSI-based)
    self.state.check_roaming_needed()
    
    # ✅ Kiểm tra load balancing định kỳ
    self.state.check_load_balancing_needed()
```

## 🚀 Cách chạy Demo

### Bước 1: Khởi động Ryu Controller
```bash
# Terminal 1
cd ~/nhatemiu
ryu-manager ryu_controller.py
```

**Output mong đợi:**
```
======================================================================
 SDN WiFi Load Balancer Controller Started
======================================================================
 Dashboard: http://localhost:5000
 REST API: http://localhost:8080
 Valid APs: [1, 2, 3]
 AP Range: 25m
 Max Clients per AP: 4  ← ✅ Hiển thị ngưỡng load balancing
======================================================================
```

### Bước 2: Khởi động Dashboard (tùy chọn)
```bash
# Terminal 2
cd ~/nhatemiu
python3 monitor.py
```

### Bước 3: Chạy Demo tự động
```bash
# Terminal 3
cd ~/nhatemiu
sudo python3 demo_load_balancing.py
```

### Bước 4: Quan sát kết quả

Demo sẽ tự động thực hiện:
1. ✅ Hiển thị trạng thái ban đầu (đợi 10s)
2. ✅ Di chuyển H3 và H8 (đợi 15s cho kết nối)
3. ✅ Hiển thị trạng thái sau khi di chuyển
4. ✅ Đợi load balancing hoạt động (20s)
5. ✅ Hiển thị kết quả cuối cùng
6. ✅ So sánh với kết quả mong muốn

## 📊 Output mẫu

```
================================================================================
[Step 2] DI CHUYỂN H3 VÀ H8 VÀO VÙNG PHỦ CỦA AP2
================================================================================
  H3: (40,50,0) -> (55, 45, 0)
  H8: (90,55,0) -> (65, 45, 0)

✅ Di chuyển hoàn tất!

⏳ Đợi 15 giây để H3 và H8 kết nối vào AP2...

================================================================================
[Step 3] TRẠNG THÁI SAU KHI H3, H8 KẾT NỐI VÀO AP2
================================================================================
  h1: 10.0.0.1 -> ap1 (RSSI: -65 dBm) @ (20.0, 50.0, 0.0)
  h2: 10.0.0.2 -> ap1 (RSSI: -68 dBm) @ (25.0, 30.0, 0.0)
  h3: 10.0.0.3 -> ap2 (RSSI: -58 dBm) @ (55.0, 45.0, 0.0)
  h4: 10.0.0.4 -> ap2 (RSSI: -62 dBm) @ (48.0, 40.0, 0.0)
  h5: 10.0.0.5 -> ap2 (RSSI: -55 dBm) @ (60.0, 25.0, 0.0)
  h6: 10.0.0.6 -> ap2 (RSSI: -63 dBm) @ (72.0, 40.0, 0.0)
  h7: 10.0.0.7 -> ap3 (RSSI: -66 dBm) @ (90.0, 30.0, 0.0)
  h8: 10.0.0.8 -> ap2 (RSSI: -57 dBm) @ (65.0, 45.0, 0.0)
  h9: 10.0.0.9 -> ap3 (RSSI: -69 dBm) @ (105.0, 40.0, 0.0)

📊 Phân bố client:
  ap1: 2 clients - ['h1', 'h2']
  ap2: 5 clients - ['h3', 'h4', 'h5', 'h6', 'h8']  ← ⚠️ OVERLOADED!
  ap3: 2 clients - ['h7', 'h9']

⚠️  AP2 BỊ QUÁ TẢI: 5 clients (MAX: 4)
   ➡️  Load Balancing sẽ được kích hoạt!
```

**Output từ Controller:**
```
⚠️  AP2 OVERLOADED: 5/4 clients

🔄 LOAD BALANCING: Redistributing clients from AP2
   Target: Offload 1 client(s)
   ✅ Offloading: 02:00:00:00:00:04 (10.0.0.4) -> AP1
      Current RSSI: -62 dBm, Position: (48.0, 40.0, 0.0)
      Target AP1 load: 2 clients
   Load balancing completed: 1 client(s) offloaded

⚠️  Periodic check: AP2 overloaded (4/4)

🔄 LOAD BALANCING: Redistributing clients from AP2
   Target: Offload 0 client(s)  ← Đã đủ sau lần offload đầu
```

**Kết quả cuối:**
```
================================================================================
[Step 4] KẾT QUẢ SAU LOAD BALANCING
================================================================================
  h1: 10.0.0.1 -> ap1 (RSSI: -65 dBm) @ (20.0, 50.0, 0.0)
  h2: 10.0.0.2 -> ap1 (RSSI: -68 dBm) @ (25.0, 30.0, 0.0)
  h3: 10.0.0.3 -> ap2 (RSSI: -58 dBm) @ (55.0, 45.0, 0.0)
  h4: 10.0.0.4 -> ap1 (RSSI: -64 dBm) @ (48.0, 40.0, 0.0)  ← ✅ Đã offload
  h5: 10.0.0.5 -> ap2 (RSSI: -55 dBm) @ (60.0, 25.0, 0.0)
  h6: 10.0.0.6 -> ap3 (RSSI: -65 dBm) @ (72.0, 40.0, 0.0)  ← ✅ Đã offload
  h7: 10.0.0.7 -> ap3 (RSSI: -66 dBm) @ (90.0, 30.0, 0.0)
  h8: 10.0.0.8 -> ap2 (RSSI: -57 dBm) @ (65.0, 45.0, 0.0)
  h9: 10.0.0.9 -> ap3 (RSSI: -69 dBm) @ (105.0, 40.0, 0.0)

📊 Phân bố client cuối cùng:
  ap1: 3 clients - ['h1', 'h2', 'h4']
  ap2: 3 clients - ['h3', 'h5', 'h8']
  ap3: 3 clients - ['h6', 'h7', 'h9']

✅ LOAD BALANCING THÀNH CÔNG! Kết quả khớp với mong muốn.
```

## 🧪 Kiểm tra thủ công (nếu không dùng demo tự động)

### 1. Khởi động topology thông thường
```bash
sudo python3 topology.py
```

### 2. Trong Mininet-WiFi CLI
```bash
# Kiểm tra trạng thái ban đầu
mininet-wifi> py [sta.name + ": " + sta.wintfs[0].associatedTo.node.name for sta in net.stations]

# Di chuyển H3
mininet-wifi> py net.get('h3').setPosition('55,45,0')

# Di chuyển H8
mininet-wifi> py net.get('h8').setPosition('65,45,0')

# Đợi 20 giây rồi kiểm tra lại
mininet-wifi> py [sta.name + ": " + sta.wintfs[0].associatedTo.node.name for sta in net.stations]
```

## 📈 Các metrics quan sát

### Trong Controller log:
- `[STATE] AP distribution`: Phân bố client realtime
- `⚠️ AP{X} OVERLOADED`: Cảnh báo quá tải
- `🔄 LOAD BALANCING`: Quá trình offload
- `✅ Offloading`: Client được chuyển đi

### Trong Dashboard (monitor.py):
- AP Load chart
- Client distribution
- Roaming history

## 🔍 Giải thích chi tiết

### Tại sao H4 và H6 được chọn để offload?

1. **H4 (48, 40, 0)**:
   - Trong vùng overlap AP1-AP2
   - Khoảng cách đến AP1: ~18m ✅
   - Khoảng cách đến AP2: ~12m
   - RSSI với AP2 yếu hơn H3, H8
   - → Offload về AP1

2. **H6 (72, 40, 0)**:
   - Trong vùng overlap AP2-AP3
   - Khoảng cách đến AP2: ~12m
   - Khoảng cách đến AP3: ~18m ✅
   - RSSI với AP2 yếu hơn H3, H8
   - → Offload sang AP3

### Tại sao H3, H5, H8 giữ nguyên ở AP2?

1. **H3 (55, 45, 0)**:
   - RSSI mạnh với AP2 (~-58 dBm)
   - Vừa di chuyển đến, tín hiệu tốt
   - Không offload

2. **H5 (60, 25, 0)**:
   - Vị trí gần AP2 nhất (~15m)
   - RSSI mạnh nhất (~-55 dBm)
   - Không offload

3. **H8 (65, 45, 0)**:
   - RSSI mạnh với AP2 (~-57 dBm)
   - Vừa di chuyển đến, tín hiệu tốt
   - Không offload

## ⚙️ Tùy chỉnh

### Thay đổi ngưỡng load balancing
```python
# ryu_controller.py
MAX_CLIENTS_PER_AP = 3  # Giảm xuống 3 clients/AP
```

### Thay đổi vị trí di chuyển
```python
# demo_load_balancing.py
new_h3_pos = (50, 40, 0)  # Gần AP2 hơn
new_h8_pos = (70, 40, 0)  # Gần AP3 hơn
```

### Thay đổi thời gian chờ
```python
# demo_load_balancing.py
time.sleep(30)  # Đợi lâu hơn để quan sát
```

## 🐛 Troubleshooting

### Load balancing không hoạt động?
1. Kiểm tra Controller log có hiển thị "OVERLOADED" không
2. Verify position của H3, H8 đã thay đổi: `py net.get('h3').position`
3. Kiểm tra RSSI: `py net.get('h3').wintfs[0].rssi`

### Client không offload?
1. Kiểm tra vùng overlap: `_get_aps_in_range()` trả về gì?
2. Verify AP_RANGE = 25m đủ lớn
3. Kiểm tra các AP khác có chấp nhận client không (load < MAX)

### Kết quả không khớp mong muốn?
1. RSSI có thể dao động → Chờ lâu hơn
2. Thứ tự offload có thể khác → Phụ thuộc RSSI thực tế
3. Tăng `CHECK_INTERVAL` hoặc thêm log debug

## 📝 Tóm tắt

**Load Balancing tự động:**
- ✅ Phát hiện AP quá tải (> MAX_CLIENTS_PER_AP)
- ✅ Tìm clients trong vùng overlap
- ✅ Offload client có RSSI yếu nhất trước
- ✅ Chọn AP đích có load thấp nhất
- ✅ Đảm bảo client mới trong phạm vi AP đích

**Ưu điểm:**
- Tự động, không cần can thiệp thủ công
- Ưu tiên clients có RSSI tốt ở lại
- Tránh ping-pong (client chuyển qua lại)
- Cân bằng tải đều giữa các AP

---

**Tác giả**: SDN WiFi Load Balancer Demo  
**Ngày**: 2025-01-07  
**Version**: 2.0
