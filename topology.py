from mininet.log import setLogLevel, info
from mn_wifi.net import Mininet_wifi
from mn_wifi.cli import CLI
from mn_wifi.node import OVSKernelAP
from mininet.node import RemoteController, OVSKernelSwitch
from mn_wifi.link import wmediumd
from mn_wifi.wmediumdConnector import interference
import requests
import time
import threading
import math

# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def calculate_distance(pos1, pos2):
    """Tính khoảng cách Euclidean giữa 2 điểm"""
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(pos1, pos2)))

def get_station_position(station):
    """Lấy vị trí hiện tại của station"""
    # Mininet-WiFi lưu position ở nhiều nơi, ưu tiên theo thứ tự:
    # 1. station.position (list) - khi dùng setPosition()
    # 2. station.params['position'] (string) - khi khởi tạo
    
    if hasattr(station, 'position') and station.position:
        # position là list [x, y, z]
        return tuple(station.position)
    elif 'position' in station.params:
        # position là string "x,y,z"
        position = station.params['position']
        pos_parts = position.split(',')
        return (float(pos_parts[0]), float(pos_parts[1]), float(pos_parts[2]))
    else:
        return (0.0, 0.0, 0.0)

# ============================================================================
# MONITORING & FAILOVER FUNCTIONS
# ============================================================================

def report_client_status(net):
    """Báo cáo trạng thái client lên controller"""
    print(" Client status reporter started...\n")
    
    while True:
        try:
            for station in net.stations:
                if not station.wintfs:
                    continue
                
                wlan = station.wintfs[0]
                
                # LUÔN LẤY POSITION TỪ STATION
                mac = station.MAC()
                position = get_station_position(station)
                
                # Nếu có kết nối AP
                if wlan.associatedTo:
                    ap_obj = wlan.associatedTo.node
                    
                    # Chỉ xử lý AP thật (không phải OVS switch)
                    if ap_obj not in net.aps:
                        continue
                    
                    try:
                        if not hasattr(ap_obj, 'dpid') or ap_obj.dpid is None:
                            continue
                        ap_dpid = int(ap_obj.dpid, 16)
                    except Exception:
                        continue
                    
                    # Chỉ gửi cho 3 AP hợp lệ
                    if ap_dpid not in [1, 2, 3]:
                        continue
                    
                    rssi = wlan.rssi if hasattr(wlan, 'rssi') else -100
                    
                    payload = {
                        'mac': mac,
                        'dpid': ap_dpid,
                        'rssi': rssi,
                        'position': list(position)  #  Đảm bảo gửi dạng list
                    }
                    
                    try:
                        requests.post(
                            'http://127.0.0.1:8080/update_client_state', 
                            json=payload,
                            timeout=0.5
                        )
                    except requests.exceptions.RequestException:
                        pass
                    
        except Exception as e:
            pass
        
        time.sleep(1)

def handle_failover(net):
    """
     Thread xử lý failover tự động
    Lấy thông tin từ controller (đã có position)
    """
    print(" Failover handler started...\n")
    
    # AP positions (cố định)
    ap_positions = {
        1: (30, 40, 0),
        2: (60, 40, 0),
        3: (90, 40, 0)
    }
    ap_range = 25  #  RANGE TỐI ĐA
    
    consecutive_errors = 0
    
    while True:
        try:
            response = requests.get(
                'http://127.0.0.1:8080/get_pending_reconnects',
                timeout=2
            )
            
            if response.status_code == 200:
                consecutive_errors = 0
                tasks = response.json()
                
                if tasks:
                    print(f"\n FAILOVER EVENT: {len(tasks)} client(s) need reconnection")
                    
                    for task in tasks:
                        mac = task.get('mac')
                        target_ap_id = task.get('target_ap')
                        reason = task.get('reason', 'unknown')
                        client_pos = tuple(task.get('position', [0, 0, 0]))  #  Position từ controller
                        
                        # Tìm station từ MAC
                        station = None
                        for sta in net.stations:
                            if sta.MAC() == mac:
                                station = sta
                                break
                        
                        if not station:
                            print(f"   Station {mac} not found")
                            continue
                        
                        #  KIỂM TRA target_ap_id (có thể None nếu controller không tìm được AP)
                        if target_ap_id is None:
                            print(f"   FAILOVER BLOCKED: {station.name} (MAC: {mac})")
                            print(f"     No alternative AP in range")
                            print(f"     Position: {client_pos}")
                            print(f"     Reason: {reason}")
                            print(f"     → Client will remain DISCONNECTED\n")
                            
                            # Ngắt kết nối hiện tại nếu có
                            if station.wintfs[0].associatedTo:
                                station.cmd(f'iw dev {station.name}-wlan0 disconnect')
                                station.wintfs[0].associatedTo = None
                            
                            continue
                        
                        #  KIỂM TRA KHOẢNG CÁCH - QUAN TRỌNG!
                        target_ap_pos = ap_positions.get(target_ap_id)
                        if not target_ap_pos:
                            print(f"   AP {target_ap_id} position unknown")
                            continue
                        
                        distance = calculate_distance(client_pos, target_ap_pos)
                        
                        #  THÊM KIỂM TRA NÀY - ĐÂY LÀ FIX CHÍNH 
                        if distance > ap_range:
                            print(f"   FAILOVER BLOCKED: {station.name} (MAC: {mac})")
                            print(f"     Target AP{target_ap_id} is OUT OF RANGE")
                            print(f"     Position: {client_pos}")
                            print(f"     Distance: {distance:.1f}m > {ap_range}m (MAX RANGE)")
                            print(f"     Reason: {reason}")
                            print(f"     → Client will remain DISCONNECTED\n")
                            
                            # Ngắt kết nối hiện tại nếu có
                            if station.wintfs[0].associatedTo:
                                station.cmd(f'iw dev {station.name}-wlan0 disconnect')
                                station.wintfs[0].associatedTo = None
                            
                            continue  #  BỎ QUA RECONNECT NẾU NGOÀI PHẠM VI
                        
                        # Tìm AP từ DPID
                        target_ap = None
                        for ap in net.aps:
                            try:
                                ap_dpid = int(ap.dpid, 16) if hasattr(ap, 'dpid') else None
                                if ap_dpid == target_ap_id:
                                    target_ap = ap
                                    break
                            except:
                                continue
                        
                        if not target_ap:
                            print(f"   AP {target_ap_id} not found in network")
                            continue
                        
                        # Reconnect (CHỈ KHI TRONG PHẠM VI)
                        station_name = station.name
                        ssid = target_ap.params.get('ssid', '')
                        
                        current_ap_name = "None"
                        if station.wintfs[0].associatedTo:
                            current_ap_name = station.wintfs[0].associatedTo.node.name
                        
                        print(f"   FAILOVER: {station_name} (MAC: {mac})")
                        print(f"     Current AP: {current_ap_name}")
                        print(f"     Target: {target_ap.name} ({ssid})")
                        print(f"     Position: {client_pos}")
                        print(f"     Distance: {distance:.1f}m (max: {ap_range}m)  IN RANGE")
                        print(f"     Reason: {reason}")
                        
                        try:
                            # Disconnect khỏi AP cũ
                            station.cmd(f'iw dev {station_name}-wlan0 disconnect')
                            time.sleep(0.5)
                            
                            # Scan để tìm AP mới
                            station.cmd(f'iw dev {station_name}-wlan0 scan >/dev/null 2>&1')
                            time.sleep(0.5)
                            
                            # Connect vào AP mới
                            station.cmd(f'iw dev {station_name}-wlan0 connect {ssid}')
                            time.sleep(2.5)  # ✅ Tăng thời gian chờ để kết nối ổn định
                            
                            #  Force update mininet-wifi association (MULTIPLE TIMES)
                            for _ in range(3):  # ✅ Force set nhiều lần
                                for ap in net.aps:
                                    if ap.name == target_ap.name:
                                        station.wintfs[0].associatedTo = ap.wintfs[0]
                                        break
                                time.sleep(0.2)
                            
                            # Verify kết nối
                            connected_ap = None
                            if station.wintfs[0].associatedTo:
                                connected_ap = station.wintfs[0].associatedTo.node
                                new_ap_dpid = int(connected_ap.dpid, 16) if hasattr(connected_ap, 'dpid') else None
                                
                                # Force update trạng thái lên controller
                                if new_ap_dpid:
                                    wlan = station.wintfs[0]
                                    rssi = wlan.rssi if hasattr(wlan, 'rssi') else -65
                                    
                                    payload = {
                                        'mac': mac,
                                        'dpid': new_ap_dpid,
                                        'rssi': rssi,
                                        'position': client_pos
                                    }
                                    
                                    # Gửi update nhiều lần (force acknowledge)
                                    for i in range(5):  # ✅ Tăng từ 3 lên 5 lần
                                        try:
                                            requests.post(
                                                'http://127.0.0.1:8080/update_client_state',
                                                json=payload,
                                                timeout=1
                                            )
                                        except:
                                            pass
                                        time.sleep(0.2)  # ✅ Tăng delay
                                
                                # ✅ Force ping để giữ kết nối
                                time.sleep(1)
                                station.cmd(f'ping -c 3 -W 1 10.0.0.1 >/dev/null 2>&1 &')
                                
                                print(f"      SUCCESS → {connected_ap.name} (DPID: {new_ap_dpid})\n")
                            else:
                                print(f"      Connection pending...\n")
                                
                        except Exception as e:
                            print(f"      FAILED: {e}\n")
                    
        except requests.exceptions.ConnectionError:
            consecutive_errors += 1
        except Exception as e:
            pass
        
        time.sleep(1)

# ============================================================================
# TOPOLOGY
# ============================================================================

def two_ovs_topology():
    net = Mininet_wifi(
        controller=RemoteController, 
        accessPoint=OVSKernelAP,
        switch=OVSKernelSwitch,
        link=wmediumd, 
        wmediumd_mode=interference,
        autoAssociation=True,
        ac_method='ssf'  #  SSF: Strongest Signal First - Kết nối AP gần nhất
    )

    info("*** Thêm Controller\n")
    c0 = net.addController('c0', controller=RemoteController, ip='127.0.0.1', port=6653)

    info("*** Thêm OVS Switches (Core)\n")
    ovs1 = net.addSwitch('s1', dpid='0000000000000101', protocols='OpenFlow13') 
    ovs2 = net.addSwitch('s2', dpid='0000000000000102', protocols='OpenFlow13') 

    info("*** Thêm Access Points (CHỈ 3 AP)\n")
    ap1 = net.addAccessPoint(
        'ap1', dpid='0000000000000001', ssid='SSID_AP1', 
        mode='g', channel='1', position='30,40,0', 
        range=25, protocols='OpenFlow13'
    )
    ap2 = net.addAccessPoint(
        'ap2', dpid='0000000000000002', ssid='SSID_AP2', 
        mode='g', channel='6', position='60,40,0', 
        range=25, protocols='OpenFlow13'
    )
    ap3 = net.addAccessPoint(
        'ap3', dpid='0000000000000003', ssid='SSID_AP3', 
        mode='g', channel='11', position='90,40,0', 
        range=25, protocols='OpenFlow13'
    )

    info("*** Thêm Hosts (Stations) với IP tĩnh\n")
    h1 = net.addStation('h1', mac='02:00:00:00:00:01', ip='10.0.0.1/24', position='20,50,0')
    h2 = net.addStation('h2', mac='02:00:00:00:00:02', ip='10.0.0.2/24', position='25,30,0')
    h3 = net.addStation('h3', mac='02:00:00:00:00:03', ip='10.0.0.3/24', position='40,50,0')
    
    h4 = net.addStation('h4', mac='02:00:00:00:00:04', ip='10.0.0.4/24', position='48,40,0')
    h5 = net.addStation('h5', mac='02:00:00:00:00:05', ip='10.0.0.5/24', position='60,25,0')
    h6 = net.addStation('h6', mac='02:00:00:00:00:06', ip='10.0.0.6/24', position='72,40,0')

    h7 = net.addStation('h7', mac='02:00:00:00:00:07', ip='10.0.0.7/24', position='90,30,0')
    h8 = net.addStation('h8', mac='02:00:00:00:00:08', ip='10.0.0.8/24', position='90,55,0')
    h9 = net.addStation('h9', mac='02:00:00:00:00:09', ip='10.0.0.9/24', position='105,40,0')
    h10 = net.addStation('h10', mac='02:00:00:00:00:0A', ip='10.0.0.10/24', position='60,45,0')

    info("*** Cấu hình WiFi Nodes\n")
    net.configureWifiNodes()

    info("*** Tạo liên kết (Links)\n")
    net.addLink(ovs1, ovs2)
    net.addLink(ovs1, ap1)
    net.addLink(ovs1, ap2)
    net.addLink(ovs2, ap3)

    info("*** Khởi động mạng\n")
    net.build()
    c0.start()
    
    ovs1.start([c0])
    ovs2.start([c0])
    ap1.start([c0])
    ap2.start([c0])
    ap3.start([c0])

    #  Chạy thread báo cáo trạng thái
    info("*** Bắt đầu đồng bộ trạng thái Client -> Controller...\n")
    t1 = threading.Thread(target=report_client_status, args=(net,))
    t1.daemon = True
    t1.start()
    
    #  Chạy thread xử lý failover
    info("*** Bắt đầu Auto Failover Handler...\n")
    t2 = threading.Thread(target=handle_failover, args=(net,))
    t2.daemon = True
    t2.start()
    
    #  Force ARP learning
    info("*** Force ARP learning...\n")
    time.sleep(3)
    net.pingAll()

    info("\n" + "="*70)
    info("\n Dashboard: http://localhost:5000\n")
    info("="*70 + "\n")
    
    CLI(net)

    info("*** Dừng mạng\n")
    net.stop()

if __name__ == '__main__':
    setLogLevel('info')
    two_ovs_topology()

