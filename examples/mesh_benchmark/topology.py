"""
Mesh topology builder: chain and grid topologies with point-to-point links.
No switches - L3 routing required for multi-hop communication.
"""

import math
from mininet.log import info, error

from .config import (
    DEFAULT_DELAY,
    DEFAULT_BANDWIDTH,
    DEFAULT_LOSS,
    DEFAULT_TOPOLOGY,
    BASE_IP_PREFIX,
    IPV6_ULA_PREFIX,
    KIRA_DOCKER_IMAGE,
    KIRA_DCMD,
    KIRA_SYSCTLS,
)
from .utils import strip_ansi


def _get_non_loopback_interfaces(node) -> list:
    """Return all interfaces except loopback."""
    return [intf for intf in node.intfNames() if intf != 'lo']


def _mac_to_eui64(mac: str) -> str:
    """Turn a MAC into an EUI-64 suffix for IPv6 (flips the U/L bit)."""
    parts = mac.split(':')
    first_byte = int(parts[0], 16) ^ 0x02  # flip universal/local bit
    eui64 = f'{first_byte:02x}{parts[1]}:{parts[2]}ff:fe{parts[3]}:{parts[4]}{parts[5]}'
    return eui64


def _get_ipv6_ula_address(
    node, intf: str, prefix: str = IPV6_ULA_PREFIX
) -> str:
    """Build a ULA address from the interface MAC. Same approach KIRA uses."""
    raw = node.cmd(f"cat /sys/class/net/{intf}/address")
    mac_output = strip_ansi(raw).strip()
    if not mac_output or ':' not in mac_output:
        return None
    eui64 = _mac_to_eui64(mac_output)
    return f'{prefix}{eui64}/64'


def get_link_local_ipv6(node) -> str | None:
    """Return link-local IPv6 (fe80::) for node's first interface. Used for no-connectivity check."""
    intfs = _get_non_loopback_interfaces(node)
    if not intfs:
        return None
    addr = _get_ipv6_ula_address(node, intfs[0], prefix='fe80::')
    if addr is None:
        return None
    return addr.split('/')[0]


def _configure_sysctl(node, settings: dict) -> None:
    """Apply sysctl settings to a node."""
    for key, value in settings.items():
        node.cmd(f'sysctl -w {key}={value} > /dev/null 2>&1')


class MeshTopo:
    """
    Creates mesh topologies with direct links between neighbors.
    Host mode for IPv4 protocols, Docker mode for KIRA (IPv6).
    """

    def __init__(
        self,
        net,
        num_nodes,
        topology=DEFAULT_TOPOLOGY,
        delay=DEFAULT_DELAY,
        bw=DEFAULT_BANDWIDTH,
        loss=DEFAULT_LOSS,
        docker_mode=False,
    ):
        self.net = net
        self.num_nodes = num_nodes
        self.topology = topology
        self.delay = delay
        self.bw = bw
        self.loss = loss
        self.docker_mode = docker_mode
        self.nodes = []
        self.links = []

    @staticmethod
    def _interface_ip(node_idx: int, intf_idx: int) -> str:
        """Give each interface its own IP: 10.0.{node}.{intf+1}/16"""
        return f'{BASE_IP_PREFIX}{node_idx}.{intf_idx + 1}/16'

    @staticmethod
    def _broadcast_for_ip(ip_with_mask):
        """Compute broadcast address from an IP/mask string (e.g. '10.0.0.5/16')."""
        ip_part, mask_str = ip_with_mask.split('/')
        mask = int(mask_str)
        octets = list(map(int, ip_part.split('.')))
        ip_int = (
            (octets[0] << 24)
            | (octets[1] << 16)
            | (octets[2] << 8)
            | octets[3]
        )
        host_bits = 32 - mask
        brd_int = ip_int | ((1 << host_bits) - 1)
        return (
            f'{(brd_int >> 24) & 0xFF}.{(brd_int >> 16) & 0xFF}'
            f'.{(brd_int >> 8) & 0xFF}.{brd_int & 0xFF}'
        )

    def build(self):
        """Create nodes and connect them based on topology type."""
        mode_str = "Docker" if self.docker_mode else "Host"
        info(f'*** Building {self.topology} topology with {self.num_nodes} nodes ({mode_str} mode)\n')

        if self.docker_mode:
            self._create_docker_hosts()
        else:
            self._create_hosts()

        if self.topology == 'chain':
            self._build_chain()
        elif self.topology == 'grid':
            self._build_grid()
        else:
            error(f'*** Unknown topology: {self.topology}\n')
            return

        info(f'*** Created {len(self.nodes)} nodes with {len(self.links)} links\n')

    def _create_hosts(self):
        """Create Mininet hosts (IPs assigned later)."""
        info('*** Adding hosts\n')
        for i in range(1, self.num_nodes + 1):
            node = self.net.addHost(f'node{i}')
            self.nodes.append(node)

    def _create_docker_hosts(self):
        """Create Docker containers with KIRA image."""
        info('*** Adding Docker containers (KIRA)\n')
        for i in range(1, self.num_nodes + 1):
            node = self.net.addDocker(
                f'node{i}',
                dimage=KIRA_DOCKER_IMAGE,
                dcmd=KIRA_DCMD,
                sysctls=KIRA_SYSCTLS,
                ip=None,
                network_mode='none',
            )
            self.nodes.append(node)
            info(f'***   Added Docker container node{i}\n')

    def _add_link(
        self,
        node1,
        node2,
        node1_idx,
        node2_idx,
        intf1_num,
        intf2_num,
    ):
        """Add a direct link between two nodes."""
        from containernet.link import TCLink

        intf1_name = f'node{node1_idx}-eth{intf1_num}'
        intf2_name = f'node{node2_idx}-eth{intf2_num}'

        link = self.net.addLink(
            node1,
            node2,
            intfName1=intf1_name,
            intfName2=intf2_name,
            cls=TCLink,
            delay=self.delay,
            bw=self.bw,
            loss=self.loss,
        )

        # only calculate IPv4 for host mode (not needed for KIRA/Docker)
        if self.docker_mode:
            self.links.append({
                'node1': node1_idx,
                'node2': node2_idx,
                'intf1': intf1_name,
                'intf2': intf2_name,
                'intf1_num': intf1_num,
                'intf2_num': intf2_num,
                'node1_obj': node1,
                'node2_obj': node2,
            })
            info(f'***   Link: node{node1_idx} <-> node{node2_idx} \n')
        else:
            # Collision-free: unique IP per interface (10.0.{node}.{intf+1}/16)
            ip1 = self._interface_ip(node1_idx, intf1_num)
            ip2 = self._interface_ip(node2_idx, intf2_num)

            self.links.append({
                'node1': node1_idx,
                'node2': node2_idx,
                'intf1': intf1_name,
                'intf2': intf2_name,
                'intf1_num': intf1_num,
                'intf2_num': intf2_num,
                'ip1': ip1,
                'ip2': ip2,
                'node1_obj': node1,
                'node2_obj': node2,
            })
            info(f'***   Link: node{node1_idx} ({ip1}) <-> node{node2_idx} ({ip2})\n')

    def _build_chain(self):
        """Build chain: node1 -- node2 -- node3 -- ..."""
        info(f'*** Creating chain links (delay={self.delay}, bw={self.bw}Mbps, loss={self.loss}%)\n')

        intf_count = [0] * self.num_nodes

        for i in range(self.num_nodes - 1):
            node1 = self.nodes[i]
            node2 = self.nodes[i + 1]
            node1_idx = i + 1
            node2_idx = i + 2

            intf1_num = intf_count[i]
            intf2_num = intf_count[i + 1]

            self._add_link(
                node1,
                node2,
                node1_idx,
                node2_idx,
                intf1_num,
                intf2_num,
            )

            intf_count[i] += 1
            intf_count[i + 1] += 1

    def _build_grid(self):
        """
        Build grid topology. Connects to right and bottom neighbors.
        Grid size is ceil(sqrt(num_nodes)).
        """
        info(f'*** Creating grid links (delay={self.delay}, bw={self.bw}Mbps, loss={self.loss}%)\n')

        grid_size = math.ceil(math.sqrt(self.num_nodes))
        info(f'***   Grid size: {grid_size}x{grid_size}\n')

        intf_count = [0] * self.num_nodes

        for i in range(self.num_nodes):
            row = i // grid_size
            col = i % grid_size
            node1 = self.nodes[i]
            node1_idx = i + 1

            # right neighbor
            right_idx = i + 1
            if col < grid_size - 1 and right_idx < self.num_nodes:
                node2 = self.nodes[right_idx]
                node2_idx = right_idx + 1

                intf1_num = intf_count[i]
                intf2_num = intf_count[right_idx]

                self._add_link(
                    node1,
                    node2,
                    node1_idx,
                    node2_idx,
                    intf1_num,
                    intf2_num,
                )

                intf_count[i] += 1
                intf_count[right_idx] += 1

            # bottom neighbor
            bottom_idx = i + grid_size
            if bottom_idx < self.num_nodes:
                node2 = self.nodes[bottom_idx]
                node2_idx = bottom_idx + 1

                intf1_num = intf_count[i]
                intf2_num = intf_count[bottom_idx]

                self._add_link(
                    node1,
                    node2,
                    node1_idx,
                    node2_idx,
                    intf1_num,
                    intf2_num,
                )

                intf_count[i] += 1
                intf_count[bottom_idx] += 1

    def get_first_node(self):
        return self.nodes[0] if self.nodes else None

    def get_last_node(self):
        return self.nodes[-1] if self.nodes else None

    def get_first_last_ips(self):
        """Return (first_ip, last_ip) for end-to-end tests (IPv4)."""
        first_ip = f'{BASE_IP_PREFIX}1.1'
        last_ip = f'{BASE_IP_PREFIX}{self.num_nodes}.1'
        return first_ip, last_ip

    def configure_network(self):
        """Set up IPs after network start. IPv4 per interface, plus IPv6 ULA."""
        if self.docker_mode:
            self.configure_docker_networking()
            return

        info('*** Configuring IP addresses on interfaces\n')

        # Flush auto-assigned IPs and enable IPv6
        for node in self.nodes:
            for intf in _get_non_loopback_interfaces(node):
                node.cmd(f'ip addr flush dev {intf}')
                node.cmd(f'sysctl -w net.ipv6.conf.{intf}.disable_ipv6=0 > /dev/null 2>&1')

        # Set IPv4 addresses with broadcast (batmand needs explicit broadcast)
        for link_info in self.links:
            node1 = link_info['node1_obj']
            node2 = link_info['node2_obj']
            intf1 = link_info['intf1']
            intf2 = link_info['intf2']
            ip1 = link_info['ip1']
            ip2 = link_info['ip2']

            brd1 = self._broadcast_for_ip(ip1)
            brd2 = self._broadcast_for_ip(ip2)

            node1.cmd(f'ip addr add {ip1} broadcast {brd1} dev {intf1}')
            node1.cmd(f'ip link set {intf1} down && ip link set {intf1} up')

            node2.cmd(f'ip addr add {ip2} broadcast {brd2} dev {intf2}')
            node2.cmd(f'ip link set {intf2} down && ip link set {intf2} up')

        # Add IPv6 ULA address on first interface of each node
        # Generate EUI-64 address from MAC (like KIRA)
        for node in self.nodes:
            intfs = _get_non_loopback_interfaces(node)
            if intfs:
                first_intf = intfs[0]
                ipv6_addr = _get_ipv6_ula_address(node, first_intf)
                if ipv6_addr:
                    node.cmd(f'ip -6 addr add {ipv6_addr} dev {first_intf} scope global')

        # Enable IPv6 forwarding for olsrd2/babeld
        for node in self.nodes:
            _configure_sysctl(node, {'net.ipv6.conf.all.forwarding': 1})

    def configure_docker_networking(self):
        """Enable IPv6 on all interfaces. KIRA generates its own ULA addresses."""
        info('*** Configuring Docker container networking (IPv6)\n')

        for node in self.nodes:
            for intf in _get_non_loopback_interfaces(node):
                node.cmd(f'sysctl -w net.ipv6.conf.{intf}.disable_ipv6=0 > /dev/null 2>&1')
                node.cmd(f'ip link set {intf} up')

            _configure_sysctl(node, {'net.ipv6.conf.all.forwarding': 1})

        info('*** Docker containers configured for IPv6\n')
