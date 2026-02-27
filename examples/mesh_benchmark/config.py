"""
Config for the mesh routing benchmark suite.
"""

# Grid: diameter = 2*(side-1), Chain: diameter = nodes-1
DIAMETER_RANGE = [2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24]
# Diameter  Side   Nodes
# 2         2      4 (2×2)
# 4         3      9 (3×3)
# 6         4      16 (4×4)
# 8         5      25 (5×5)
# ...
# 24        13     169 (13×13)

TOPOLOGIES = ['chain', 'grid']
DEFAULT_TOPOLOGY = 'grid'

SUPPORTED_PROTOCOLS = ['batmand', 'babeld', 'olsrd2', 'kira']
DOCKER_BASED_PROTOCOLS = ['kira']
REQUIRED_TOOLS = ['ping', 'iperf3']

KIRA_DOCKER_IMAGE = 'kira:latest'
KIRA_DCMD = '/usr/bin/supervisord -c /etc/supervisord.conf'
KIRA_SYSCTLS = {
    'net.ipv6.conf.default.disable_ipv6': 0,
    'net.ipv6.conf.all.forwarding': 1,
}
KIRA_CONVERGENCE_TIMEOUT = 600
KIRA_CONVERGENCE_CHECK_INTERVAL = 2

DEFAULT_DELAY = '5ms'
DEFAULT_BANDWIDTH = 1000   # 1 Gbit/s in Mbps
DEFAULT_LOSS = 0

# Each interface gets its own IP: 10.0.{node}.{intf+1}/16
# This avoids the multicast binding issues we had with shared IPs
BASE_IP_PREFIX = '10.0.'

IPV6_ULA_PREFIX = 'fd00::'

# These protocols run their measurements over IPv6
IPV6_MEASUREMENT_PROTOCOLS = ['olsrd2', 'babeld', 'kira']

# convergence timeout scales with network size: base + (diameter * per_hop)
CONVERGENCE_TIMEOUT_BASE = 240
CONVERGENCE_TIMEOUT_PER_HOP = 90
CONVERGENCE_PING_TIMEOUT = 10
CONNECTIVITY_CHECK_RETRIES = 6
CONNECTIVITY_CHECK_RETRY_DELAY = 1

MAX_INTERFACE_WAIT = 10
MAX_PROCESS_WAIT = 30
MAX_PORT_WAIT = 15

CONVERGENCE_CHECK_INTERVAL = 1
CONVERGENCE_PROGRESS_INTERVAL = 30
PROCESS_CHECK_INTERVAL = 0.1
PORT_CHECK_INTERVAL = 0.1
INTERFACE_CHECK_INTERVAL = 0.2

METRIC_DELAY_BETWEEN_MEASUREMENTS = 5
IPERF3_TEST_DURATION_SECONDS = 10
IPERF3_SERVER_SETTLE_TIME = 5     # seconds so server and TCP stack are ready (helps under loss/high RTT)
IPERF3_MAX_RETRIES = 6
IPERF3_RETRY_DELAY = 5            # seconds between retries so the path can stabilise

LATENCY_NUM_PINGS = 10
PDR_NUM_PACKETS = 100
# UDP preferred: TCP congestion control would throttle and underreport path capacity
BANDWIDTH_USE_TCP = False  # False = UDP (default), True = TCP

# iperf3 tuning for maximum throughput (UDP: -b 0 -l ... -P ...)
IPERF3_PARALLEL_STREAMS = 4   # parallel connections (-P); helps saturate multi-hop paths
IPERF3_TCP_WINDOW_SIZE = '2M'  # only when BANDWIDTH_USE_TCP=True; socket buffer (-w)
# Must not exceed path MTU/MSS (e.g. 1376) or UDP fragments are dropped; 1350 is safe for IPv6
IPERF3_UDP_LENGTH = 1350
IPERF3_REPORT_INTERVAL = 1    # interval in seconds for progress lines (-i); 0 = default
IPERF3_SHOW_PROGRESS = True   # stream iperf3 output to terminal so progress is visible

MAX_PARALLEL_WORKERS = 20

COMMON_BIN_PATHS = [
    '/usr/sbin',
    '/usr/bin',
    '/usr/local/sbin',
    '/usr/local/bin',
    '/sbin',
    '/bin'
]

DEFAULT_OUTPUT_DIR = 'results'
RESULTS_JSON_FILENAME = 'benchmark_results.json'
SCHEMA_VERSION = "2.1"

SCALABILITY_PLOT_FILENAME = 'scalability_plot.png'
COMPARISON_PLOT_FILENAME = 'protocol_comparison.png'

# scatter plots (diameter on X-axis)
LATENCY_DIAMETER_PLOT = 'latency_vs_diameter.png'
PDR_DIAMETER_PLOT = 'pdr_vs_diameter.png'
BANDWIDTH_DIAMETER_PLOT = 'bandwidth_vs_diameter.png'
CONNECTIVITY_DIAMETER_PLOT = 'e2e_connectivity_vs_diameter.png'
