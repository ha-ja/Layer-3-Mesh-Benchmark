"""
Visualization: scalability plots, comparison charts, scatter plots.
"""

import json
import os
from collections import defaultdict
from mininet.log import info, error

try:
    import matplotlib.pyplot as plt
    import numpy as np
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False
    info('*** Warning: matplotlib not available. Visualization disabled.\n')

from .config import (
    SCALABILITY_PLOT_FILENAME,
    COMPARISON_PLOT_FILENAME,
    LATENCY_DIAMETER_PLOT,
    PDR_DIAMETER_PLOT,
    BANDWIDTH_DIAMETER_PLOT,
    CONNECTIVITY_DIAMETER_PLOT,
    RESULTS_JSON_FILENAME,
    DEFAULT_BANDWIDTH
)


# --- Constants ---

PROTOCOL_STYLES = {
    'batmand': {'color': 'red', 'marker': 'o'},
    'babeld': {'color': 'green', 'marker': '^'},
    'olsrd2': {'color': 'blue', 'marker': 's'},
    'kira': {'color': 'purple', 'marker': 'D'}
}
DEFAULT_PROTOCOL_STYLE = {'color': 'gray', 'marker': 'x'}
BOXPLOT_WHIS = 1.5  # whisker range as IQR multiple

# Axis labels (German)
XLABEL_DIAMETER_HOPS = 'Netzwerkdurchmesser (Hops)'
XLABEL_DIAMETER_NODES = 'Netzwerkdurchmesser (Anzahl Knoten)'

SHARED_YLIM_MARGIN = 0.05  # padding fraction for Y-axis limits

METRIC_CONFIGS = {
    'latency': {
        'title': 'Latenz vs. Netzwerkdurchmesser',
        'ylabel': 'Latenz (ms)',
        'filename': LATENCY_DIAMETER_PLOT
    },
    'pdr': {
        'title': 'PDR vs. Netzwerkdurchmesser',
        'ylabel': 'PDR (%)',
        'filename': PDR_DIAMETER_PLOT
    },
    'bandwidth': {
        'title': 'Bandbreite vs. Netzwerkdurchmesser',
        'ylabel': 'Bandbreite (Mbps)',
        'filename': BANDWIDTH_DIAMETER_PLOT
    },
    'end_to_end_connectivity': {
        'title': 'E2E-Konnektivitätszeit vs. Netzwerkdurchmesser',
        'ylabel': 'E2E-Konnektivitätszeit (s)',
        'filename': CONNECTIVITY_DIAMETER_PLOT
    }
}


def check_matplotlib_available():
    return MATPLOTLIB_AVAILABLE


# --- Helpers ---

def _ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def _is_valid_for_plot(value) -> bool:
    """Exclude -1, None and NaN from plots."""
    if value is None or value == -1:
        return False
    return not (isinstance(value, float) and np.isnan(value))


def _protocols_from_plot_data(plot_data: dict) -> list:
    protocols = set()
    for metric_data in plot_data.values():
        protocols.update(metric_data.keys())
    return sorted(protocols)


def _diameter_tick_labels(diameters: list, diameter_to_nodes: dict | None) -> list:
    if not diameter_to_nodes:
        return [str(d) for d in diameters]
    return [f"{d} ({diameter_to_nodes.get(d)})" for d in diameters]


def _avg_valid(values: list) -> float:
    """Average valid values; returns NaN if none valid."""
    valid = [v for v in values if _is_valid_for_plot(v)]
    if not valid:
        return float('nan')
    return sum(valid) / len(valid)


# --- Data Loading ---

def load_benchmark_results(output_dir):
    """Load benchmark_results.json from output_dir."""
    results_file = os.path.join(output_dir, RESULTS_JSON_FILENAME)

    if not os.path.exists(results_file):
        error(f'*** Results file not found: {results_file}\n')
        return None

    try:
        with open(results_file, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        error(f'*** Error loading results: {e}\n')
        return None


def extract_metric_value(metrics, metric_name):
    """Extract metric value; returns -1 for errors/failures."""
    has_error = 'error' in metrics

    if metric_name == 'latency':
        value = metrics.get('latency', -1)
        return -1 if has_error or value is None or value <= 0 else value

    elif metric_name == 'pdr':
        pdr_data = metrics.get('pdr', {})
        if isinstance(pdr_data, dict):
            pdr = pdr_data.get('pdr', -1)
            sent = pdr_data.get('sent', 0)
            if has_error or sent == 0:
                return -1
            return pdr if pdr is not None else -1
        return -1 if has_error else (pdr_data if pdr_data is not None else -1)

    elif metric_name == 'bandwidth':
        value = metrics.get('bandwidth', -1)
        return -1 if has_error or value is None or value <= 0 else value

    elif metric_name == 'end_to_end_connectivity':
        value = metrics.get('end_to_end_connectivity', -1)
        return -1 if has_error or value is None or value < 0 else value

    return -1


def _scenario_subfolder_name(delay, bw, loss):
    """Subfolder name for a scenario, e.g. 'delay_5ms_bw_1000_loss_0.0'."""
    delay_str = str(delay).replace(' ', '_')
    return f"delay_{delay_str}_bw_{bw}_loss_{loss}"


def _empty_scenario_entry(scenario):
    return {
        'plot_data': {m: defaultdict(list) for m in METRIC_CONFIGS},
        'diameter_to_nodes': {},
        'topology': scenario['topology'],
        'delay': scenario['delay'],
        'bw': scenario['bw'],
        'loss': scenario['loss']
    }


def collect_plot_data_by_scenario(data):
    """Group metric data by scenario key (delay, bw, loss)."""
    scenarios_data = {}

    for scenario in data.get('scenarios', []):
        key = (scenario['delay'], scenario['bw'], scenario['loss'])
        entry = scenarios_data.setdefault(key, _empty_scenario_entry(scenario))

        diameter = scenario['network_diameter']
        node_count = scenario['node_count']
        entry['diameter_to_nodes'][diameter] = node_count

        for protocol, pdata in scenario['protocols'].items():
            for run in pdata['runs']:
                for metric in METRIC_CONFIGS:
                    value = extract_metric_value(run, metric)
                    entry['plot_data'][metric][protocol].append((diameter, value, node_count))

    return scenarios_data


def has_multiple_runs_per_diameter(plot_data):
    """True if any metric has >1 data point per diameter."""
    for metric_data in plot_data.values():
        for protocol_points in metric_data.values():
            diameter_counts = {}
            for p in protocol_points:
                d = p[0]
                diameter_counts[d] = diameter_counts.get(d, 0) + 1
            if any(count > 1 for count in diameter_counts.values()):
                return True
    return False


# --- Scatter Plots ---

def create_scatter_plot(data, metric_name, metric_config, output_path,
                        use_log_scale=False, diameter_to_nodes=None):
    """Scatter plot for one metric (all protocols overlaid)."""
    plt.figure(figsize=(10, 6))

    for protocol, points in data.items():
        style = PROTOCOL_STYLES.get(protocol, DEFAULT_PROTOCOL_STYLE)
        filtered = [(d, v) for (d, v, _n) in points if _is_valid_for_plot(v)]
        if not filtered:
            continue

        x_vals = [d for d, _v in filtered]
        y_vals = [v for _d, v in filtered]

        plt.scatter(
            x_vals, y_vals,
            c=style['color'],
            marker=style['marker'],
            label=protocol,
            s=100,
            alpha=0.7
        )

    plt.xlabel(XLABEL_DIAMETER_HOPS, fontsize=12)
    plt.ylabel(metric_config['ylabel'], fontsize=12)
    plt.title(metric_config['title'], fontsize=14, fontweight='bold')
    plt.legend(loc='best', fontsize=10)
    plt.grid(True, alpha=0.3)

    ax = plt.gca()

    if diameter_to_nodes:
        diameters = sorted(diameter_to_nodes.keys())
        ax.set_xticks(diameters)
        labels = [f"{d} ({diameter_to_nodes[d]})" for d in diameters]
        ax.set_xticklabels(labels)
    else:
        ax.xaxis.set_major_locator(plt.MaxNLocator(integer=True))

    if use_log_scale:
        ax.set_yscale('log')
        ax.set_ylim(bottom=0.1)
    else:
        if metric_name == 'pdr':
            ax.set_ylim(bottom=0, top=100)
        elif metric_name == 'bandwidth':
            ax.set_ylim(bottom=0, top=DEFAULT_BANDWIDTH)

    plt.tight_layout()
    plt.savefig(output_path, dpi=150, bbox_inches='tight')
    plt.close()


def create_scatter_plots(output_dir, use_log_scale_connectivity=False, data=None):
    """Scatter plots for all metrics. One PNG per metric per scenario."""
    if not MATPLOTLIB_AVAILABLE:
        error('*** matplotlib not available. Cannot create plots.\n')
        return []

    data = data if data is not None else load_benchmark_results(output_dir)
    if not data:
        return []

    info('*** Creating scatter plots with network diameter\n')

    scenarios_data = collect_plot_data_by_scenario(data)
    created_plots = []

    for scenario_key, entry in scenarios_data.items():
        delay, bw, loss = scenario_key
        subfolder = _scenario_subfolder_name(delay, bw, loss)
        scenario_output_dir = os.path.join(output_dir, subfolder)
        _ensure_dir(scenario_output_dir)

        plot_data = entry['plot_data']
        diameter_to_nodes = entry['diameter_to_nodes']

        for metric_name, config in METRIC_CONFIGS.items():
            metric_data = plot_data[metric_name]
            if not metric_data:
                continue

            output_path = os.path.join(scenario_output_dir, config['filename'])
            use_log = use_log_scale_connectivity and metric_name == 'end_to_end_connectivity'

            create_scatter_plot(
                metric_data,
                metric_name,
                config,
                output_path,
                use_log_scale=use_log,
                diameter_to_nodes=diameter_to_nodes
            )

            created_plots.append(output_path)
            info(f'*** {metric_name.capitalize()} plot saved to: {output_path}\n')

    return created_plots


# --- Multi-Subplot Plots ---

def create_scalability_plots(output_dir, topology=None, data=None):
    """2x2 subplot figure with all metrics vs diameter."""
    if not MATPLOTLIB_AVAILABLE:
        error('*** matplotlib not available. Cannot create plots.\n')
        return []

    data = data if data is not None else load_benchmark_results(output_dir)
    if not data:
        error('*** No results to plot.\n')
        return []

    info('*** Creating scalability plots\n')

    scenarios_data = collect_plot_data_by_scenario(data)
    created_plots = []

    for scenario_key, entry in scenarios_data.items():
        delay, bw, loss = scenario_key
        subfolder = _scenario_subfolder_name(delay, bw, loss)
        scenario_output_dir = os.path.join(output_dir, subfolder)
        _ensure_dir(scenario_output_dir)

        plot_data = entry['plot_data']
        diameter_to_nodes = entry['diameter_to_nodes']
        scenario_topology = entry['topology'] if topology is None else topology

        if not diameter_to_nodes:
            continue

        diameters = sorted(diameter_to_nodes.keys())
        protocols = _protocols_from_plot_data(plot_data)

        if not protocols:
            continue

        fig, axes = plt.subplots(2, 2, figsize=(14, 10))
        title_suffix = ' (avg)' if has_multiple_runs_per_diameter(plot_data) else ''
        scenario_info = f"delay={delay}, bw={bw}, loss={loss}"
        fig.suptitle(
            f'Mesh Routing Protocol Benchmark - {scenario_topology.capitalize()} Topology ({scenario_info}){title_suffix}',
            fontsize=14, fontweight='bold'
        )

        metric_order = ['latency', 'pdr', 'bandwidth', 'end_to_end_connectivity']
        subplot_titles = ['End-to-End Latency', 'Packet Delivery Ratio',
                          'End-to-End Bandwidth', 'End-to-End Connectivity Time']

        tick_labels = _diameter_tick_labels(diameters, diameter_to_nodes)

        for idx, (metric_name, title) in enumerate(zip(metric_order, subplot_titles)):
            ax = axes[idx // 2, idx % 2]
            config = METRIC_CONFIGS[metric_name]

            for protocol in protocols:
                style = PROTOCOL_STYLES.get(protocol, DEFAULT_PROTOCOL_STYLE)
                protocol_points = plot_data[metric_name].get(protocol, [])

                diameter_values = defaultdict(list)
                for d, v, _n in protocol_points:
                    diameter_values[d].append(v)

                values = []
                for d in diameters:
                    avg = _avg_valid(diameter_values.get(d, []))
                    values.append(avg)  # NaN -> no point/segment drawn

                ax.plot(
                    diameters, values,
                    marker=style['marker'],
                    color=style['color'],
                    label=protocol,
                    linewidth=2,
                    markersize=8
                )

            ax.set_xlabel(XLABEL_DIAMETER_HOPS)
            ax.set_ylabel(config['ylabel'])
            ax.set_title(title)
            ax.legend()
            ax.grid(True, alpha=0.3)
            ax.set_xticks(diameters)
            ax.set_xticklabels(tick_labels, rotation=45, ha='right')

            if metric_name == 'pdr':
                ax.set_ylim(bottom=0, top=100)
            elif metric_name == 'bandwidth':
                ax.set_ylim(bottom=0, top=DEFAULT_BANDWIDTH)

        plt.tight_layout()

        output_path = os.path.join(scenario_output_dir, SCALABILITY_PLOT_FILENAME)
        plt.savefig(output_path, dpi=150, bbox_inches='tight')
        plt.close()

        created_plots.append(output_path)
        info(f'*** Scalability plot saved to: {output_path}\n')

    return created_plots


def create_comparison_plot(output_dir, topology=None, data=None):
    """2x2 bar chart comparing protocols across diameters."""
    if not MATPLOTLIB_AVAILABLE:
        error('*** matplotlib not available. Cannot create plots.\n')
        return []

    data = data if data is not None else load_benchmark_results(output_dir)
    if not data:
        error('*** No results to plot.\n')
        return []

    info('*** Creating protocol comparison plot\n')

    scenarios_data = collect_plot_data_by_scenario(data)
    created_plots = []

    for scenario_key, entry in scenarios_data.items():
        delay, bw, loss = scenario_key
        subfolder = _scenario_subfolder_name(delay, bw, loss)
        scenario_output_dir = os.path.join(output_dir, subfolder)
        _ensure_dir(scenario_output_dir)

        plot_data = entry['plot_data']
        diameter_to_nodes = entry['diameter_to_nodes']
        scenario_topology = entry['topology'] if topology is None else topology

        if not diameter_to_nodes:
            continue

        diameters = sorted(diameter_to_nodes.keys())
        protocols = _protocols_from_plot_data(plot_data)

        if not protocols:
            continue

        fig, axes = plt.subplots(2, 2, figsize=(14, 10))
        title_suffix = ' (avg)' if has_multiple_runs_per_diameter(plot_data) else ''
        scenario_info = f"delay={delay}, bw={bw}, loss={loss}"
        fig.suptitle(
            f'Protocol Comparison - {scenario_topology.capitalize()} Topology ({scenario_info}){title_suffix}',
            fontsize=14, fontweight='bold'
        )

        x = np.arange(len(diameters))
        width = 0.8 / len(protocols) if protocols else 0.8

        metric_order = ['latency', 'pdr', 'bandwidth', 'end_to_end_connectivity']
        subplot_titles = ['Latency (lower is better)', 'PDR (higher is better)',
                          'Bandwidth (higher is better)', 'E2E Connectivity (lower is better)']

        tick_labels = _diameter_tick_labels(diameters, diameter_to_nodes)

        for idx, (metric_name, title) in enumerate(zip(metric_order, subplot_titles)):
            ax = axes[idx // 2, idx % 2]
            config = METRIC_CONFIGS[metric_name]

            for i, protocol in enumerate(protocols):
                protocol_points = plot_data[metric_name].get(protocol, [])

                diameter_values = defaultdict(list)
                for d, v, _n in protocol_points:
                    diameter_values[d].append(v)

                values = []
                for d in diameters:
                    values.append(_avg_valid(diameter_values.get(d, [])))

                offset = (i - len(protocols) / 2 + 0.5) * width
                style = PROTOCOL_STYLES.get(protocol, DEFAULT_PROTOCOL_STYLE)

                bars = ax.bar(x + offset, values, width, label=protocol, color=style['color'])

                for bar, val in zip(bars, values):
                    if val is None:
                        continue
                    if isinstance(val, float) and np.isnan(val):
                        continue
                    if val > 0:
                        ax.text(
                            bar.get_x() + bar.get_width() / 2,
                            bar.get_height() + 0.5,
                            f'{val:.0f}',
                            ha='center', va='bottom', fontsize=7,
                            rotation=90
                        )

            ax.set_xlabel(XLABEL_DIAMETER_HOPS)
            ax.set_ylabel(config['ylabel'])
            ax.set_title(title)
            ax.legend(loc='upper left', fontsize=8)
            ax.grid(True, alpha=0.3, axis='y')
            ax.set_xticks(x)
            ax.set_xticklabels(tick_labels)

            if metric_name == 'pdr':
                ax.set_ylim(bottom=0, top=100)
            elif metric_name == 'bandwidth':
                ax.set_ylim(bottom=0, top=DEFAULT_BANDWIDTH)

        plt.tight_layout()

        output_path = os.path.join(scenario_output_dir, COMPARISON_PLOT_FILENAME)
        plt.savefig(output_path, dpi=150, bbox_inches='tight')
        plt.close()

        created_plots.append(output_path)
        info(f'*** Comparison plot saved to: {output_path}\n')

    return created_plots


# --- Text Output ---

def print_results_table(results, topology=None):
    """Print results table to console."""
    info('\n' + '=' * 80 + '\n')
    if topology:
        info(f'*** BENCHMARK RESULTS - {topology.upper()} TOPOLOGY\n')
    else:
        info('*** BENCHMARK RESULTS\n')
    info('=' * 80 + '\n')

    if not results:
        info('*** No results to display\n')
        info('=' * 80 + '\n')
        return

    info('%-12s %-15s %-15s %-15s %-15s\n' % (
        'Protocol', 'Latency (ms)', 'PDR (%)', 'Bandwidth (Mbps)', 'E2E Conn. (s)'
    ))
    info('-' * 80 + '\n')

    for protocol in sorted(results.keys()):
        metrics = results[protocol]
        latency = extract_metric_value(metrics, 'latency')
        pdr = extract_metric_value(metrics, 'pdr')
        bandwidth = extract_metric_value(metrics, 'bandwidth')
        connectivity = extract_metric_value(metrics, 'end_to_end_connectivity')

        info('%-12s %-15.2f %-15.2f %-15.2f %-15.2f\n' % (
            protocol, latency, pdr, bandwidth, connectivity
        ))

    info('=' * 80 + '\n')


def print_scalability_results(results):
    """Print scalability results grouped by diameter."""
    info('\n' + '=' * 100 + '\n')
    info('*** SCALABILITY TEST RESULTS\n')
    info('=' * 100 + '\n')

    if not results:
        info('*** No results to display\n')
        return

    diameters = sorted(results.keys())

    protocols = set()
    for diameter_data in results.values():
        protocols.update(diameter_data.keys())
    protocols = sorted(protocols)

    for diameter in diameters:
        info(f'\n--- Diameter {diameter} ---\n')
        info('%-12s %-15s %-15s %-15s %-15s\n' % (
            'Protocol', 'Latency (ms)', 'PDR (%)', 'Bandwidth (Mbps)', 'E2E Conn. (s)'
        ))
        info('-' * 80 + '\n')

        for protocol in protocols:
            if protocol in results[diameter]:
                metrics = results[diameter][protocol]
                latency = extract_metric_value(metrics, 'latency')
                pdr = extract_metric_value(metrics, 'pdr')
                bandwidth = extract_metric_value(metrics, 'bandwidth')
                connectivity = extract_metric_value(metrics, 'end_to_end_connectivity')

                info('%-12s %-15.2f %-15.2f %-15.2f %-15.2f\n' % (
                    protocol, latency, pdr, bandwidth, connectivity
                ))

    info('\n' + '=' * 100 + '\n')

# --- Box Plots (per protocol, per metric) ---

def _jitter_x(center: float, n: int, scale: float = 0.06, seed: int | None = None):
    """Jittered x positions around *center* for *n* points."""
    if n <= 0:
        return []
    # Use a local RandomState for reproducibility without affecting global state
    rng = np.random.RandomState(seed)
    return rng.normal(loc=center, scale=scale, size=n)


def _compute_per_protocol_ylimits(all_scenarios_plot_data: list[dict]) -> dict:
    """Per-protocol Y-axis limits across all scenarios.

    Same protocol gets identical Y range in every scenario (loss=0 vs 2),
    but each protocol is scaled independently.
    Returns dict[metric][protocol] -> (y_min, y_max) or None.
    """
    fixed_ranges = {
        'pdr': (0, 100),
        'bandwidth': (0, DEFAULT_BANDWIDTH),
    }

    limits: dict[str, dict[str, tuple | None]] = {}

    for metric_name in METRIC_CONFIGS:
        limits[metric_name] = {}

        if metric_name in fixed_ranges:
            lo, hi = fixed_ranges[metric_name]
            margin = (hi - lo) * SHARED_YLIM_MARGIN
            ylim = (lo - margin, hi + margin)
            all_protocols = set()
            for plot_data in all_scenarios_plot_data:
                all_protocols.update(plot_data.get(metric_name, {}).keys())
            for protocol in all_protocols:
                limits[metric_name][protocol] = ylim
            continue

        proto_vals: dict[str, list[float]] = defaultdict(list)
        for plot_data in all_scenarios_plot_data:
            for protocol, points in plot_data.get(metric_name, {}).items():
                for _d, v, _n in points:
                    if _is_valid_for_plot(v):
                        proto_vals[protocol].append(v)

        for protocol, vals in proto_vals.items():
            if not vals:
                limits[metric_name][protocol] = None
                continue
            lo, hi = min(vals), max(vals)
            margin = (hi - lo) * SHARED_YLIM_MARGIN if hi > lo else 1.0
            limits[metric_name][protocol] = (lo - margin, hi + margin)

    return limits


def _compute_shared_ylimits(plot_data: dict) -> dict:
    """Shared Y-axis limits per metric (across all protocols).

    Returns dict: metric -> (y_min, y_max) or None.
    pdr/bandwidth use fixed ranges; others derive from data + margin.
    """
    fixed_ranges = {
        'pdr': (0, 100),
        'bandwidth': (0, DEFAULT_BANDWIDTH),
    }

    limits = {}
    for metric_name in METRIC_CONFIGS:
        if metric_name in fixed_ranges:
            lo, hi = fixed_ranges[metric_name]
        else:
            all_vals = [
                v for proto_pts in plot_data.get(metric_name, {}).values()
                for _d, v, _n in proto_pts if _is_valid_for_plot(v)
            ]
            if not all_vals:
                limits[metric_name] = None
                continue

            lo, hi = min(all_vals), max(all_vals)

        margin = (hi - lo) * SHARED_YLIM_MARGIN if hi > lo else 1.0
        limits[metric_name] = (lo - margin, hi + margin)

    return limits


def create_box_plot_per_protocol(metric_name: str,
                                 protocol: str,
                                 protocol_points: list,
                                 diameters: list,
                                 diameter_to_nodes: dict | None,
                                 output_path: str,
                                 topology: str | None = None,
                                 show_points: bool = True,
                                 jitter_scale: float = 0.06,
                                 jitter_seed: int | None = 42,
                                 show_mean: bool = True,
                                 show_sample_size: bool = True,
                                 shared_ylim: tuple | None = None):
    """Box plot for one protocol and one metric, with optional jittered points."""
    if not diameters:
        return

    config = METRIC_CONFIGS[metric_name]
    style = PROTOCOL_STYLES.get(protocol, DEFAULT_PROTOCOL_STYLE)

    values_by_d = defaultdict(list)
    for d, v, _n in protocol_points:
        if _is_valid_for_plot(v):
            values_by_d[d].append(v)

    data_per_d = [values_by_d.get(d, []) for d in diameters]

    plt.figure(figsize=(10, 6))
    ax = plt.gca()

    # fliers off -- jittered points already show outliers
    bp = ax.boxplot(
        data_per_d,
        labels=_diameter_tick_labels(diameters, diameter_to_nodes),
        whis=BOXPLOT_WHIS,
        showfliers=False,
        patch_artist=True,
        showmeans=show_mean,
        meanprops=dict(marker='D', markerfacecolor='white', markeredgecolor='black',
                       markersize=6, zorder=3)
    )

    for box in bp.get('boxes', []):
        box.set_facecolor(style['color'])
        box.set_alpha(0.35)
    for median in bp.get('medians', []):
        median.set_linewidth(2)

    if show_points:
        for i, d in enumerate(diameters, start=1):
            ys = values_by_d.get(d, [])
            if not ys:
                continue
            seed = None if jitter_seed is None else jitter_seed + i
            xs = _jitter_x(i, len(ys), scale=jitter_scale, seed=seed)
            ax.scatter(xs, ys, s=20, alpha=0.6, color=style['color'])

    # Prepend "n=..." to tick labels
    if show_sample_size:
        base_labels = _diameter_tick_labels(diameters, diameter_to_nodes)
        enriched_labels = [
            f"n={len(values_by_d.get(d, []))}\n{label}"
            for d, label in zip(diameters, base_labels)
        ]
        ax.set_xticklabels(enriched_labels, ha='center')

    title = f"{protocol}: {config['title']}"
    if topology:
        title += f"\n({topology})"
    ax.set_title(title, fontsize=13, fontweight='bold')

    ax.set_xlabel(XLABEL_DIAMETER_NODES)
    ax.set_ylabel(config['ylabel'])
    ax.grid(True, alpha=0.25, axis='y')

    if shared_ylim is not None:
        ax.set_ylim(bottom=shared_ylim[0], top=shared_ylim[1])
    plt.tight_layout()
    plt.subplots_adjust(bottom=0.22)
    legend_text = f"Box: Q1–Q3 | Line: Median | ◇: Mean | Whiskers: {BOXPLOT_WHIS}×IQR | n: Anzahl erfolgreicher Messungen"
    plt.figtext(0.5, 0.02, legend_text, ha='center', va='bottom', fontsize=8,
                color='dimgray', style='italic')
    plt.savefig(output_path, dpi=150)
    plt.close()


def create_box_plots(output_dir, topology=None, show_points=True, jitter_scale=0.06,
                     jitter_seed=42, show_mean=True, show_sample_size=True, data=None):
    """Per-protocol box plots. Saves box_<metric>_<protocol>.png per scenario."""
    if not MATPLOTLIB_AVAILABLE:
        error('*** matplotlib not available. Cannot create plots.\n')
        return []

    data = data if data is not None else load_benchmark_results(output_dir)
    if not data:
        return []

    info('*** Creating box plots (per protocol) with jittered points\n')

    scenarios_data = collect_plot_data_by_scenario(data)
    created = []

    # Y-limits per protocol, shared across scenarios
    all_plot_data = [entry['plot_data'] for entry in scenarios_data.values()]
    per_proto_ylimits = _compute_per_protocol_ylimits(all_plot_data)

    for scenario_key, entry in scenarios_data.items():
        delay, bw, loss = scenario_key
        subfolder = _scenario_subfolder_name(delay, bw, loss)
        scenario_output_dir = os.path.join(output_dir, subfolder)
        _ensure_dir(scenario_output_dir)

        plot_data = entry['plot_data']
        diameter_to_nodes = entry['diameter_to_nodes']
        scenario_topology = entry['topology'] if topology is None else topology
        scenario_info = f"delay={delay}, bw={bw}, loss={loss}"

        if not diameter_to_nodes:
            continue

        diameters = sorted(diameter_to_nodes.keys())

        for metric_name in METRIC_CONFIGS.keys():
            metric_data = plot_data.get(metric_name, {})
            if not metric_data:
                continue

            for protocol, protocol_points in metric_data.items():
                if not any(_is_valid_for_plot(v) for (_d, v, _n) in protocol_points):
                    continue

                filename = f"box_{metric_name}_{protocol}.png"
                output_path = os.path.join(scenario_output_dir, filename)

                create_box_plot_per_protocol(
                    metric_name=metric_name,
                    protocol=protocol,
                    protocol_points=protocol_points,
                    diameters=diameters,
                    diameter_to_nodes=diameter_to_nodes,
                    output_path=output_path,
                    topology=f"{scenario_topology.capitalize()}, {scenario_info}",
                    show_points=show_points,
                    jitter_scale=jitter_scale,
                    jitter_seed=jitter_seed,
                    show_mean=show_mean,
                    show_sample_size=show_sample_size,
                    shared_ylim=per_proto_ylimits.get(metric_name, {}).get(protocol)
                )

                created.append(output_path)
                info(f'*** Box plot saved to: {output_path}\n')

    return created


# --- Comparison Box Plots (all protocols side-by-side) ---

_COMPARISON_BOX_WIDTH = 0.15
_COMPARISON_BOX_GAP = 0.02


def _group_offsets(n_protocols: int) -> list[float]:
    """Symmetric x-offsets to center *n_protocols* boxes in a group."""
    step = _COMPARISON_BOX_WIDTH + _COMPARISON_BOX_GAP
    return [(i - (n_protocols - 1) / 2) * step for i in range(n_protocols)]


def create_comparison_box_plot(metric_name: str,
                               plot_data_metric: dict,
                               protocols: list,
                               diameters: list,
                               diameter_to_nodes: dict | None,
                               output_path: str,
                               topology: str | None = None,
                               show_points: bool = True,
                               jitter_scale: float = 0.04,
                               jitter_seed: int | None = 42,
                               show_mean: bool = True,
                               shared_ylim: tuple | None = None):
    """Grouped box plot: all protocols side-by-side per diameter for one metric."""
    if not diameters or not protocols:
        return

    config = METRIC_CONFIGS[metric_name]
    n_proto = len(protocols)
    offsets = _group_offsets(n_proto)

    x_centers = list(range(1, len(diameters) + 1))

    fig, ax = plt.subplots(figsize=(max(10, len(diameters) * 1.2), 6))

    legend_handles = []

    for proto_idx, protocol in enumerate(protocols):
        style = PROTOCOL_STYLES.get(protocol, DEFAULT_PROTOCOL_STYLE)
        points = plot_data_metric.get(protocol, [])
        offset = offsets[proto_idx]

        values_by_d = defaultdict(list)
        for d, v, _n in points:
            if _is_valid_for_plot(v):
                values_by_d[d].append(v)

        positions = [xc + offset for xc in x_centers]
        data_per_d = [values_by_d.get(d, []) for d in diameters]

        bp = ax.boxplot(
            data_per_d,
            positions=positions,
            widths=_COMPARISON_BOX_WIDTH,
            whis=BOXPLOT_WHIS,
            showfliers=False,
            patch_artist=True,
            showmeans=show_mean,
            meanprops=dict(marker='D', markerfacecolor='white',
                           markeredgecolor='black', markersize=5, zorder=3),
            manage_ticks=False,
        )

        for box in bp['boxes']:
            box.set_facecolor(style['color'])
            box.set_alpha(0.35)
        for median in bp['medians']:
            median.set_linewidth(2)

        if show_points:
            for i, d in enumerate(diameters):
                ys = values_by_d.get(d, [])
                if not ys:
                    continue
                seed = None if jitter_seed is None else jitter_seed + i + proto_idx * 1000
                xs = _jitter_x(positions[i], len(ys), scale=jitter_scale, seed=seed)
                ax.scatter(xs, ys, s=14, alpha=0.55, color=style['color'])

        legend_handles.append(
            plt.Rectangle((0, 0), 1, 1, fc=style['color'], alpha=0.35,
                           edgecolor='black', label=protocol)
        )

    ax.set_xticks(x_centers)
    ax.set_xticklabels(
        _diameter_tick_labels(diameters, diameter_to_nodes), ha='center'
    )

    title = f"Protokollvergleich: {config['title']}"
    if topology:
        title += f"\n({topology})"
    ax.set_title(title, fontsize=13, fontweight='bold')

    ax.set_xlabel(XLABEL_DIAMETER_NODES)
    ax.set_ylabel(config['ylabel'])
    ax.grid(True, alpha=0.25, axis='y')
    ax.legend(handles=legend_handles, loc='best', fontsize=9)

    if shared_ylim is not None:
        ax.set_ylim(bottom=shared_ylim[0], top=shared_ylim[1])

    plt.tight_layout()
    plt.subplots_adjust(bottom=0.18)
    legend_text = (f"Box: Q1\u2013Q3 | Line: Median | \u25C7: Mean | "
                   f"Whiskers: {BOXPLOT_WHIS}\u00D7IQR")
    plt.figtext(0.5, 0.02, legend_text, ha='center', va='bottom', fontsize=8,
                color='dimgray', style='italic')
    plt.savefig(output_path, dpi=150)
    plt.close()


def create_comparison_box_plots(output_dir, topology=None, show_points=True,
                                jitter_scale=0.04, jitter_seed=42,
                                show_mean=True, data=None):
    """Comparison box plots (all protocols). Saves box_comparison_<metric>.png."""
    if not MATPLOTLIB_AVAILABLE:
        error('*** matplotlib not available. Cannot create plots.\n')
        return []

    data = data if data is not None else load_benchmark_results(output_dir)
    if not data:
        return []

    info('*** Creating comparison box plots (all protocols)\n')

    scenarios_data = collect_plot_data_by_scenario(data)
    created = []

    for scenario_key, entry in scenarios_data.items():
        delay, bw, loss = scenario_key
        subfolder = _scenario_subfolder_name(delay, bw, loss)
        scenario_output_dir = os.path.join(output_dir, subfolder)
        _ensure_dir(scenario_output_dir)

        plot_data = entry['plot_data']
        diameter_to_nodes = entry['diameter_to_nodes']
        scenario_topology = entry['topology'] if topology is None else topology
        scenario_info = f"delay={delay}, bw={bw}, loss={loss}"

        if not diameter_to_nodes:
            continue

        diameters = sorted(diameter_to_nodes.keys())
        protocols = sorted(_protocols_from_plot_data(plot_data))
        shared_ylimits = _compute_shared_ylimits(plot_data)

        if not protocols:
            continue

        for metric_name in METRIC_CONFIGS:
            metric_data = plot_data.get(metric_name, {})
            if not metric_data:
                continue

            filename = f"box_comparison_{metric_name}.png"
            output_path = os.path.join(scenario_output_dir, filename)

            create_comparison_box_plot(
                metric_name=metric_name,
                plot_data_metric=metric_data,
                protocols=protocols,
                diameters=diameters,
                diameter_to_nodes=diameter_to_nodes,
                output_path=output_path,
                topology=f"{scenario_topology.capitalize()}, {scenario_info}",
                show_points=show_points,
                jitter_scale=jitter_scale,
                jitter_seed=jitter_seed,
                show_mean=show_mean,
                shared_ylim=shared_ylimits.get(metric_name),
            )

            created.append(output_path)
            info(f'*** Comparison box plot saved to: {output_path}\n')

    return created