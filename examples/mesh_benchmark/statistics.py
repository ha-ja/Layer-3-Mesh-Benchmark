"""LaTeX statistics tables (per protocol, per scenario)."""

import os

import numpy as np
from mininet.log import info

from .visualization import (
    METRIC_CONFIGS,
    _is_valid_for_plot,
    _ensure_dir,
    _protocols_from_plot_data,
    _scenario_subfolder_name,
    collect_plot_data_by_scenario,
    load_benchmark_results,
)


# German metric labels (LaTeX-safe)
METRIC_LABELS_DE = {
    'latency': 'Latenz (ms)',
    'pdr': 'PDR (\\%)',
    'bandwidth': 'Bandbreite (Mbps)',
    'end_to_end_connectivity': 'E2E-Konnektivitätszeit (s)',
}

STATS_TABLE_FILENAME_TEMPLATE = 'statistics_{protocol}.tex'


def _compute_row_stats(values: list) -> dict | None:
    """Descriptive stats (n, mean, median, min, max) or None if empty."""
    valid = [v for v in values if _is_valid_for_plot(v)]
    if not valid:
        return None
    arr = np.array(valid)
    return {
        'n': len(valid),
        'mean': float(np.mean(arr)),
        'median': float(np.median(arr)),
        'min': float(np.min(arr)),
        'max': float(np.max(arr)),
    }


def _format_val(value: float, decimals: int = 2) -> str:
    """Format float for LaTeX."""
    return f'{value:.{decimals}f}'


def create_statistics_tables(output_dir, data=None):
    """One LaTeX table per protocol per scenario -> statistics_<protocol>.tex."""
    data = data if data is not None else load_benchmark_results(output_dir)
    if not data:
        return []

    info('*** Creating statistics tables (LaTeX)\n')

    scenarios_data = collect_plot_data_by_scenario(data)
    created = []

    metrics = list(METRIC_CONFIGS.keys())
    metric_labels = [METRIC_LABELS_DE.get(m, m) for m in metrics]

    for scenario_key, entry in scenarios_data.items():
        delay, bw, loss = scenario_key
        subfolder = _scenario_subfolder_name(delay, bw, loss)
        scenario_output_dir = os.path.join(output_dir, subfolder)
        _ensure_dir(scenario_output_dir)

        plot_data = entry['plot_data']
        diameter_to_nodes = entry['diameter_to_nodes']

        if not diameter_to_nodes:
            continue

        diameters = sorted(diameter_to_nodes.keys())
        protocols = sorted(_protocols_from_plot_data(plot_data))

        if not protocols:
            continue

        for protocol in protocols:
            proto_stats = {}
            for d in diameters:
                proto_stats[d] = {}
                for metric_name in metrics:
                    points = plot_data.get(metric_name, {}).get(protocol, [])
                    values = [v for (dd, v, _n) in points if dd == d]
                    proto_stats[d][metric_name] = _compute_row_stats(values)

            lines = _build_latex_table(
                metrics, metric_labels, protocol, diameters,
                diameter_to_nodes, proto_stats, delay, bw, loss, subfolder,
            )

            filename = STATS_TABLE_FILENAME_TEMPLATE.format(protocol=protocol)
            output_path = os.path.join(scenario_output_dir, filename)
            with open(output_path, 'w', encoding='utf-8') as f:
                f.write('\n'.join(lines))

            created.append(output_path)
            info(f'*** Statistics table saved to: {output_path}\n')

    return created


def _build_latex_table(metrics, metric_labels, protocol, diameters,
                       diameter_to_nodes, proto_stats, delay, bw, loss,
                       subfolder):
    """Build LaTeX lines for one protocol/scenario table."""
    lines = []
    lines.append(f'% Statistics -- {protocol}')
    lines.append(f'% Scenario: delay={delay}, bw={bw}, loss={loss}')
    lines.append('')
    lines.append('\\begin{table}[H]')
    lines.append('\\centering')
    lines.append(f'\\caption{{Statistik -- {protocol}'
                 f' (delay={delay}, bw={bw}, loss={loss})}}')
    lines.append(f'\\label{{tab:stats_{protocol}_{subfolder}}}')
    lines.append('\\resizebox{\\textwidth}{!}{%')

    col_spec = 'r' + ' | r r r r r' * len(metrics)
    lines.append(f'\\begin{{tabular}}{{{col_spec}}}')
    lines.append('\\toprule')

    header1_parts = ['']
    for label in metric_labels:
        header1_parts.append(f'\\multicolumn{{5}}{{c}}{{{label}}}')
    lines.append(' & '.join(header1_parts) + ' \\\\')

    stat_cols = ['Median', 'Mean', 'Min', 'Max', 'n']
    header2_parts = ['Durchm. (Knoten)']
    for _ in metrics:
        header2_parts.extend(stat_cols)
    lines.append(' & '.join(header2_parts) + ' \\\\')
    lines.append('\\midrule')

    for d in diameters:
        node_count = diameter_to_nodes.get(d, '?')
        row_parts = [f'{d} ({node_count})']

        for metric_name in metrics:
            stats = proto_stats[d].get(metric_name)
            if stats is None:
                row_parts.extend(['--'] * 5)
            else:
                row_parts.extend([
                    _format_val(stats['median']),
                    _format_val(stats['mean']),
                    _format_val(stats['min']),
                    _format_val(stats['max']),
                    str(stats['n']),
                ])

        lines.append(' & '.join(row_parts) + ' \\\\')

    lines.append('\\bottomrule')
    lines.append('\\end{tabular}')
    lines.append('}')  # close \resizebox
    lines.append('\\end{table}')
    lines.append('')

    return lines
