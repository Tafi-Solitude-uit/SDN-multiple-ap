from flask import Flask, render_template_string, jsonify
import requests

app = Flask(__name__)

HTML_TEMPLATE = '''
<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8">
  <title>SDN AP Monitor</title>
  <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
  <style>
    body { font-family: Arial, sans-serif; margin: 20px; background: #f5f5f5; }
    .container { max-width: 1400px; margin: 0 auto; background: white; padding: 20px; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1); }
    h2 { color: #333; border-bottom: 3px solid #4CAF50; padding-bottom: 10px; }
    h3 { color: #555; margin-top: 30px; }
    table { width: 100%; border-collapse: collapse; margin-top: 20px; }
    th, td { border: 1px solid #ddd; padding: 12px; text-align: left; }
    th { background-color: #4CAF50; color: white; font-weight: bold; }
    tr:nth-child(even) { background-color: #f9f9f9; }
    tr:hover { background-color: #f5f5f5; }
    .section { margin-bottom: 40px; }
    .last-updated { color: #666; font-style: italic; font-size: 0.9em; }
    .metric-list { list-style: none; padding: 0; }
    .metric-list li { padding: 8px; margin: 5px 0; background: #f0f0f0; border-radius: 4px; }
    .metric-list b { color: #4CAF50; }
    .no-data { text-align: center; color: #999; padding: 20px; font-style: italic; }
    .roaming-event { margin-left: 20px; padding: 5px; background: #e3f2fd; border-left: 3px solid #2196F3; }
    .status-ok { color: #4CAF50; font-weight: bold; }
    .status-warn { color: #FF9800; font-weight: bold; }
  </style>
</head>
<body>
  <div class="container">
    <h2>📡 SDN WiFi Load Balancer - Dashboard</h2>
    <p class="last-updated">Lần cập nhật: <span id="lastUpdated">--</span></p>

    <div class="section">
      <h3>📢 Trạng thái chi tiết từng AP</h3>
      <table id="apTable">
        <thead><tr>
          <th>AP ID</th>
          <th>Thời gian kết nối</th>
          <th>Số Client</th>
          <th>MAC Clients</th>
          <th>Total Rx</th>
          <th>Total Tx</th>
        </tr></thead>
        <tbody></tbody>
      </table>
    </div>

    <div class="section">
      <h3>📊 Biểu đồ số client theo AP</h3>
      <canvas id="apChart" width="800" height="300"></canvas>
    </div>

    <div class="section">
      <h3>💥 Tài nguyên sử dụng của từng host</h3>
      <table id="hostTable">
        <thead><tr>
          <th>MAC Host</th>
          <th>IP Host</th>
          <th>AP (DPID)</th>
          <th>Port</th>
          <th>Rx Bytes</th>
          <th>Tx Bytes</th>
          <th>RSSI</th>
        </tr></thead>
        <tbody></tbody>
      </table>
    </div>

    <div class="section">
      <h3>📈 Đánh giá hiệu suất hệ thống</h3>
      <ul id="perfMetrics" class="metric-list"></ul>
    </div>
  </div>

  <script>
    const chart = new Chart(document.getElementById('apChart').getContext('2d'), {
      type: 'bar',
      data: {
        labels: [],
        datasets: [{
          label: 'Số Client kết nối',
          data: [],
          backgroundColor: 'rgba(76, 175, 80, 0.7)',
          borderColor: 'rgba(76, 175, 80, 1)',
          borderWidth: 2
        }]
      },
      options: {
        responsive: true,
        scales: {
          y: {
            beginAtZero: true,
            ticks: { stepSize: 1 }
          }
        }
      }
    });

    function formatBytes(bytes) {
      if (bytes === 0) return '0 Bytes';
      const k = 1024;
      const sizes = ['Bytes', 'KB', 'MB', 'GB'];
      const i = Math.floor(Math.log(bytes) / Math.log(k));
      return Math.round(bytes / Math.pow(k, i) * 100) / 100 + ' ' + sizes[i];
    }

    function fetchData() {
      fetch('/api/full_status')
        .then(res => res.json())
        .then(data => {
          if (data.error) throw new Error(data.error);

          const load = data.load;
          const host = data.host;
          const perf = data.perf;

          document.getElementById('lastUpdated').textContent = new Date().toLocaleString('vi-VN');

          // AP Table - CHỈ HIỂN THỊ 3 AP
          const labels = [], values = [];
          const apTbody = document.querySelector('#apTable tbody');
          apTbody.innerHTML = '';
          
          // Luôn hiển thị 3 AP (kể cả khi down)
          const allAPs = {'1': null, '2': null, '3': null};
          
          // Merge với data thực tế
          Object.entries(load).forEach(([dpid, info]) => {
            if (dpid === '1' || dpid === '2' || dpid === '3') {
              allAPs[dpid] = info;
            }
          });
          
          for (const [dpid, info] of Object.entries(allAPs)) {
            if (info === null) {
              // AP bị down
              const row = document.createElement('tr');
              row.style.opacity = '0.5';
              row.style.backgroundColor = '#ffe0e0';
              row.innerHTML = `
                <td><strong>AP ${dpid}</strong> <span style="color:red;">⚠️ OFFLINE</span></td>
                <td>--</td>
                <td>0</td>
                <td><span style="color: #999;">AP không khả dụng</span></td>
                <td>0 Bytes</td>
                <td>0 Bytes</td>
              `;
              apTbody.appendChild(row);
            } else {
              labels.push('AP ' + dpid);
              values.push(info.clients);
              const row = document.createElement('tr');
              const rx = Object.values(info.port_stats).reduce((s, p) => s + (p.rx_bytes || 0), 0);
              const tx = Object.values(info.port_stats).reduce((s, p) => s + (p.tx_bytes || 0), 0);
              
              const macList = info.mac_table.length > 0 
                ? info.mac_table.join('<br>') 
                : '<span style="color: #999;">Không có client</span>';
              
              row.innerHTML = `
                <td><strong>AP ${dpid}</strong></td>
                <td>${info.last_seen}</td>
                <td><strong class="status-ok">${info.clients}</strong></td>
                <td>${macList}</td>
                <td>${formatBytes(rx)}</td>
                <td>${formatBytes(tx)}</td>
              `;
              apTbody.appendChild(row);
            }
          }

          chart.data.labels = labels;
          chart.data.datasets[0].data = values;
          chart.update();

          // Host Table
          const hostTbody = document.querySelector('#hostTable tbody');
          hostTbody.innerHTML = '';
          
          if (host.length === 0) {
            hostTbody.innerHTML = '<tr><td colspan="7" class="no-data">Chưa có client nào kết nối</td></tr>';
          } else {
            host.forEach(h => {
              const row = document.createElement('tr');
              const rssiClass = h.rssi > -60 ? 'status-ok' : (h.rssi > -70 ? 'status-warn' : '');
              
              // Derive IP từ MAC nếu Unknown
              let displayIP = h.ip;
              if (displayIP === 'Unknown' && h.mac) {
                const macParts = h.mac.split(':');
                const lastByte = parseInt(macParts[macParts.length - 1], 16);
                if (lastByte >= 1 && lastByte <= 9) {
                  displayIP = `10.0.0.${lastByte}`;
                }
              }
              
              row.innerHTML = `
                <td><code>${h.mac}</code></td>
                <td><strong>${displayIP}</strong></td>
                <td>AP ${h.ap}</td>
                <td>${h.port}</td>
                <td>${formatBytes(h.rx_bytes)}</td>
                <td>${formatBytes(h.tx_bytes)}</td>
                <td class="${rssiClass}">${h.rssi} dBm</td>
              `;
              hostTbody.appendChild(row);
            });
          }

          // Performance Metrics
          const perfList = document.querySelector('#perfMetrics');
          perfList.innerHTML = `
            <li>Tổng số client: <b>${perf.total_clients}</b></li>
            <li>Phân bố tải AP: <b>${JSON.stringify(perf.ap_load)}</b></li>
          `;
          
          if (perf.roaming_events && perf.roaming_events.length > 0) {
            perfList.innerHTML += '<li><strong>Sự kiện roaming gần nhất:</strong></li>';
            perf.roaming_events.forEach(ev => {
              const time = new Date(ev.time * 1000).toLocaleTimeString('vi-VN');
              perfList.innerHTML += `
                <li class="roaming-event">
                  🔄 Client <code>${ev.mac}</code> chuyển từ AP ${ev.from_ap} sang AP ${ev.to_ap} 
                  (RSSI: ${ev.rssi} dBm) lúc ${time}
                </li>
              `;
            });
          } else {
            perfList.innerHTML += '<li>Chưa có sự kiện roaming nào</li>';
          }
        })
        .catch(err => {
          console.error('Error:', err);
          alert("⚠️ Không thể tải dữ liệu từ controller: " + err.message);
        });
    }

    fetchData();
    setInterval(fetchData, 2000);
  </script>
</body>
</html>
'''

@app.route('/')
def index():
    return render_template_string(HTML_TEMPLATE)

@app.route('/api/full_status')
def api_full_status():
    try:
        load = requests.get('http://localhost:8080/load_status', timeout=5).json()
        host = requests.get('http://localhost:8080/host_status', timeout=5).json()
        perf = requests.get('http://localhost:8080/performance_metrics', timeout=5).json()
        return jsonify({"load": load, "host": host, "perf": perf})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    app.run(debug=True, port=5000)

