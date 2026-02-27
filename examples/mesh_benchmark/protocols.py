"""
Protocol management: start/stop batmand, babeld, olsrd2, kira.
"""

import math
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable

from mininet.log import info, error

from .config import (
    MAX_PARALLEL_WORKERS,
    CONVERGENCE_TIMEOUT_BASE,
    CONVERGENCE_TIMEOUT_PER_HOP,
    CONVERGENCE_PING_TIMEOUT,
    MAX_PROCESS_WAIT,
    CONVERGENCE_CHECK_INTERVAL,
    CONVERGENCE_PROGRESS_INTERVAL,
    PROCESS_CHECK_INTERVAL,
    KIRA_CONVERGENCE_TIMEOUT,
    KIRA_CONVERGENCE_CHECK_INTERVAL,
)

from .utils import (
    strip_ansi,
    wait_for_process_running,
    wait_for_process_stopped
)


# flip this to True if olsrd2 misbehaves - logs go to /tmp/olsrd2_*.log
OLSRD2_DEBUG_MODE = False


# --- Network Diameter ---

def calculate_network_diameter(node_count: int, topology: str) -> int:
    """Max hops between any two nodes. Chain: n-1, Grid: 2*(sqrt(n)-1)."""
    if topology == 'chain':
        return node_count - 1
    elif topology == 'grid':
        side = math.ceil(math.sqrt(node_count))
        return 2 * (side - 1)
    else:
        return node_count - 1


def calculate_node_count(diameter: int, topology: str) -> int:
    """Inverse of calculate_network_diameter."""
    if topology == 'chain':
        return diameter + 1
    elif topology == 'grid':
        side = diameter // 2 + 1
        return side * side
    else:
        return diameter + 1


def calculate_convergence_timeout(diameter: int) -> int:
    """Timeout scales with network size: base + (diameter * per_hop)."""
    return CONVERGENCE_TIMEOUT_BASE + (diameter * CONVERGENCE_TIMEOUT_PER_HOP)


# --- Parallel Execution Helper ---

def _execute_parallel(nodes: list, func: Callable, *args, description: str = "operation") -> None:
    """Execute a function on all nodes in parallel with optional extra arguments."""
    with ThreadPoolExecutor(max_workers=min(len(nodes), MAX_PARALLEL_WORKERS)) as executor:
        futures = [executor.submit(func, node, *args) for node in nodes]
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as e:
                error(f'*** Error during {description}: {e}\n')


# --- IP Forwarding ---

def enable_ip_forwarding(node):
    """Enable IPv4 forwarding so node can route packets."""
    node.cmd('sysctl -w net.ipv4.ip_forward=1 > /dev/null 2>&1')


def enable_ip_forwarding_parallel(nodes):
    """Enable forwarding on all nodes in parallel."""
    info('*** Enabling IP forwarding on all nodes\n')
    _execute_parallel(nodes, enable_ip_forwarding, description="IP forwarding")


# --- Protocol Config Files ---

def _create_babeld_config(node):
    """Write babeld config with all non-loopback interfaces."""
    interfaces = node.intfNames()
    config_lines = []

    for intf in interfaces:
        if intf != 'lo':
            config_lines.append(f'interface {intf} type wired')

    config = '\n'.join(config_lines)
    config_file = f'/tmp/babeld_{node.name}.conf'
    node.cmd(f'echo "{config}" > {config_file}')
    return config_file


# Note: OLSRd v2 (OONF) does not require a configuration file.
# Interfaces are passed directly as command-line arguments.


# --- Protocol Start ---

def _start_batmand(node):
    """Start batmand on all interfaces.
    
    -r 3: Install routes to all originators plus subnet routes.
          Without this, batmand won't add routes to the Linux routing table!
    """
    interfaces = node.intfNames()
    intf_list = ' '.join([intf for intf in interfaces if intf != 'lo'])
    node.cmd(f'batmand -r 3 {intf_list} > /dev/null 2>&1 &')


def _start_babeld(node):
    """Start babeld. Needs IPv6 for link-local communication."""
    node.cmd('sysctl -w net.ipv6.conf.all.forwarding=1 > /dev/null 2>&1')

    pid_file = f'/tmp/babeld_{node.name}.pid'
    node.cmd(f'rm -f {pid_file}')
    node.cmd('rm -f /var/run/babeld.pid')

    config_file = _create_babeld_config(node)
    node.cmd(f'babeld -c {config_file} -I {pid_file} > /dev/null 2>&1 &')


def _wait_for_interface_up(node, intf, max_wait=5.0, interval=0.1):
    """Wait until interface is UP. Returns True if UP, False on timeout."""
    start = time.time()
    while time.time() - start < max_wait:
        result = node.cmd(f'cat /sys/class/net/{intf}/operstate 2>/dev/null')
        if 'up' in result.lower():
            return True
        time.sleep(interval)
    return False


def _start_olsrd2(node):
    """Start olsrd2 (OLSRv2/OONF) on all interfaces."""
    # Per-node lockfile - each node has its own lockfile to allow multiple instances
    lockfile = f'/tmp/olsrd2_{node.name}.lock'
    
    # Remove stale lockfile if exists (in case of previous crash)
    # Do NOT use pkill here - it would kill olsrd2 processes on ALL nodes
    # since Mininet nodes share the host filesystem
    node.cmd(f'rm -f {lockfile} 2>/dev/null')

    # Get all non-loopback interfaces
    interfaces = node.intfNames()
    non_lo_interfaces = [intf for intf in interfaces if intf != 'lo']
    
    # Wait for all interfaces to be UP before starting olsrd2
    # This prevents race conditions where olsrd2 starts before interfaces are ready
    interfaces_not_up = []
    for intf in non_lo_interfaces:
        if not _wait_for_interface_up(node, intf, max_wait=5.0, interval=0.1):
            interfaces_not_up.append(intf)
            if OLSRD2_DEBUG_MODE:
                info(f'*** WARNING: Interface {intf} not UP on {node.name}\n')
    
    if interfaces_not_up and OLSRD2_DEBUG_MODE:
        # Log all interface states for debugging
        for intf in non_lo_interfaces:
            state = node.cmd(f'cat /sys/class/net/{intf}/operstate 2>/dev/null').strip()
            info(f'***   {node.name}/{intf}: {state}\n')
    
    intf_list = ' '.join(non_lo_interfaces)
    
    # faster hello/tc timing for lab environment, per-node lockfile
    olsrd2_opts = (
        f'--set=global.lockfile={lockfile} '
        '--set=interface.hello_interval=2.0 '
        '--set=interface.hello_validity=600.0 '
        '--set=olsrv2.tc_interval=4.0 '
        '--set=olsrv2.tc_validity=600.0 '
    )

    if OLSRD2_DEBUG_MODE:
        log_file = f'/tmp/olsrd2_{node.name}.log'
        debug_opts = '--set=log.debug=all --set=log.info=all'
        node.cmd(f'olsrd2 {olsrd2_opts} {debug_opts} {intf_list} > {log_file} 2>&1 &')
        info(f'*** olsrd2 debug log: {log_file}\n')
    else:
        node.cmd(f'olsrd2 {olsrd2_opts} {intf_list} > /dev/null 2>&1 &')


def _start_kira(node):
    """
    KIRA starts via supervisord when container starts.
    Just ensure IPv6 is set up and wait for kirad.
    """
    node.cmd('sysctl -w net.ipv6.conf.all.forwarding=1 > /dev/null 2>&1')
    node.cmd('sysctl -w net.ipv6.conf.default.disable_ipv6=0 > /dev/null 2>&1')
    wait_for_process_running(node, 'kirad', max_wait=10, interval=0.5)


def _stop_kira(node):
    """Stop KIRA and supervisord."""
    node.cmd('pkill -9 kirad 2>/dev/null')
    node.cmd('pkill -9 supervisord 2>/dev/null')
    wait_for_process_stopped(node, 'kirad', max_wait=MAX_PROCESS_WAIT, interval=PROCESS_CHECK_INTERVAL)


def get_ula_ipv6(node):
    """Grab the node's ULA address (fc.../fd...). Returns None if not found."""
    result = node.cmd("ip -6 addr show | grep -E 'inet6 fc|inet6 fd' | grep -v 'fe80' | awk '{print $2}' | head -1")
    result = strip_ansi(result).strip()

    ipv6_pattern = re.compile(r'(fc[0-9a-f:]+|fd[0-9a-f:]+)', re.IGNORECASE)
    match = ipv6_pattern.search(result)

    if match:
        addr = match.group(1).split('/')[0]
        return addr

    return None


def wait_for_kira_convergence(source_node, target_node, max_wait=None, check_interval=None):
    """
    Wait for KIRA to converge: both nodes get ULA addresses and can ping each other.
    Returns (elapsed_time, source_ipv6, target_ipv6).
    """
    from .measurements import check_connectivity

    if max_wait is None:
        max_wait = KIRA_CONVERGENCE_TIMEOUT
    if check_interval is None:
        check_interval = KIRA_CONVERGENCE_CHECK_INTERVAL

    info(f'*** Waiting for KIRA convergence (max {max_wait}s)...\n')

    start = time.time()
    attempts = 0
    last_progress = 0
    source_ipv6 = None
    target_ipv6 = None

    while time.time() - start < max_wait:
        attempts += 1
        elapsed = time.time() - start
        if elapsed - last_progress >= CONVERGENCE_PROGRESS_INTERVAL:
            remaining = max(0, int(max_wait - elapsed))
            info(f'***   ... {int(elapsed)}s elapsed, ~{remaining}s remaining\n')
            last_progress = elapsed

        if source_ipv6 is None:
            source_ipv6 = get_ula_ipv6(source_node)
        if target_ipv6 is None:
            target_ipv6 = get_ula_ipv6(target_node)

        if source_ipv6 and target_ipv6:
            if check_connectivity(source_node, target_ipv6, timeout=CONVERGENCE_PING_TIMEOUT):
                info(f'*** KIRA convergence achieved after {elapsed:.1f}s ({attempts} attempts)\n')
                info(f'***   Source: {source_ipv6}, Target: {target_ipv6}\n')
                return elapsed, source_ipv6, target_ipv6
        else:
            if attempts % 5 == 0:
                info(f'***   Waiting for ULA addresses (src: {source_ipv6}, tgt: {target_ipv6})...\n')

        time.sleep(check_interval)

    elapsed = time.time() - start
    info(f'*** KIRA convergence timeout after {elapsed:.1f}s ({attempts} attempts)\n')
    info(f'***   Final state - Source: {source_ipv6}, Target: {target_ipv6}\n')
    return elapsed, source_ipv6, target_ipv6


# --- Protocol Stop ---

def _cleanup_config_files(node, protocol):
    """Remove temp config and log files."""
    if protocol == 'babeld':
        config_file = f'/tmp/babeld_{node.name}.conf'
        node.cmd(f'rm -f {config_file} > /dev/null 2>&1')
    
    if protocol == 'olsrd2':
        # olsrd2 has no config file, only clean up debug log if it exists
        log_file = f'/tmp/olsrd2_{node.name}.log'
        node.cmd(f'rm -f {log_file} > /dev/null 2>&1')


# --- Public API ---

def configure_protocol(node, protocol):
    """Start routing protocol on a node. Safe to call in parallel."""
    protocol_starters = {
        'batmand': _start_batmand,
        'babeld': _start_babeld,
        'olsrd2': _start_olsrd2,
        'kira': _start_kira
    }

    starter = protocol_starters.get(protocol)
    if starter:
        if protocol != 'kira':
            enable_ip_forwarding(node)

        # For olsrd2, use retry logic to handle potential startup issues
        if protocol == 'olsrd2':
            max_retries = 3
            success = False
            for attempt in range(max_retries):
                starter(node)
                time.sleep(0.5)  # Give process time to start

                # Check if process is running
                result = node.cmd(f'pidof {protocol} 2>/dev/null')
                if result.strip():
                    success = True
                    break

                if attempt < max_retries - 1:
                    info(f'*** Retry {attempt + 1}/{max_retries} for olsrd2 on {node.name}\n')
                    # Clean up lockfile before retry
                    lockfile = f'/tmp/olsrd2_{node.name}.lock'
                    node.cmd(f'rm -f {lockfile} 2>/dev/null')
                    time.sleep(0.2)

            if not success:
                error(f'*** Failed to start olsrd2 on {node.name} after {max_retries} attempts\n')
        else:
            starter(node)

        if protocol != 'kira':
            wait_for_process_running(node, protocol, max_wait=MAX_PROCESS_WAIT, interval=PROCESS_CHECK_INTERVAL)
    else:
        error(f'*** Unknown protocol: {protocol}\n')


def stop_protocol(node, protocol):
    """Stop protocol and flush routes to avoid cross-contamination."""
    if protocol == 'kira':
        _stop_kira(node)
        return

    # Use pkill without -f to avoid killing the benchmark script itself
    # (which has protocol names in its arguments like --protocols olsrd2)
    node.cmd(f'pkill -9 {protocol} > /dev/null 2>&1')
    wait_for_process_stopped(node, protocol, max_wait=MAX_PROCESS_WAIT, interval=PROCESS_CHECK_INTERVAL)
    _flush_all_routes(node)
    _cleanup_config_files(node, protocol)


def _flush_all_routes(node):
    """Flush all non-kernel routes (IPv4 and IPv6). Keeps direct interface routes."""
    # IPv4
    node.cmd('ip route flush proto babel 2>/dev/null')
    node.cmd('ip route flush proto olsr 2>/dev/null')
    node.cmd('ip route flush proto static 2>/dev/null')
    node.cmd('ip route flush proto boot 2>/dev/null')
    node.cmd('ip route flush proto redirect 2>/dev/null')
    # IPv6
    node.cmd('ip -6 route flush proto babel 2>/dev/null')
    node.cmd('ip -6 route flush proto olsr 2>/dev/null')
    node.cmd('ip -6 route flush proto static 2>/dev/null')
    node.cmd('ip -6 route flush proto ra 2>/dev/null')

    # catch routes from batmand and others
    node.cmd("ip route show | grep -v 'proto kernel' | while read r; do ip route del $r 2>/dev/null; done")
    node.cmd("ip route show | grep 'metric [0-9]' | while read r; do ip route del $r 2>/dev/null; done")
    node.cmd("ip route show | grep 'onlink' | while read r; do ip route del $r 2>/dev/null; done")

    # flush neighbor/arp cache
    node.cmd('ip neigh flush all 2>/dev/null')
    node.cmd('ip neigh flush dev all nud all 2>/dev/null')

    for intf in node.intfNames():
        if intf != 'lo':
            node.cmd(f'ip neigh flush dev {intf} 2>/dev/null')

    node.cmd('ip route flush cache 2>/dev/null')
    node.cmd('conntrack -F 2>/dev/null')


def _disable_ip_forwarding(node):
    node.cmd('sysctl -w net.ipv4.ip_forward=0 > /dev/null 2>&1')


def flush_all_routes(nodes):
    """
    Flush routes and disable forwarding on all nodes.
    Used after stopping a protocol (before net.stop()) to leave a clean state.
    """
    info(f'*** Flushing all routes on all nodes\n')

    for node in nodes:
        _disable_ip_forwarding(node)

    for node in nodes:
        _flush_all_routes(node)


def configure_protocol_parallel(nodes, protocol):
    """Start protocol on all nodes in parallel."""
    info(f'*** Configuring {protocol} on all nodes (parallel)\n')
    _execute_parallel(nodes, configure_protocol, protocol, description=f"configuring {protocol}")


def stop_protocol_parallel(nodes, protocol):
    """Stop protocol on all nodes in parallel."""
    info(f'*** Stopping {protocol} on all nodes\n')
    _execute_parallel(nodes, stop_protocol, protocol, description=f"stopping {protocol}")


def wait_for_no_connectivity(source_node, target_ip, max_wait=10, check_interval=0.5):
    """Wait until ping fails (routes fully flushed)."""
    from .measurements import check_connectivity

    start = time.time()

    while time.time() - start < max_wait:
        if not check_connectivity(source_node, target_ip, timeout=1):
            elapsed = time.time() - start
            info(f'*** Routes flushed, no connectivity after {elapsed:.1f}s\n')
            return True
        time.sleep(check_interval)

    info(f'*** Warning: Still have connectivity after {max_wait}s (routes not fully flushed)\n')
    return False


def wait_for_end_to_end_connectivity(source_node, target_ip, protocol, diameter, check_interval=None):
    """
    Wait for routing to converge (ping succeeds).
    Timeout scales with network diameter.
    """
    from .measurements import check_connectivity

    max_wait = calculate_convergence_timeout(diameter)

    if check_interval is None:
        check_interval = CONVERGENCE_CHECK_INTERVAL

    info(f'*** Waiting for {protocol} end-to-end connectivity (diameter={diameter}, max {max_wait}s)...\n')

    start = time.time()
    attempts = 0
    last_progress = 0

    while time.time() - start < max_wait:
        attempts += 1
        elapsed = time.time() - start
        if elapsed - last_progress >= CONVERGENCE_PROGRESS_INTERVAL:
            remaining = max(0, int(max_wait - elapsed))
            info(f'***   ... {int(elapsed)}s elapsed, ~{remaining}s remaining\n')
            last_progress = elapsed
        if check_connectivity(source_node, target_ip, timeout=CONVERGENCE_PING_TIMEOUT):
            elapsed = time.time() - start  # recalculate after successful ping
            info(f'*** Convergence achieved after {elapsed:.1f}s ({attempts} attempts)\n')
            return elapsed
        time.sleep(check_interval)

    elapsed = time.time() - start
    info(f'*** Convergence timeout after {elapsed:.1f}s ({attempts} attempts)\n')
    return elapsed
