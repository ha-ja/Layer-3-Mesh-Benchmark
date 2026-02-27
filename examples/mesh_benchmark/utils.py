"""
Utility functions for tool/protocol checks, network cleanup, and reactive waits.
"""

import os
import re
import subprocess
import time
from mininet.log import info, error

from .config import (
    COMMON_BIN_PATHS,
    SUPPORTED_PROTOCOLS,
    REQUIRED_TOOLS,
    DOCKER_BASED_PROTOCOLS,
    KIRA_DOCKER_IMAGE
)


# --- Subprocess Helper ---

def _safe_subprocess_run(cmd: list, timeout: int = 2, **kwargs) -> subprocess.CompletedProcess | None:
    """Run subprocess with standard error handling. Returns None on failure."""
    try:
        return subprocess.run(cmd, timeout=timeout, capture_output=True, text=True, **kwargs)
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None


# --- Tool Installation Checks ---

def _check_tool_via_which(tool_name):
    """Try 'which' to find the tool."""
    result = _safe_subprocess_run(['which', tool_name])
    return result is not None and result.returncode == 0 and result.stdout.strip()


def _check_tool_via_paths(tool_name):
    """Look for the tool in common bin paths."""
    for path in COMMON_BIN_PATHS:
        full_path = os.path.join(path, tool_name)
        if os.path.isfile(full_path) and os.access(full_path, os.X_OK):
            return True
    return False


def _check_tool_via_execution(tool_name):
    """Try running the tool with --version."""
    result = _safe_subprocess_run([tool_name, '--version'])
    return result is not None and result.returncode in (0, 1)


def check_tool_installed(tool_name):
    """Check if tool is installed on HOST. Mininet nodes share the host fs."""
    return (
        _check_tool_via_which(tool_name) or
        _check_tool_via_paths(tool_name) or
        _check_tool_via_execution(tool_name)
    )


# --- Docker Checks ---

def check_docker_available():
    """Check if Docker is installed and daemon is running. Returns (ok, msg)."""
    try:
        result = subprocess.run(
            ['docker', '--version'],
            capture_output=True, text=True, timeout=5
        )
        if result.returncode != 0:
            return False, "Docker not installed"

        result = subprocess.run(
            ['docker', 'info'],
            capture_output=True, text=True, timeout=10
        )
        if result.returncode != 0:
            return False, "Docker daemon not running"

        return True, "Docker available"
    except FileNotFoundError:
        return False, "Docker not installed"
    except subprocess.TimeoutExpired:
        return False, "Docker not responding"
    except Exception as e:
        return False, f"Docker error: {e}"


def check_docker_image_exists(image_name):
    """Check if Docker image exists locally."""
    result = _safe_subprocess_run(['docker', 'images', '-q', image_name], timeout=5)
    return result is not None and bool(result.stdout.strip())


# --- Protocol Installation Checks ---

def _check_protocol_via_which(protocol):
    """Try 'which' to find the protocol binary."""
    result = _safe_subprocess_run(['which', protocol])
    return result is not None and result.returncode == 0


def _check_protocol_via_paths(protocol):
    for path in COMMON_BIN_PATHS:
        full_path = os.path.join(path, protocol)
        if os.path.isfile(full_path) and os.access(full_path, os.X_OK):
            return True
    return False


def _check_protocol_via_execution(protocol):
    """Try running with help flag."""
    help_flags = {
        'batmand': '--help',
        'babeld': '-h',
        'olsrd2': '--help'
    }
    help_flag = help_flags.get(protocol, '--help')
    result = _safe_subprocess_run([protocol, help_flag])
    return result is not None and result.returncode in (0, 1)


def check_protocol_installed(protocol):
    """
    Check if protocol is available.
    Host-based: checks for binary. Docker-based: checks for image.
    """
    if protocol not in SUPPORTED_PROTOCOLS:
        return False

    if protocol in DOCKER_BASED_PROTOCOLS:
        docker_ok, _ = check_docker_available()
        if not docker_ok:
            return False
        if protocol == 'kira':
            return check_docker_image_exists(KIRA_DOCKER_IMAGE)
        return False

    return (
        _check_protocol_via_which(protocol) or
        _check_protocol_via_paths(protocol) or
        _check_protocol_via_execution(protocol)
    )


def get_installed_protocols():
    """Return list of protocols that are actually available."""
    protocols = []
    info('*** Checking installed routing protocols\n')

    docker_ok, docker_msg = check_docker_available()

    for protocol in SUPPORTED_PROTOCOLS:
        if protocol in DOCKER_BASED_PROTOCOLS:
            if not docker_ok:
                info(f'*** {protocol} requires Docker ({docker_msg}) - skipped\n')
                continue

            if protocol == 'kira':
                if check_docker_image_exists(KIRA_DOCKER_IMAGE):
                    info(f'*** {protocol} Docker image found - will be tested\n')
                    protocols.append(protocol)
                else:
                    info(f'*** {protocol} Docker image not found - skipped\n')
                    info(f'***   Build with: cd KIRA/kira-rust && sudo make build-image-supervisord\n')
        else:
            if check_protocol_installed(protocol):
                info(f'*** {protocol} is installed - will be tested\n')
                protocols.append(protocol)
            else:
                info(f'*** {protocol} is not installed - will be skipped\n')

    if not protocols:
        error('*** No routing protocols found! Please install at least one:\n')
        error(f'***   Host-based: {", ".join([p for p in SUPPORTED_PROTOCOLS if p not in DOCKER_BASED_PROTOCOLS])}\n')
        error(f'***   Docker-based: {", ".join(DOCKER_BASED_PROTOCOLS)}\n')
        error('***   Run: sudo ./install_mesh_protocols.sh\n')

    return protocols


def verify_required_tools():
    """Check that ping, iperf3, etc. are installed on the host."""
    info('*** Checking required tools on HOST\n')

    all_available = True
    for tool in REQUIRED_TOOLS:
        if check_tool_installed(tool):
            info(f'*** {tool} is available\n')
        else:
            error(f'*** Error: {tool} not found on host. ')
            error(f'Please install: sudo apt-get install {tool}\n')
            all_available = False

    if all_available:
        info('*** All required tools available on HOST\n')

    return all_available


# --- Network Cleanup ---

def cleanup_network():
    """Clean up leftover interfaces from previous runs."""
    info('*** Cleaning up old network interfaces\n')
    try:
        from containernet.clean import Cleanup
        Cleanup.cleanup()
    except Exception as e:
        info(f'*** Cleanup warning: {e}\n')


def cleanup_protocol_processes():
    """
    Kill leftover protocol processes and PID files.
    Stops host-based daemons (batmand, babeld, olsrd2) and any leftover KIRA
    Docker containers. Does not pkill "kira" so the benchmark script is not killed.
    """
    info('*** Cleaning up old protocol processes\n')

    # Kill specific protocol daemons by exact process name, not by -f pattern
    protocol_processes = ['batmand', 'babeld', 'olsrd2']
    for proc_name in protocol_processes:
        _safe_subprocess_run(['pkill', '-9', proc_name], timeout=5)

    # Clean up stale pid/conf/log files
    _safe_subprocess_run(['rm', '-f', '/var/run/babeld.pid'])
    _safe_subprocess_run(['sh', '-c', 'rm -f /tmp/babeld_*.pid'])
    _safe_subprocess_run(['sh', '-c', 'rm -f /tmp/babeld_*.conf'])
    _safe_subprocess_run(['sh', '-c', 'rm -f /tmp/olsrd2_*.log'])

    # Stop leftover KIRA Docker containers (e.g. from a crashed run)
    docker_ok, _ = check_docker_available()
    if docker_ok:
        out = _safe_subprocess_run(
            ['docker', 'ps', '-q', '--filter', f'ancestor={KIRA_DOCKER_IMAGE}'],
            timeout=5
        )
        if out and out.returncode == 0 and out.stdout and out.stdout.strip():
            for cid in out.stdout.strip().split('\n'):
                cid = cid.strip()
                if cid:
                    _safe_subprocess_run(['docker', 'stop', cid], timeout=10)
                    info(f'*** Stopped leftover KIRA container {cid}\n')


# --- Output Sanitisation ---

def strip_ansi(text):
    """Remove ANSI escape sequences from command output.

    Docker containers (and some Mininet nodes) emit escape codes that
    pollute the output of node.cmd().  Stripping them is required before
    any string-based result inspection (e.g. pidof, ip addr show).
    """
    text = re.sub(r'\x1b\[[0-9;?]*[a-zA-Z]', '', text)
    text = re.sub(r'\[\?[0-9;]*[a-zA-Z]', '', text)
    return text


# --- Reactive Wait Functions ---

def wait_for_condition(check_fn, max_wait=30, interval=0.2, description="condition"):
    """Poll check_fn until it returns True or timeout."""
    start = time.time()
    while time.time() - start < max_wait:
        if check_fn():
            elapsed = time.time() - start
            info(f'*** {description} ready after {elapsed:.1f}s\n')
            return elapsed
        time.sleep(interval)
    elapsed = time.time() - start
    info(f'*** {description} timeout after {max_wait}s\n')
    return elapsed


def wait_for_interfaces_up(nodes, max_wait=10, interval=0.2):
    """Wait until all interfaces on all nodes are UP."""
    def check():
        for node in nodes:
            for intf in node.intfNames():
                if intf != 'lo':
                    result = node.cmd(f'cat /sys/class/net/{intf}/operstate 2>/dev/null')
                    if 'up' not in result.lower():
                        return False
        return True
    return wait_for_condition(check, max_wait, interval, "All interfaces UP")


def wait_for_process_running(node, process_name, max_wait=5, interval=0.1):
    """Wait until process is running on node."""
    def check():
        # Use pidof for exact binary name match (avoids matching script arguments)
        # strip_ansi: Docker containers emit escape codes that make output non-empty
        result = strip_ansi(node.cmd(f'pidof {process_name} 2>/dev/null'))
        return bool(result.strip())
    return wait_for_condition(check, max_wait, interval, f"{process_name} running")


def wait_for_process_stopped(node, process_name, max_wait=5, interval=0.1):
    """Wait until process has stopped on node."""
    def check():
        # Use pidof for exact binary name match (avoids matching script arguments)
        # strip_ansi: Docker containers emit escape codes that make output non-empty
        result = strip_ansi(node.cmd(f'pidof {process_name} 2>/dev/null'))
        return not bool(result.strip())
    return wait_for_condition(check, max_wait, interval, f"{process_name} stopped")


def wait_for_port_open(node, port, max_wait=5, interval=0.1):
    """Wait until port is listening on node."""
    def check():
        result = strip_ansi(node.cmd(f'ss -tln 2>/dev/null | grep ":{port} "'))
        return bool(result.strip())
    return wait_for_condition(check, max_wait, interval, f"Port {port} open")
