"""
Measurement functions: latency (ping), PDR (ping), bandwidth (iperf3).
"""

import re
import sys
import time
from mininet.log import info, error

from .config import (
    LATENCY_NUM_PINGS,
    PDR_NUM_PACKETS,
    IPERF3_TEST_DURATION_SECONDS,
    IPERF3_SERVER_SETTLE_TIME,
    IPERF3_MAX_RETRIES,
    IPERF3_RETRY_DELAY,
    IPERF3_PARALLEL_STREAMS,
    IPERF3_TCP_WINDOW_SIZE,
    IPERF3_UDP_LENGTH,
    IPERF3_REPORT_INTERVAL,
    IPERF3_SHOW_PROGRESS,
    MAX_PORT_WAIT,
    MAX_PROCESS_WAIT,
    PORT_CHECK_INTERVAL,
    PROCESS_CHECK_INTERVAL,
    METRIC_DELAY_BETWEEN_MEASUREMENTS,
    BANDWIDTH_USE_TCP,
)

from .utils import (
    wait_for_port_open,
    wait_for_process_stopped,
)


# --- iperf3 helper ---


def _kill_iperf3(node) -> None:
    """Kill any running iperf3 processes on node."""
    node.cmd('pkill -9 -f iperf3 > /dev/null 2>&1')


# --- IPv6 helpers ---


def _is_ipv6(ip_address):
    """IPv6 addresses contain colons."""
    return ':' in ip_address


def _get_ping_command(target_ip):
    """Return 'ping -6' for IPv6, 'ping' for IPv4."""
    return 'ping -6' if _is_ipv6(target_ip) else 'ping'


# --- Latency ---


def _parse_latency_from_ping(result):
    """Extract avg RTT from ping output. Returns None if can't parse."""
    patterns = [
        r'min/avg/max.*?/([\d.]+)/',
        r'avg = ([\d.]+)',
        r'rtt min/avg/max/mdev = [\d.]+/([\d.]+)/',
    ]
    for pattern in patterns:
        match = re.search(pattern, result)
        if match:
            return float(match.group(1))
    return None


def measure_latency(source_node, target_ip, num_pings=LATENCY_NUM_PINGS):
    """Measure RTT using ping. Returns avg latency in ms, or -1 on failure."""
    ip_version = "IPv6" if _is_ipv6(target_ip) else "IPv4"
    info(f'*** Measuring latency ({ip_version}): {source_node.name} -> {target_ip}\n')

    ping_base = _get_ping_command(target_ip)
    ping_cmd = f'{ping_base} -c {num_pings} {target_ip}'
    result = source_node.cmd(ping_cmd)

    latency = _parse_latency_from_ping(result)

    if latency is not None:
        info(f'***   Average latency: {latency:.2f} ms\n')
        return latency
    else:
        info('***   Could not parse latency from ping output\n')
        return -1


# --- PDR ---


def _parse_pdr_from_ping(result, num_packets):
    """Parse ping output to get packet delivery stats."""
    received = 0
    loss = 0

    for pattern in [r'(\d+) received', r'(\d+) packets received']:
        match = re.search(pattern, result)
        if match:
            received = int(match.group(1))
            break

    loss_match = re.search(r'([\d.]+)% packet loss', result)
    if loss_match:
        loss = round(float(loss_match.group(1)))
        if received == 0:
            received = num_packets - int(num_packets * loss / 100)

    pdr = (received / num_packets * 100) if num_packets > 0 else 0

    return {
        'pdr': pdr,
        'sent': num_packets,
        'received': received,
        'loss': loss,
    }


def measure_pdr(source_node, target_ip, num_packets=PDR_NUM_PACKETS):
    """Measure packet delivery ratio. Returns dict with pdr/sent/received/loss."""
    ip_version = "IPv6" if _is_ipv6(target_ip) else "IPv4"
    info(f'*** Measuring PDR ({ip_version}): {source_node.name} -> {target_ip}\n')

    ping_base = _get_ping_command(target_ip)
    ping_cmd = f'{ping_base} -c {num_packets} -i 0.1 {target_ip}'
    result = source_node.cmd(ping_cmd)

    pdr_data = _parse_pdr_from_ping(result, num_packets)

    info(f"***   PDR: {pdr_data['pdr']:.2f}% ({pdr_data['received']}/{pdr_data['sent']} packets)\n")

    return pdr_data


# --- Bandwidth ---


def _parse_bandwidth_line(line):
    """Extract bandwidth in Mbps from a single iperf3 output line. Returns None if not found."""
    GBITS_TO_MBITS = 1000
    KBITS_TO_MBITS = 0.001

    match = re.search(r'(\d+\.?\d*)\s+(G|M|K)bits/sec', line, re.IGNORECASE)
    if not match:
        return None

    value = float(match.group(1))
    unit = match.group(2).upper()
    if unit == 'G':
        return value * GBITS_TO_MBITS
    elif unit == 'K':
        return value * KBITS_TO_MBITS
    return value


def _parse_bandwidth_from_iperf3(result):
    """Extract bandwidth from iperf3 output. Returns Mbps or None.
    With parallel streams (-P), iperf3 prints per-stream and a SUM line; we use the
    aggregate (SUM or maximum of receiver lines) so the reported value is total throughput.
    """
    receiver_bandwidths = []
    for line in result.split('\n'):
        if 'receiver' in line.lower():
            bw = _parse_bandwidth_line(line)
            if bw is not None:
                receiver_bandwidths.append(bw)
    if receiver_bandwidths:
        return max(receiver_bandwidths)

    for line in result.split('\n'):
        if 'bits/sec' in line.lower():
            bw = _parse_bandwidth_line(line)
            if bw is not None:
                return bw
    return None


def _run_iperf3_with_progress(source_node, iperf_cmd):
    """Run iperf3 client via popen and stream stdout to terminal; return full output for parsing."""
    result_lines = []
    try:
        proc = source_node.popen(iperf_cmd, shell=True)
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            decoded = line.decode('utf-8', errors='replace')
            result_lines.append(decoded)
            sys.stdout.write(decoded)
            sys.stdout.flush()
        proc.wait()
    except Exception as e:
        error(f'*** iperf3 progress run failed: {e}\n')
    return ''.join(result_lines)


def _start_iperf3_server(target_node, ipv6_flag):
    """Start iperf3 server in daemon mode and wait until it is ready."""
    _kill_iperf3(target_node)
    wait_for_process_stopped(
        target_node,
        'iperf3',
        max_wait=MAX_PROCESS_WAIT,
        interval=PROCESS_CHECK_INTERVAL,
    )
    target_node.cmd(f'iperf3 {ipv6_flag} -s -D > /dev/null 2>&1')
    wait_for_port_open(
        target_node,
        5201,
        max_wait=MAX_PORT_WAIT,
        interval=PORT_CHECK_INTERVAL,
    )
    time.sleep(IPERF3_SERVER_SETTLE_TIME)


def measure_bandwidth(
    source_node,
    target_node,
    target_ip,
    duration=IPERF3_TEST_DURATION_SECONDS,
    use_tcp=False,
):
    """Run iperf3 between nodes to measure bandwidth. Returns Mbps or -1."""
    ip_version = "IPv6" if _is_ipv6(target_ip) else "IPv4"
    ipv6_flag = '-6' if _is_ipv6(target_ip) else ''
    protocol = "TCP" if use_tcp else "UDP"

    info(f'*** Measuring bandwidth ({ip_version}, {protocol}): {source_node.name} -> {target_node.name}\n')

    _kill_iperf3(target_node)
    _kill_iperf3(source_node)

    args = ['iperf3']
    if not use_tcp:
        # UDP: unlimited rate, larger datagrams reduce per-packet overhead
        args.extend(['-u', '-b', '0', '-l', str(IPERF3_UDP_LENGTH)])
    else:
        # TCP: larger window for high bandwidth-delay product
        args.extend(['-w', IPERF3_TCP_WINDOW_SIZE])
    if IPERF3_PARALLEL_STREAMS > 1:
        args.extend(['-P', str(IPERF3_PARALLEL_STREAMS)])
    if IPERF3_REPORT_INTERVAL > 0:
        args.extend(['-i', str(IPERF3_REPORT_INTERVAL)])
    if ipv6_flag:
        args.append(ipv6_flag)
    args.extend(['-c', target_ip, '-t', str(duration), '-f', 'm'])
    iperf_cmd = ' '.join(args)

    # start server and run client (with retries on transient failures)
    bandwidth = None
    result = ''
    for attempt in range(1, IPERF3_MAX_RETRIES + 1):
        _start_iperf3_server(target_node, ipv6_flag)

        if IPERF3_SHOW_PROGRESS:
            result = _run_iperf3_with_progress(source_node, iperf_cmd)
        else:
            result = source_node.cmd(iperf_cmd)
        bandwidth = _parse_bandwidth_from_iperf3(result)
        if bandwidth is not None:
            break

        if attempt < IPERF3_MAX_RETRIES:
            info(f'***   iperf3 attempt {attempt}/{IPERF3_MAX_RETRIES} failed, retrying...\n')
            time.sleep(IPERF3_RETRY_DELAY)

    _kill_iperf3(target_node)

    if bandwidth is not None:
        info(f'***   Bandwidth: {bandwidth:.2f} Mbits/sec\n')
        return bandwidth
    else:
        info('***   Could not parse bandwidth from iperf3 output\n')
        if 'error' in result.lower() or 'refused' in result.lower():
            info(f'***   iperf3 error: {result[:200]}\n')
        return -1


# --- Combined ---


def run_all_measurements(topo, protocol, target_ip=None):
    """Run latency, PDR, bandwidth between first and last nodes.
    Pass target_ip to override the default IPv4 (needed for IPv6 protocols).
    """
    info(f'\n*** Running measurements for {protocol}\n')

    source_node = topo.get_first_node()
    target_node = topo.get_last_node()

    if target_ip is None:
        _, target_ip = topo.get_first_last_ips()

    results = {}

    results['latency'] = measure_latency(source_node, target_ip)
    time.sleep(METRIC_DELAY_BETWEEN_MEASUREMENTS)

    results['pdr'] = measure_pdr(source_node, target_ip)
    time.sleep(METRIC_DELAY_BETWEEN_MEASUREMENTS)

    results['bandwidth'] = measure_bandwidth(
        source_node,
        target_node,
        target_ip,
        use_tcp=BANDWIDTH_USE_TCP,
    )

    return results


def check_connectivity(source_node, target_ip, timeout=5):
    """Quick ping to check if target is reachable."""
    ping_base = _get_ping_command(target_ip)
    result = source_node.cmd(f'{ping_base} -c 1 -W {timeout} {target_ip}')
    return '1 received' in result or '1 packets received' in result


def check_connectivity_with_retries(
    source_node,
    target_ip,
    timeout=5,
    retries=3,
    delay_between=2,
):
    """Check connectivity with retries. Use after convergence to tolerate flaky routes."""
    for attempt in range(1, retries + 1):
        if check_connectivity(source_node, target_ip, timeout=timeout):
            return True
        if attempt < retries:
            time.sleep(delay_between)
    return False
