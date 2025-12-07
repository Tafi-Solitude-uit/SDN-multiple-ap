# Load Balancing Process - Visual Diagram

## Kịch bản Load Balancing

```
BƯỚC 1: TRẠNG THÁI BAN ĐẦU
═══════════════════════════════════════════════════════════════════════

    AP1 (30,40)         AP2 (60,40)         AP3 (90,40)
    Range: 25m          Range: 25m          Range: 25m
    ┌─────────┐        ┌─────────┐        ┌─────────┐
    │  3 STA  │        │  3 STA  │        │  3 STA  │
    └─────────┘        └─────────┘        └─────────┘
        ↓                  ↓                  ↓
     H1 H2 H3          H4 H5 H6          H7 H8 H9


Vị trí:
  H1 (20,50)    H2 (25,30)    H3 (40,50) ◄─┐
  H4 (48,40)    H5 (60,25)    H6 (72,40)   │  Sẽ di chuyển
  H7 (90,30)    H8 (90,55) ◄─────────────┘  đến vùng AP2
                H9 (105,40)


═══════════════════════════════════════════════════════════════════════
BƯỚC 2: DI CHUYỂN H3 VÀ H8
═══════════════════════════════════════════════════════════════════════

H3: (40,50) ──────────────────────────► (55,45)  [Vào overlap AP1-AP2]
H8: (90,55) ──────────────────────────► (65,45)  [Vào overlap AP2-AP3]


Khoảng cách sau khi di chuyển:
┌──────┬─────────┬─────────┬─────────┐
│ Host │ → AP1   │ → AP2   │ → AP3   │
├──────┼─────────┼─────────┼─────────┤
│ H3   │ ~25m ✅ │ ~11m ✅ │ ~40m ❌ │  ← RSSI với AP2 mạnh hơn
│ H8   │ ~50m ❌ │ ~10m ✅ │ ~25m ✅ │  ← RSSI với AP2 mạnh hơn
└──────┴─────────┴─────────┴─────────┘


═══════════════════════════════════════════════════════════════════════
BƯỚC 3: H3 VÀ H8 KẾT NỐI VÀO AP2 (AUTO-ASSOCIATION)
═══════════════════════════════════════════════════════════════════════

    AP1 (30,40)         AP2 (60,40)         AP3 (90,40)
    ┌─────────┐        ┌───────────┐       ┌─────────┐
    │  2 STA  │        │  5 STA ⚠️ │       │  2 STA  │
    └─────────┘        └───────────┘       └─────────┘
        ↓               ↓  ↓  ↓  ↓  ↓          ↓  ↓
     H1 H2           H3 H4 H5 H6 H8        H7 H9

                    OVERLOADED! (5 > 4 MAX)

RSSI với AP2:
  H5: -55 dBm ⭐⭐⭐ (mạnh nhất)
  H8: -57 dBm ⭐⭐⭐
  H3: -58 dBm ⭐⭐⭐
  H4: -62 dBm ⭐⭐
  H6: -63 dBm ⭐⭐

Cần offload: 5 - 4 = 1 client


═══════════════════════════════════════════════════════════════════════
BƯỚC 4: LOAD BALANCING - OFFLOAD LOGIC
═══════════════════════════════════════════════════════════════════════

Controller thực hiện:
1. Phát hiện AP2 OVERLOADED (5 clients)
2. Sắp xếp clients theo RSSI (yếu → mạnh):
   [H6, H4, H3, H8, H5]
            ↑    ↑   ↑
            Yếu nhất được xét trước

3. Xét H6 (RSSI -63 dBm, vị trí 72,40):
   • Tìm APs trong range:
     - AP2: 12m ✅ (hiện tại)
     - AP3: 18m ✅ (candidate)
     - AP1: 42m ❌
   
   • AP3 load: 2 clients < 4 MAX ✅
   • Decision: Offload H6 → AP3 ✅
   
   [Offloaded: 1/1] → Stop


4. Xét H4 (nếu cần offload thêm):
   • Tìm APs trong range:
     - AP1: 18m ✅ (candidate)
     - AP2: 12m ✅ (hiện tại)
   
   • AP1 load: 2 clients < 4 MAX ✅
   • Decision: Offload H4 → AP1 ✅


═══════════════════════════════════════════════════════════════════════
BƯỚC 5: KẾT QUẢ SAU LOAD BALANCING ✅
═══════════════════════════════════════════════════════════════════════

    AP1 (30,40)         AP2 (60,40)         AP3 (90,40)
    ┌─────────┐        ┌─────────┐        ┌─────────┐
    │  3 STA  │        │  3 STA  │        │  3 STA  │
    └─────────┘        └─────────┘        └─────────┘
     ↓  ↓  ↓           ↓  ↓  ↓           ↓  ↓  ↓
   H1 H2 H4◄─┐      H3 H5 H8          H6◄─┐ H7 H9
              │                            │
         Offloaded                    Offloaded
        from AP2                     from AP2


Phân bố cân bằng: 3 - 3 - 3  ✅

RSSI sau khi reconnect:
  AP1: H1 (-65), H2 (-68), H4 (-64)
  AP2: H3 (-58), H5 (-55), H8 (-57)
  AP3: H6 (-65), H7 (-66), H9 (-69)


═══════════════════════════════════════════════════════════════════════
CHI TIẾT OVERLAP ZONES
═══════════════════════════════════════════════════════════════════════

    Y
    ↑
 80 │
    │
 60 │        ╭─────╮              ╭─────╮
    │       ╱  AP1  ╲            ╱  AP3  ╲
 55 │      │   H8*   │          │         │
    │      │         │╲        ╱│         │
 50 │   H1 │    H3*  │ ╲╭────╮╱ │         │  H9
    │      │         │ ╱│ AP2│╲ │         │
 45 │      │ ◄──┐    │╱ │    │ ╲│ H6 ◄─┐ │
    │       ╲   │   ╱   │ H5 │  ╲       │╱
 40 │        ╰──│──╯    │    │   ╰──────╯
    │           │       │ H4 │      │
 30 │   H2   Overlap    ╰────╯   Overlap  H7
    │           │  AP1-AP2  │      │
 25 │           └───────────┘      │ AP2-AP3
    │                               └──────────
  0 ├────┼────┼────┼────┼────┼────┼────┼────┼────→ X
    0   10   30   50   60   70   90   110  120

Legend:
  ╭─────╮ = AP coverage (radius 25m)
  H3*     = Host sau khi di chuyển
  ◄──┐   = Direction of offload


Vùng overlap:
• AP1-AP2 (X: 30-60): H3*, H4
• AP2-AP3 (X: 60-90): H6, H8*
• Không có AP1-AP3 overlap (cách nhau 60m > 50m)


═══════════════════════════════════════════════════════════════════════
CODE FLOW
═══════════════════════════════════════════════════════════════════════

1. H3, H8 di chuyển (topology.py)
   ↓
2. report_client_status() gửi state mới lên Controller
   ↓
3. Controller.update_client_state() nhận thông tin
   ↓
4. H3 kết nối AP2 (RSSI tốt hơn AP1)
   AP2 clients: 4 → OK
   ↓
5. H8 kết nối AP2 (RSSI tốt hơn AP3)
   AP2 clients: 5 → OVERLOADED! ⚠️
   ↓
6. Controller._trigger_load_balancing(ap_id=2)
   • clients_on_ap = [H3, H4, H5, H6, H8]
   • Sắp xếp theo RSSI: [H6, H4, H3, H8, H5]
   • target_offload = 5 - 4 = 1
   ↓
7. Xét H6 (RSSI yếu nhất):
   • _get_aps_in_range((72,40)) → [AP2, AP3]
   • Remove AP2 → [AP3]
   • AP3 load: 2 < 4 ✅
   • pending_reconnects.append({mac: H6, target: AP3})
   ↓
8. handle_failover() (topology.py) thực hiện reconnect
   • H6.cmd('iw dev h6-wlan0 disconnect')
   • H6.cmd('iw dev h6-wlan0 connect SSID_AP3')
   ↓
9. Kết quả: AP2 (3 clients), AP3 (3 clients) ✅


═══════════════════════════════════════════════════════════════════════
TIMELINE
═══════════════════════════════════════════════════════════════════════

T = 0s    : Khởi động network
            AP1: [H1, H2, H3]
            AP2: [H4, H5, H6]
            AP3: [H7, H8, H9]

T = 10s   : Di chuyển H3 (40,50) → (55,45)

T = 11s   : H3 scan APs, tìm thấy AP2 (RSSI mạnh hơn)

T = 12s   : H3 kết nối AP2
            AP2: [H4, H5, H6, H3] (4 clients) ✅

T = 13s   : Di chuyển H8 (90,55) → (65,45)

T = 14s   : H8 scan APs, tìm thấy AP2 (RSSI mạnh hơn)

T = 15s   : H8 kết nối AP2
            AP2: [H4, H5, H6, H3, H8] (5 clients) ⚠️

T = 15.1s : Controller phát hiện AP2 OVERLOADED
            Trigger load balancing

T = 15.2s : Tính toán offload: H6 → AP3

T = 16s   : handle_failover() reconnect H6 → AP3

T = 18s   : H6 kết nối thành công AP3
            AP2: [H4, H5, H3, H8] (4 clients) ✅
            AP3: [H7, H9, H6] (3 clients) ✅

T = 20s   : Kiểm tra định kỳ - Tất cả AP OK ✅


═══════════════════════════════════════════════════════════════════════
METRICS
═══════════════════════════════════════════════════════════════════════

Before Load Balancing:
┌──────┬──────────┬──────────┬──────────┐
│  AP  │ Clients  │   Load   │  Status  │
├──────┼──────────┼──────────┼──────────┤
│ AP1  │    2     │  50%     │    OK    │
│ AP2  │    5     │  125%    │ OVERLOAD │
│ AP3  │    2     │  50%     │    OK    │
└──────┴──────────┴──────────┴──────────┘
Total: 9 clients, Load variance: 56%


After Load Balancing:
┌──────┬──────────┬──────────┬──────────┐
│  AP  │ Clients  │   Load   │  Status  │
├──────┼──────────┼──────────┼──────────┤
│ AP1  │    3     │  75%     │    OK    │
│ AP2  │    3     │  75%     │    OK    │
│ AP3  │    3     │  75%     │    OK    │
└──────┴──────────┴──────────┴──────────┘
Total: 9 clients, Load variance: 0% ✅ PERFECT!


Performance:
• Load balancing time: < 5 seconds
• Client disconnection time: < 1 second
• Reconnection time: ~2 seconds
• Total handover time: ~3 seconds
```
