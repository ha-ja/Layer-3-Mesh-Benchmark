# Mesh Routing Benchmark

Dieser Code gehört zur Bachelorarbeit *Skalierbarkeit und Herausforderungen von Layer-3-Mesh-Netzwerken* von Jannis Halder an der Hochschule Karlsruhe (HKA).

Die Benchmark-Suite vergleicht vier Layer-3-Mesh-Routing-Protokolle auf Containernet/Mininet mit Grid-Topologie und variablen Netzwerkdurchmessern. Gemessene Metriken: Latenz, PDR, Bandbreite und E2E-Konnektivitätszeit.

## Voraussetzungen

Die Benchmark-Suite läuft auf der [Mininet-WiFi VM](https://github.com/intrig-unicamp/mininet-wifi) (Lubuntu 20.04) mit Containernet. Folgende Routing-Protokolle müssen installiert sein:

| Protokoll | Paket / Binary | Installation |
|-----------|---------------|--------------|
| batmand | `batmand` | `sudo apt-get install batmand` |
| babeld | `babeld` | `sudo apt-get install babeld` |
| olsrd2 | `olsrd2` | Aus [OONF](https://github.com/OLSR/OONF) kompilieren |
| KIRA | Docker-Image `kira:latest` | `cd KIRA/kira-rust && make build-image-supervisord` |

Zusätzlich werden `ping` und `iperf3` benötigt (`sudo apt-get install iputils-ping iperf3`).

## Benchmark ausführen

Das Skript `run_benchmark.sh` iteriert über Netzwerkdurchmesser und Wiederholungen:

```bash
sudo bash run_benchmark.sh
```

Durchmesserbereich, Anzahl Wiederholungen und Protokolle können direkt in `run_benchmark.sh` angepasst werden. Alternativ ein einzelner Lauf:

```bash
sudo python3 -m mesh_benchmark.main \
    --protocols kira olsrd2 batmand babeld \
    --topology grid \
    --diameter-range 2 4 6 8 \
    --loss 0
```

Ergebnisse werden in `results/benchmark_results.json` akkumuliert.

## Plots und Statistiktabellen generieren

Aus einer vorhandenen `benchmark_results.json` alle Diagramme und LaTeX-Statistiktabellen neu erzeugen:

```bash
python3 -m mesh_benchmark.main --plot-only
```

Die Plots landen pro Szenario in `results/delay_<delay>_bw_<bw>_loss_<loss>/`.
