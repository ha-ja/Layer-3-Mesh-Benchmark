#!/usr/bin/env python3
"""
Mesh routing benchmark - main entry point.

Usage:
    sudo python3 main.py --topology grid --diameter-range 8
    sudo python3 main.py --topology chain --diameter-range 2 4 6 8
    sudo python3 main.py --protocols kira --diameter-range 4
"""

import argparse
import json
import os
import sys
import time
import traceback
from datetime import datetime

from mininet.log import setLogLevel, info, error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from containernet.net import Containernet

from .config import (
    DEFAULT_TOPOLOGY,
    DEFAULT_DELAY,
    DEFAULT_BANDWIDTH,
    DEFAULT_LOSS,
    DIAMETER_RANGE,
    TOPOLOGIES,
    SUPPORTED_PROTOCOLS,
    DOCKER_BASED_PROTOCOLS,
    IPV6_MEASUREMENT_PROTOCOLS,
    METRIC_DELAY_BETWEEN_MEASUREMENTS,
    CONVERGENCE_PING_TIMEOUT,
    CONNECTIVITY_CHECK_RETRIES,
    CONNECTIVITY_CHECK_RETRY_DELAY,
    DEFAULT_OUTPUT_DIR,
    RESULTS_JSON_FILENAME,
    SCHEMA_VERSION,
    MAX_INTERFACE_WAIT,
    INTERFACE_CHECK_INTERVAL,
    BANDWIDTH_USE_TCP,
)

from .utils import (
    cleanup_network,
    cleanup_protocol_processes,
    get_installed_protocols,
    verify_required_tools,
    wait_for_interfaces_up
)

from .topology import MeshTopo, get_link_local_ipv6

from .protocols import (
    enable_ip_forwarding_parallel,
    configure_protocol_parallel,
    stop_protocol_parallel,
    wait_for_end_to_end_connectivity,
    wait_for_kira_convergence,
    wait_for_no_connectivity,
    flush_all_routes,
    calculate_network_diameter,
    calculate_node_count,
    get_ula_ipv6,
)

from .measurements import (
    run_all_measurements,
    check_connectivity_with_retries,
    measure_latency,
    measure_pdr,
    measure_bandwidth
)

from .visualization import (
    check_matplotlib_available,
    create_scalability_plots,
    create_comparison_plot,
    create_scatter_plots,
    create_box_plots,
    create_comparison_box_plots,
    load_benchmark_results,
    print_results_table,
    print_scalability_results
)
from .statistics import create_statistics_tables


def get_output_dir():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(script_dir, DEFAULT_OUTPUT_DIR)


def save_results_json(results, node_count, topology, delay, bw, loss, output_dir):
    """Append results to benchmark_results.json with scenario metadata."""
    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, RESULTS_JSON_FILENAME)

    if os.path.exists(output_path):
        with open(output_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    else:
        data = {'schema_version': SCHEMA_VERSION, 'scenarios': []}

    diameter = calculate_network_diameter(node_count, topology)

    # Find existing scenario or create new one
    scenario = None
    for s in data['scenarios']:
        if (s['topology'] == topology and
            s['node_count'] == node_count and
            s['network_diameter'] == diameter and
            s['delay'] == delay and
            s['bw'] == bw and
            s['loss'] == loss):
            scenario = s
            break

    if scenario is None:
        scenario = {
            'node_count': node_count,
            'network_diameter': diameter,
            'topology': topology,
            'delay': delay,
            'bw': bw,
            'loss': loss,
            'protocols': {}
        }
        data['scenarios'].append(scenario)

    # Append each protocol's results as a new run
    timestamp = datetime.now().isoformat()
    for protocol, metrics in results.items():
        if protocol not in scenario['protocols']:
            scenario['protocols'][protocol] = {'runs': []}

        # Build run entry from metrics
        run = {'timestamp': timestamp}
        run.update(metrics)

        scenario['protocols'][protocol]['runs'].append(run)

    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)

    info(f'*** Results saved to: {output_path}\n')
    return output_path


def _create_error_result(error_msg, connectivity_time=-1):
    """Create a standardized error result dict."""
    result = {
        'timestamp': datetime.now().isoformat(),
        'latency': -1,
        'pdr': {'pdr': 0, 'sent': 0, 'received': 0, 'loss': 100},
        'bandwidth': -1,
        'end_to_end_connectivity': connectivity_time,
        'error': error_msg
    }
    return result


def _run_host_benchmark(protocol, num_nodes, topology, delay, bw, loss, diameter):
    """Run benchmark for host-based protocol (batmand, babeld, olsrd2)."""
    cleanup_network()
    cleanup_protocol_processes()

    info('*** Creating network (Host mode)\n')
    net = Containernet(controller=None)

    topo = MeshTopo(
        net,
        num_nodes=num_nodes,
        topology=topology,
        delay=delay,
        bw=bw,
        loss=loss,
        docker_mode=False
    )
    topo.build()

    info('*** Starting network\n')
    net.start()

    wait_for_interfaces_up(topo.nodes, max_wait=MAX_INTERFACE_WAIT, interval=INTERFACE_CHECK_INTERVAL)
    topo.configure_network()
    enable_ip_forwarding_parallel(topo.nodes)

    source_node = topo.get_first_node()
    target_node = topo.get_last_node()

    # Get IPv4 addresses - used for connectivity check and (for IPv4 protocols) measurements
    _, ipv4_target = topo.get_first_last_ips()

    # IPv6 protocols query their address after startup
    target_ip = None if protocol in IPV6_MEASUREMENT_PROTOCOLS else ipv4_target

    result = None

    try:
        # Verify clean state: no connectivity before protocol starts
        if not wait_for_no_connectivity(source_node, ipv4_target, max_wait=3, check_interval=0.5):
            error(f'*** Warning: Unexpected connectivity before {protocol} started!\n')

        convergence_start = time.time()
        configure_protocol_parallel(topo.nodes, protocol)

        # now that the protocol is running, grab the IPv6 address
        if protocol in IPV6_MEASUREMENT_PROTOCOLS:
            target_ip = get_ula_ipv6(target_node)
            if not target_ip:
                error(f'*** No IPv6 ULA address for {protocol}. Skipping measurements.\n')
                return _create_error_result('No ULA address')

        _ = wait_for_end_to_end_connectivity(source_node, target_ip, protocol, diameter)
        total_convergence_time = time.time() - convergence_start

        if not check_connectivity_with_retries(
                source_node, target_ip,
                timeout=CONVERGENCE_PING_TIMEOUT,
                retries=CONNECTIVITY_CHECK_RETRIES,
                delay_between=CONNECTIVITY_CHECK_RETRY_DELAY):
            error(f'*** No connectivity with {protocol}. Skipping measurements.\n')
            result = _create_error_result('No connectivity')
        else:
            result = run_all_measurements(topo, protocol, target_ip)
            result['timestamp'] = datetime.now().isoformat()
            result['end_to_end_connectivity'] = total_convergence_time

    except Exception as e:
        error(f'*** Error during {protocol} benchmark: {e}\n')
        traceback.print_exc()
    finally:
        try:
            stop_protocol_parallel(topo.nodes, protocol)
        except Exception:
            pass
        # Flush routes after stopping protocol, before net.stop()
        try:
            flush_all_routes(topo.nodes)
        except Exception:
            pass
        info('*** Stopping network\n')
        net.stop()
        cleanup_protocol_processes()

    return result


def _run_docker_benchmark(num_nodes, topology, delay, bw, loss, diameter):
    """Run benchmark for KIRA (Docker-based IPv6)."""
    cleanup_network()
    cleanup_protocol_processes()

    info('*** Creating network (Docker mode for KIRA)\n')
    net = Containernet(controller=None)

    topo = MeshTopo(
        net,
        num_nodes=num_nodes,
        topology=topology,
        delay=delay,
        bw=bw,
        loss=loss,
        docker_mode=True
    )
    topo.build()

    info('*** Starting network\n')
    net.start()

    wait_for_interfaces_up(topo.nodes, max_wait=MAX_INTERFACE_WAIT, interval=INTERFACE_CHECK_INTERVAL)
    topo.configure_network()

    source_node = topo.get_first_node()
    target_node = topo.get_last_node()

    result = None

    try:
        # Verify clean state: no IPv6 connectivity before protocol starts (use target's link-local)
        target_ll = get_link_local_ipv6(target_node)
        if target_ll is None:
            info('*** Skipping pre-start no-connectivity check (could not get link-local IPv6)\n')
        elif not wait_for_no_connectivity(
            source_node, target_ll, max_wait=3, check_interval=0.5
        ):
            error('*** Warning: Unexpected IPv6 connectivity before KIRA started!\n')

        convergence_start = time.time()
        configure_protocol_parallel(topo.nodes, 'kira')

        _, source_ipv6, target_ipv6 = wait_for_kira_convergence(
            source_node, target_node
        )
        total_convergence_time = time.time() - convergence_start

        if not source_ipv6 or not target_ipv6:
            error('*** KIRA did not generate ULA addresses. Skipping measurements.\n')
            result = _create_error_result('No ULA addresses')
        elif not check_connectivity_with_retries(
                source_node, target_ipv6,
                timeout=CONVERGENCE_PING_TIMEOUT,
                retries=CONNECTIVITY_CHECK_RETRIES,
                delay_between=CONNECTIVITY_CHECK_RETRY_DELAY):
            error('*** No IPv6 connectivity with KIRA. Skipping measurements.\n')
            result = _create_error_result('No IPv6 connectivity')
        else:
            info(f'\n*** Running measurements for kira\n')

            result = {}
            result['latency'] = measure_latency(source_node, target_ipv6)
            time.sleep(METRIC_DELAY_BETWEEN_MEASUREMENTS)

            result['pdr'] = measure_pdr(source_node, target_ipv6)
            time.sleep(METRIC_DELAY_BETWEEN_MEASUREMENTS)

            result['bandwidth'] = measure_bandwidth(source_node, target_node, target_ipv6,
                                                    use_tcp=BANDWIDTH_USE_TCP)

            result['timestamp'] = datetime.now().isoformat()
            result['end_to_end_connectivity'] = total_convergence_time

    except Exception as e:
        error(f'*** Error during KIRA benchmark: {e}\n')
        traceback.print_exc()
    finally:
        try:
            stop_protocol_parallel(topo.nodes, 'kira')
        except Exception:
            pass
        # Flush routes after stopping protocol, before net.stop()
        try:
            flush_all_routes(topo.nodes)
        except Exception:
            pass
        info('*** Stopping network\n')
        net.stop()
        cleanup_protocol_processes()

    return result


def run_single_benchmark(num_nodes, topology, protocols, delay, bw, loss, output_dir):
    """Run benchmark for given config. Handles both host and Docker protocols."""
    diameter = calculate_network_diameter(num_nodes, topology)

    info('\n' + '=' * 80 + '\n')
    info(f'*** Starting benchmark: {topology} topology, {num_nodes} nodes, diameter {diameter}\n')
    info('=' * 80 + '\n')

    results = {}

    try:
        for protocol in protocols:
            info('\n' + '-' * 80 + '\n')
            info(f'*** Testing protocol: {protocol}\n')
            info('-' * 80 + '\n')

            if protocol in DOCKER_BASED_PROTOCOLS:
                result = _run_docker_benchmark(num_nodes, topology, delay, bw, loss, diameter)
            else:
                result = _run_host_benchmark(
                    protocol, num_nodes, topology, delay, bw, loss, diameter
                )

            if result:
                results[protocol] = result

            time.sleep(METRIC_DELAY_BETWEEN_MEASUREMENTS)

    except KeyboardInterrupt:
        info('\n*** Benchmark interrupted by user\n')
        raise
    except Exception as e:
        error(f'*** Error during benchmark: {e}\n')
        traceback.print_exc()

    print_results_table(results, topology)

    if results:
        save_results_json(results, num_nodes, topology, delay, bw, loss, output_dir)

    return results


def run_scalability_test(diameter_range, topology, protocols, delay, bw, loss, output_dir):
    """Run scalability test across different network diameters."""
    info('\n' + '=' * 80 + '\n')
    info(f'*** Starting scalability test: {topology} topology\n')
    info(f'*** Diameter range: {diameter_range}\n')
    info(f'*** Protocols: {protocols}\n')
    info('=' * 80 + '\n')

    all_results = {}

    for diameter in diameter_range:
        num_nodes = calculate_node_count(diameter, topology)
        info(f'\n*** Testing diameter {diameter} ({num_nodes} nodes)\n')

        results = run_single_benchmark(
            num_nodes=num_nodes,
            topology=topology,
            protocols=protocols,
            delay=delay,
            bw=bw,
            loss=loss,
            output_dir=output_dir
        )

        all_results[diameter] = results

    print_scalability_results(all_results)

    has_any_results = any(all_results.get(d) for d in all_results)
    if check_matplotlib_available() and has_any_results:
        run_plot_only(output_dir, topology=topology)

    return all_results


def run_plot_only(output_dir, use_log_scale_connectivity=False, topology=None):
    """Regenerate all diagrams from existing benchmark_results.json.
    If topology is set (e.g. when called after a scalability run), only scenarios
    with that topology are plotted and used for titles.
    """
    if not check_matplotlib_available():
        error('*** matplotlib not available. Install it to generate plots.\n')
        return

    data = load_benchmark_results(output_dir)
    if not data or 'scenarios' not in data or not data['scenarios']:
        error('*** No scenarios in benchmark_results.json. Run a benchmark first.\n')
        return

    if topology is not None:
        data = {
            'schema_version': data['schema_version'],
            'scenarios': [s for s in data['scenarios'] if s.get('topology') == topology],
        }
        if not data['scenarios']:
            error(f'*** No scenarios with topology "{topology}" in benchmark_results.json.\n')
            return

    plot_topology = topology if topology is not None else data['scenarios'][0].get('topology', 'grid')

    info('*** Regenerating all diagrams from benchmark_results.json\n')
    create_scatter_plots(output_dir, use_log_scale_connectivity=use_log_scale_connectivity, data=data)
    create_box_plots(output_dir, topology=plot_topology, show_points=True, jitter_scale=0.06, data=data)
    create_comparison_box_plots(output_dir, topology=plot_topology, show_points=True, data=data)
    create_scalability_plots(output_dir, plot_topology, data=data)
    create_comparison_plot(output_dir, plot_topology, data=data)
    create_statistics_tables(output_dir, data=data)
    info('*** All diagrams and statistics saved to: %s\n' % output_dir)


def parse_arguments():
    parser = argparse.ArgumentParser(
        description='Mesh Routing Protocol Benchmark Suite',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    sudo python3 -m mesh_benchmark.main --topology grid --diameter-range 8
    sudo python3 -m mesh_benchmark.main --topology chain grid --diameter-range 2 4 6 8
    sudo python3 -m mesh_benchmark.main --protocols olsrd2 --topology grid --diameter-range 8
        """
    )

    parser.add_argument('--topology', '-t', nargs='+', choices=TOPOLOGIES, default=[DEFAULT_TOPOLOGY],
                        help=f'Topology type(s), one or more (default: {DEFAULT_TOPOLOGY})')
    parser.add_argument('--protocols', '-p', nargs='+', choices=SUPPORTED_PROTOCOLS,
                        help='Protocols to test (default: all installed)')
    parser.add_argument('--diameter-range', '-D', nargs='+', type=int, default=DIAMETER_RANGE,
                        help=f'Network diameters to test, one or more (default: {DIAMETER_RANGE})')
    parser.add_argument('--delay', '-d', default=DEFAULT_DELAY,
                        help=f'Link delay (default: {DEFAULT_DELAY})')
    parser.add_argument('--bandwidth', '-b', type=int, default=DEFAULT_BANDWIDTH,
                        help=f'Link bandwidth in Mbps (default: {DEFAULT_BANDWIDTH})')
    parser.add_argument('--loss', '-l', type=float, default=DEFAULT_LOSS,
                        help=f'Packet loss percentage (default: {DEFAULT_LOSS})')
    parser.add_argument('--output', '-o', default=None,
                        help='Output directory (default: results/)')
    parser.add_argument('--plot-only', action='store_true',
                        help='Regenerate all diagrams from existing benchmark_results.json')
    parser.add_argument('--verbose', '-v', action='store_true',
                        help='Enable verbose output')

    return parser.parse_args()


def main():
    args = parse_arguments()

    if args.verbose:
        setLogLevel('debug')
    else:
        setLogLevel('info')

    info('\n' + '=' * 80 + '\n')
    info('*** Mesh Routing Protocol Benchmark Suite ***\n')
    info('=' * 80 + '\n')

    output_dir = args.output or get_output_dir()
    if args.plot_only:
        run_plot_only(output_dir)
        return

    if not verify_required_tools():
        error('*** Missing required tools. Exiting.\n')
        sys.exit(1)

    installed_protocols = get_installed_protocols()
    if not installed_protocols:
        error('*** No routing protocols installed. Exiting.\n')
        error('*** Run: sudo ./install_mesh_protocols.sh\n')
        sys.exit(1)

    if args.protocols:
        protocols = [p for p in args.protocols if p in installed_protocols]
        if not protocols:
            error('*** None of the specified protocols are installed.\n')
            sys.exit(1)
    else:
        protocols = installed_protocols

    info(f'*** Protocols to test: {", ".join(protocols)}\n')
    info(f'*** Output directory: {output_dir}\n')

    try:
        for topo in args.topology:
            if len(args.topology) > 1:
                info(f'*** Running benchmark for topology: {topo}\n')
            run_scalability_test(
                diameter_range=args.diameter_range,
                topology=topo,
                protocols=protocols,
                delay=args.delay,
                bw=args.bandwidth,
                loss=args.loss,
                output_dir=output_dir
            )

    except KeyboardInterrupt:
        info('\n*** Benchmark interrupted by user\n')
        cleanup_protocol_processes()
        sys.exit(0)
    except Exception as e:
        error(f'*** Fatal error: {e}\n')
        cleanup_protocol_processes()
        sys.exit(1)

    info('\n*** Benchmark complete!\n')


if __name__ == '__main__':
    main()
