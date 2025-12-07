from ryu.base import app_manager
from ryu.controller import ofp_event
from ryu.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER, DEAD_DISPATCHER
from ryu.controller.handler import set_ev_cls
from ryu.ofproto import ofproto_v1_3
from ryu.lib.packet import packet, ethernet, arp, ipv4, icmp
from ryu.lib import hub
from webob import Response
from ryu.app.wsgi import ControllerBase, WSGIApplication, route
import json
import time
import threading
import math

# ============================================================================
# CONSTANTS
# ============================================================================
PRIORITY_HIGH = 100
PRIORITY_MEDIUM = 50
PRIORITY_LOW = 10
IDLE_TIMEOUT = 300
HARD_TIMEOUT = 0

RSSI_THRESHOLD = -70  # ngưỡng RSSI để roaming
RSSI_DIFFERENCE = 10  # chênh lệch tối thiểu để roaming
CHECK_INTERVAL = 2    # kiểm tra roaming mỗi 2 giây
MAX_CLIENTS_PER_AP = 4  # số client tối đa mỗi AP (load balancing threshold)

# Danh sách AP hợp lệ (chỉ 3 AP)
VALID_AP_DPIDS = [1, 2, 3]

#  THÊM: AP POSITIONS VÀ RANGE
AP_POSITIONS = {
    1: (30, 40, 0),
    2: (60, 40, 0),
    3: (90, 40, 0)
}
AP_RANGE = 25  # meters

# ============================================================================
# GLOBAL STATE TRACKING
# ============================================================================
class NetworkState:
    def __init__(self):
        # Topology
        self.datapaths = {}  # dpid -> datapath object
        self.mac_to_port = {}  # dpid -> {mac -> port}
        
        # AP tracking (chỉ 3 AP thật)
        self.ap_info = {}  # dpid -> {clients, mac_table, port_stats, last_seen}
        
        # Client tracking với IP mapping
        self.client_state = {}  # mac -> {ap, rssi, position, ip, last_update}
        self.mac_to_ip = {}  # mac -> ip (learned from ARP/IP packets)
        
        # Roaming history
        self.roaming_events = []  # list of roaming events
        
        # Failover queue
        self.pending_reconnects = []  # [{mac, target_ap, reason, position}]
        
        # Offload blacklist (tránh offload lặp lại)
        self.offload_blacklist = {}  # mac -> timestamp
        
        # Lock
        self.lock = threading.Lock()
    
    def is_valid_ap(self, dpid):
        """Kiểm tra xem có phải AP hợp lệ không (loại bỏ OVS switch)"""
        return dpid in VALID_AP_DPIDS
    
    def update_ap_info(self, dpid):
        """Cập nhật thông tin AP"""
        if not self.is_valid_ap(dpid):
            return
            
        with self.lock:
            if dpid not in self.ap_info:
                self.ap_info[dpid] = {
                    'clients': 0,
                    'mac_table': [],
                    'port_stats': {},
                    'last_seen': time.strftime('%Y-%m-%d %H:%M:%S')
                }
            self.ap_info[dpid]['last_seen'] = time.strftime('%Y-%m-%d %H:%M:%S')
    
    def remove_ap(self, dpid):
        """Xóa AP khi disconnect và trigger failover"""
        if not self.is_valid_ap(dpid):
            return
            
        with self.lock:
            if dpid in self.ap_info:
                # Lấy danh sách client đang kết nối AP này
                affected_clients = [
                    mac for mac, info in self.client_state.items()
                    if info.get('ap') == dpid
                ]
                
                print(f"\n AP {dpid} DISCONNECTED! Affected clients: {len(affected_clients)}")
                
                # Tìm AP thay thế tốt nhất cho từng client
                for mac in affected_clients:
                    best_ap = self._find_best_alternative_ap(mac, dpid)
                    client_pos = self.client_state[mac].get('position', (0, 0, 0))
                    
                    self.pending_reconnects.append({
                        'mac': mac,
                        'target_ap': best_ap,  #  Có thể None nếu ngoài range
                        'reason': f'AP {dpid} disconnected',
                        'position': client_pos  #  THÊM position
                    })
                    
                    if best_ap:
                        print(f"   Scheduling failover: {mac} -> AP {best_ap}")
                    else:
                        print(f"   No alternative AP in range for {mac}")
                
                del self.ap_info[dpid]
                print(f" AP {dpid} removed from network\n")
    
    def _calculate_distance(self, pos1, pos2):
        """Tính khoảng cách Euclidean"""
        return math.sqrt(sum((a - b) ** 2 for a, b in zip(pos1, pos2)))
    
    def _get_aps_in_range(self, client_pos):
        """Lấy danh sách AP trong phạm vi của client (overlap zone)"""
        aps_in_range = []
        for dpid in self.ap_info.keys():
            ap_pos = AP_POSITIONS.get(dpid)
            if not ap_pos:
                continue
            
            distance = self._calculate_distance(client_pos, ap_pos)
            if distance <= AP_RANGE:
                aps_in_range.append(dpid)
        
        return aps_in_range
    
    def _trigger_load_balancing(self, overloaded_ap):
        """Kích hoạt load balancing khi AP bị quá tải"""
        print(f"\n🔄 LOAD BALANCING: Redistributing clients from AP{overloaded_ap}")
        
        # Lấy danh sách client của AP bị quá tải
        clients_on_ap = [
            (mac, info) for mac, info in self.client_state.items()
            if info['ap'] == overloaded_ap
        ]
        
        # Sắp xếp theo RSSI (client có tín hiệu yếu nhất sẽ được xử lý trước)
        clients_on_ap.sort(key=lambda x: x[1]['rssi'])
        
        offloaded_count = 0
        target_offload = len(clients_on_ap) - MAX_CLIENTS_PER_AP
        
        if target_offload <= 0:
            return
        
        print(f"   Target: Offload {target_offload} client(s)")
        
        # Dọn dẹp blacklist (clients offload > 30s trước)
        current_time = time.time()
        self.offload_blacklist = {mac: ts for mac, ts in self.offload_blacklist.items() 
                                  if current_time - ts < 30}
        
        for mac, info in clients_on_ap:
            if offloaded_count >= target_offload:
                break
            
            # ✅ Skip clients vừa được offload gần đây
            if mac in self.offload_blacklist:
                print(f"   ⏭️  {mac}: Recently offloaded, skipping")
                continue
            
            client_pos = info.get('position', (0, 0, 0))
            current_rssi = info['rssi']
            
            # Tìm các AP khác trong vùng overlap
            aps_in_range = self._get_aps_in_range(client_pos)
            
            # Loại bỏ AP hiện tại
            if overloaded_ap in aps_in_range:
                aps_in_range.remove(overloaded_ap)
            
            if not aps_in_range:
                print(f"   ❌ {mac}: No alternative AP in range")
                continue
            
            # Tìm AP có load thấp nhất trong vùng overlap
            best_ap = None
            min_load = float('inf')
            
            for candidate_ap in aps_in_range:
                ap_load = self.ap_info[candidate_ap]['clients']
                
                # Ưu tiên AP có load < MAX và load thấp nhất
                if ap_load < MAX_CLIENTS_PER_AP and ap_load < min_load:
                    best_ap = candidate_ap
                    min_load = ap_load
            
            # Nếu không tìm được AP phù hợp, chọn AP ít load nhất (dù đã đủ)
            if not best_ap:
                for candidate_ap in aps_in_range:
                    ap_load = self.ap_info[candidate_ap]['clients']
                    if ap_load < min_load:
                        best_ap = candidate_ap
                        min_load = ap_load
            
            if best_ap:
                client_ip = info.get('ip', 'Unknown')
                print(f"   ✅ Offloading: {mac} ({client_ip}) -> AP{best_ap}")
                print(f"      Current RSSI: {current_rssi} dBm, Position: {client_pos}")
                print(f"      Target AP{best_ap} load: {min_load} clients")
                
                self.pending_reconnects.append({
                    'mac': mac,
                    'target_ap': best_ap,
                    'reason': f'Load balancing from AP{overloaded_ap} ({len(clients_on_ap)} clients)',
                    'position': client_pos
                })
                
                # ✅ Thêm vào blacklist
                self.offload_blacklist[mac] = time.time()
                
                offloaded_count += 1
        
        print(f"   Load balancing completed: {offloaded_count} client(s) offloaded\n")
    
    def _find_best_alternative_ap(self, client_mac, failed_ap):
        """
         Tìm AP thay thế tốt nhất cho client khi AP hiện tại fail
        ĐÃ THÊM: Kiểm tra khoảng cách
        """
        # Lấy vị trí client
        client_info = self.client_state.get(client_mac)
        
        #  DEBUG: In ra toàn bộ client_state
        print(f"[DEBUG] Finding alternative AP for {client_mac}")
        print(f"[DEBUG] Client info: {client_info}")
        
        if not client_info:
            print(f"[WARN] Client {client_mac} not found in client_state")
            return None
            
        if 'position' not in client_info:
            print(f"[WARN] Client {client_mac} has no position data")
            return None
        
        client_pos = client_info['position']
        
        #  KIỂM TRA POSITION HỢP LỆ
        if client_pos == (0, 0, 0) or client_pos == (0.0, 0.0, 0.0):
            print(f"[ERROR] Client {client_mac} has invalid position (0,0,0)! Cannot find alternative AP.")
            return None
        
        print(f"[FAILOVER] Client {client_mac} position: {client_pos}")
        
        best_ap = None
        min_load = float('inf')
        
        # Tìm AP có ít client nhất VÀ TRONG PHẠM VI
        for dpid in self.ap_info.keys():
            if dpid == failed_ap:
                continue
            
            #  KIỂM TRA KHOẢNG CÁCH
            ap_pos = AP_POSITIONS.get(dpid)
            if not ap_pos:
                continue
            
            distance = self._calculate_distance(client_pos, ap_pos)
            
            #  CHỈ XÉT AP TRONG PHẠM VI
            if distance > AP_RANGE:
                print(f"[FAILOVER] AP{dpid} rejected for {client_mac}: distance={distance:.1f}m > {AP_RANGE}m")
                continue
            
            ap_load = self.ap_info[dpid]['clients']
            
            if ap_load < min_load:
                best_ap = dpid
                min_load = ap_load
                print(f"[FAILOVER] AP{dpid} is candidate for {client_mac}: distance={distance:.1f}m, load={ap_load}")
        
        if best_ap is None:
            print(f"[FAILOVER]  No AP in range for client {client_mac} at position {client_pos}")
        
        return best_ap
    
    def learn_ip_from_packet(self, mac, ip):
        """Học IP address từ packet"""
        if mac and ip and ip != '0.0.0.0':
            self.mac_to_ip[mac] = ip
    
    def get_client_ip(self, mac):
        """Lấy IP của client từ MAC"""
        return self.mac_to_ip.get(mac, 'Unknown')
    
    def update_client_state(self, mac, dpid, rssi, position):
        """Cập nhật trạng thái client"""
        if not self.is_valid_ap(dpid):
            print(f"[WARN] Invalid AP DPID: {dpid}, ignoring update for {mac}")
            return
        
        #  CHUYỂN POSITION SANG TUPLE NGAY TỪ ĐẦU
        if isinstance(position, list):
            position = tuple(position)
        elif not isinstance(position, tuple):
            position = (0, 0, 0)
            
        with self.lock:
            old_ap = self.client_state.get(mac, {}).get('ap')
            
            # Lấy IP đã học được (nếu chưa có thì derive từ MAC)
            client_ip = self.get_client_ip(mac)
            
            # Nếu chưa có IP, thử derive từ MAC (MAC cuối cùng byte)
            if client_ip == 'Unknown':
                try:
                    mac_parts = mac.split(':')
                    last_byte = int(mac_parts[-1], 16)
                    if 1 <= last_byte <= 255:  # ✅ Hỗ trợ h1-h255
                        client_ip = f'10.0.0.{last_byte}'
                        self.mac_to_ip[mac] = client_ip
                except:
                    pass
            
            self.client_state[mac] = {
                'ap': dpid,
                'rssi': rssi,
                'position': position,  #  Đã là tuple
                'ip': client_ip,
                'last_update': time.time()
            }
            
            print(f"[STATE] Updated: {mac} ({client_ip}) -> AP{dpid}, RSSI={rssi}, Position={position}")
            
            # Cập nhật số lượng client cho AP
            for ap_dpid in self.ap_info:
                clients = [m for m, info in self.client_state.items() if info['ap'] == ap_dpid]
                self.ap_info[ap_dpid]['clients'] = len(clients)
                self.ap_info[ap_dpid]['mac_table'] = clients
            
            # Log phân bố client
            ap_distribution = {ap_dpid: len([m for m, info in self.client_state.items() if info['ap'] == ap_dpid]) 
                             for ap_dpid in self.ap_info}
            print(f"[STATE] AP distribution: {ap_distribution}")
            
            # ✅ KIỂM TRA LOAD BALANCING khi có client mới kết nối hoặc di chuyển đến
            if dpid in self.ap_info:
                current_load = self.ap_info[dpid]['clients']
                if current_load > MAX_CLIENTS_PER_AP:
                    print(f"\n⚠️  AP{dpid} OVERLOADED: {current_load}/{MAX_CLIENTS_PER_AP} clients")
                    self._trigger_load_balancing(dpid)
            
            # Ghi lại roaming event
            if old_ap and old_ap != dpid:
                event = {
                    'mac': mac,
                    'from_ap': old_ap,
                    'to_ap': dpid,
                    'rssi': rssi,
                    'time': time.time()
                }
                self.roaming_events.append(event)
                # Chỉ giữ 20 events gần nhất
                if len(self.roaming_events) > 20:
                    self.roaming_events.pop(0)
                print(f" ROAMING: {mac} ({client_ip}) from AP{old_ap} -> AP{dpid} (RSSI: {rssi} dBm)")
    
    def check_roaming_needed(self):
        """Kiểm tra xem có client nào cần roaming không (RSSI-based)"""
        with self.lock:
            for mac, info in list(self.client_state.items()):
                current_ap = info['ap']
                current_rssi = info['rssi']
                client_pos = info.get('position', (0, 0, 0))
                
                # Nếu RSSI quá thấp, tìm AP tốt hơn
                if current_rssi < RSSI_THRESHOLD:
                    best_ap = None
                    min_load = float('inf')
                    
                    for dpid in self.ap_info.keys():
                        if dpid == current_ap:
                            continue
                        
                        #  KIỂM TRA KHOẢNG CÁCH
                        ap_pos = AP_POSITIONS.get(dpid)
                        if not ap_pos:
                            continue
                        
                        distance = self._calculate_distance(client_pos, ap_pos)
                        
                        if distance > AP_RANGE:
                            continue
                        
                        ap_load = self.ap_info[dpid]['clients']
                        if ap_load < min_load:
                            best_ap = dpid
                            min_load = ap_load
                    
                    # Trigger roaming
                    if best_ap and best_ap != current_ap:
                        self.pending_reconnects.append({
                            'mac': mac,
                            'target_ap': best_ap,
                            'reason': f'Poor RSSI ({current_rssi} dBm)',
                            'position': client_pos
                        })
                        print(f" Auto roaming triggered: {mac} -> AP {best_ap}")
    
    def check_load_balancing_needed(self):
        """Kiểm tra và thực hiện load balancing định kỳ"""
        with self.lock:
            for dpid in self.ap_info.keys():
                current_load = self.ap_info[dpid]['clients']
                if current_load > MAX_CLIENTS_PER_AP:
                    print(f"\n⚠️  Periodic check: AP{dpid} overloaded ({current_load}/{MAX_CLIENTS_PER_AP})")
                    self._trigger_load_balancing(dpid)

# ============================================================================
# RYU CONTROLLER APP
# ============================================================================
class WiFiLoadBalancerController(app_manager.RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]
    _CONTEXTS = {'wsgi': WSGIApplication}

    def __init__(self, *args, **kwargs):
        super(WiFiLoadBalancerController, self).__init__(*args, **kwargs)
        
        self.state = NetworkState()
        
        # Register REST API
        wsgi = kwargs['wsgi']
        wsgi.register(WiFiRESTController, {'controller': self})
        
        # Start monitoring thread
        self.monitor_thread = hub.spawn(self._monitor)
        
        print("\n" + "="*70)
        print(" SDN WiFi Load Balancer Controller Started")
        print("="*70)
        print(" Dashboard: http://localhost:5000")
        print(" REST API: http://localhost:8080")
        print(f" Valid APs: {VALID_AP_DPIDS}")
        print(f" AP Range: {AP_RANGE}m")
        print(f" Max Clients per AP: {MAX_CLIENTS_PER_AP}")
        print("="*70 + "\n")
    
    # ========================================================================
    # OPENFLOW EVENT HANDLERS
    # ========================================================================
    
    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_features_handler(self, ev):
        """Xử lý khi switch/AP kết nối"""
        datapath = ev.msg.datapath
        ofproto = datapath.ofproto
        parser = datapath.ofproto_parser
        dpid = datapath.id
        
        self.state.datapaths[dpid] = datapath
        
        # Chỉ track AP hợp lệ
        if self.state.is_valid_ap(dpid):
            self.state.update_ap_info(dpid)
            print(f" AP connected: DPID={dpid}")
        else:
            print(f" Switch connected: DPID={dpid} (OVS)")
        
        self.state.mac_to_port.setdefault(dpid, {})
        
        # Install table-miss flow entry
        match = parser.OFPMatch()
        actions = [parser.OFPActionOutput(ofproto.OFPP_CONTROLLER, ofproto.OFPCML_NO_BUFFER)]
        self.add_flow(datapath, PRIORITY_LOW, match, actions)
    
    @set_ev_cls(ofp_event.EventOFPStateChange, [MAIN_DISPATCHER, DEAD_DISPATCHER])
    def state_change_handler(self, ev):
        """Xử lý khi switch/AP disconnect"""
        datapath = ev.datapath
        if ev.state == MAIN_DISPATCHER:
            if datapath.id not in self.state.datapaths:
                self.state.datapaths[datapath.id] = datapath
                self.state.update_ap_info(datapath.id)
        elif ev.state == DEAD_DISPATCHER:
            if datapath.id in self.state.datapaths:
                if self.state.is_valid_ap(datapath.id):
                    print(f" AP disconnected: DPID={datapath.id}")
                    self.state.remove_ap(datapath.id)
                del self.state.datapaths[datapath.id]
    
    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_in_handler(self, ev):
        """Xử lý packet-in"""
        msg = ev.msg
        datapath = msg.datapath
        ofproto = datapath.ofproto
        parser = datapath.ofproto_parser
        in_port = msg.match['in_port']
        dpid = datapath.id
        
        pkt = packet.Packet(msg.data)
        eth = pkt.get_protocol(ethernet.ethernet)
        
        if eth.ethertype == 0x88cc:  # LLDP
            return
        
        dst = eth.dst
        src = eth.src
        
        # Học IP address từ ARP hoặc IP packet
        arp_pkt = pkt.get_protocol(arp.arp)
        if arp_pkt:
            self.state.learn_ip_from_packet(arp_pkt.src_mac, arp_pkt.src_ip)
            self.state.learn_ip_from_packet(arp_pkt.dst_mac, arp_pkt.dst_ip)
        
        ip_pkt = pkt.get_protocol(ipv4.ipv4)
        if ip_pkt:
            self.state.learn_ip_from_packet(src, ip_pkt.src)
            self.state.learn_ip_from_packet(dst, ip_pkt.dst)
        
        # Học MAC address
        self.state.mac_to_port.setdefault(dpid, {})
        self.state.mac_to_port[dpid][src] = in_port
        
        # Xác định output port
        if dst in self.state.mac_to_port[dpid]:
            out_port = self.state.mac_to_port[dpid][dst]
        else:
            out_port = ofproto.OFPP_FLOOD
        
        actions = [parser.OFPActionOutput(out_port)]
        
        # Install flow nếu biết đích
        if out_port != ofproto.OFPP_FLOOD:
            match = parser.OFPMatch(in_port=in_port, eth_dst=dst, eth_src=src)
            self.add_flow(datapath, PRIORITY_MEDIUM, match, actions, 
                         idle_timeout=IDLE_TIMEOUT, hard_timeout=HARD_TIMEOUT)
        
        # Gửi packet ra
        data = None
        if msg.buffer_id == ofproto.OFP_NO_BUFFER:
            data = msg.data
        
        out = parser.OFPPacketOut(
            datapath=datapath, buffer_id=msg.buffer_id,
            in_port=in_port, actions=actions, data=data
        )
        datapath.send_msg(out)
    
    # ========================================================================
    # HELPER FUNCTIONS
    # ========================================================================
    
    def add_flow(self, datapath, priority, match, actions, idle_timeout=0, hard_timeout=0):
        """Thêm flow entry"""
        ofproto = datapath.ofproto
        parser = datapath.ofproto_parser
        
        inst = [parser.OFPInstructionActions(ofproto.OFPIT_APPLY_ACTIONS, actions)]
        mod = parser.OFPFlowMod(
            datapath=datapath, priority=priority,
            match=match, instructions=inst,
            idle_timeout=idle_timeout, hard_timeout=hard_timeout
        )
        datapath.send_msg(mod)
    
    def _monitor(self):
        """Thread giám sát và thu thập thống kê"""
        while True:
            # Thu thập port statistics
            for dpid, datapath in list(self.state.datapaths.items()):
                if self.state.is_valid_ap(dpid):
                    self._request_stats(datapath)
            
            # Kiểm tra roaming (RSSI-based)
            self.state.check_roaming_needed()
            
            # ✅ Kiểm tra load balancing định kỳ
            self.state.check_load_balancing_needed()
            
            hub.sleep(CHECK_INTERVAL)
    
    def _request_stats(self, datapath):
        """Yêu cầu statistics từ switch"""
        parser = datapath.ofproto_parser
        req = parser.OFPPortStatsRequest(datapath, 0, datapath.ofproto.OFPP_ANY)
        datapath.send_msg(req)
    
    @set_ev_cls(ofp_event.EventOFPPortStatsReply, MAIN_DISPATCHER)
    def port_stats_reply_handler(self, ev):
        """Xử lý port statistics"""
        dpid = ev.msg.datapath.id
        
        if not self.state.is_valid_ap(dpid) or dpid not in self.state.ap_info:
            return
        
        ports = {}
        for stat in ev.msg.body:
            ports[stat.port_no] = {
                'rx_bytes': stat.rx_bytes,
                'tx_bytes': stat.tx_bytes,
                'rx_packets': stat.rx_packets,
                'tx_packets': stat.tx_packets
            }
        
        self.state.ap_info[dpid]['port_stats'] = ports

# ============================================================================
# REST API CONTROLLER
# ============================================================================
class WiFiRESTController(ControllerBase):
    def __init__(self, req, link, data, **config):
        super(WiFiRESTController, self).__init__(req, link, data, **config)
        self.controller = data['controller']
    
    @route('load', '/load_status', methods=['GET'])
    def get_load_status(self, req, **kwargs):
        """API: Lấy trạng thái load của các AP"""
        body = json.dumps(self.controller.state.ap_info)
        return Response(content_type='application/json; charset=UTF-8', text=body)
    
    @route('host', '/host_status', methods=['GET'])
    def get_host_status(self, req, **kwargs):
        """API: Lấy trạng thái các host/client"""
        hosts = []
        for mac, info in self.controller.state.client_state.items():
            ap_dpid = info['ap']
            port = 1  # wireless port
            
            # Lấy traffic stats
            rx_bytes = 0
            tx_bytes = 0
            if ap_dpid in self.controller.state.ap_info:
                port_stats = self.controller.state.ap_info[ap_dpid].get('port_stats', {})
                if port in port_stats:
                    rx_bytes = port_stats[port].get('rx_bytes', 0)
                    tx_bytes = port_stats[port].get('tx_bytes', 0)
            
            hosts.append({
                'mac': mac,
                'ip': info.get('ip', 'Unknown'),
                'ap': ap_dpid,
                'port': port,
                'rssi': info['rssi'],
                'rx_bytes': rx_bytes,
                'tx_bytes': tx_bytes
            })
        
        body = json.dumps(hosts)
        return Response(content_type='application/json; charset=UTF-8', text=body)
    
    @route('perf', '/performance_metrics', methods=['GET'])
    def get_performance_metrics(self, req, **kwargs):
        """API: Lấy performance metrics"""
        total_clients = len(self.controller.state.client_state)
        ap_load = {dpid: info['clients'] for dpid, info in self.controller.state.ap_info.items()}
        
        metrics = {
            'total_clients': total_clients,
            'ap_load': ap_load,
            'roaming_events': self.controller.state.roaming_events
        }
        
        body = json.dumps(metrics)
        return Response(content_type='application/json; charset=UTF-8', text=body)
    
    @route('update', '/update_client_state', methods=['POST'])
    def update_client_state(self, req, **kwargs):
        """API: Cập nhật trạng thái client từ Mininet"""
        try:
            data = json.loads(req.body.decode('utf-8'))
            mac = data['mac']
            dpid = data['dpid']
            rssi = data['rssi']
            position = tuple(data['position'])
            
            print(f"[API] Received update: MAC={mac}, DPID={dpid}, RSSI={rssi}, Position={position}")
            
            self.controller.state.update_client_state(mac, dpid, rssi, position)
            
            # Verify update thành công
            client_info = self.controller.state.client_state.get(mac, {})
            print(f"[API] Client state after update: {client_info}")
            
            return Response(status=200, content_type='application/json; charset=UTF-8', 
                          text=json.dumps({'status': 'ok', 'mac': mac, 'ap': dpid}))
        except Exception as e:
            print(f"[API] Error updating client state: {e}")
            return Response(status=400, content_type='application/json; charset=UTF-8',
                          text=json.dumps({'error': str(e)}))
    
    @route('reconnect', '/get_pending_reconnects', methods=['GET'])
    def get_pending_reconnects(self, req, **kwargs):
        """API: Lấy danh sách client cần reconnect (cho failover)"""
        tasks = list(self.controller.state.pending_reconnects)
        self.controller.state.pending_reconnects.clear()
        
        body = json.dumps(tasks)
        return Response(content_type='application/json; charset=UTF-8', text=body)

