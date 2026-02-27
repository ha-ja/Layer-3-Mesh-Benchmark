#!/bin/bash

# Startwert und Endwert für diameter-range
START=2
END=20
STEP=2

# Wie oft soll jeder Durchlauf wiederholt werden?
REPEATS=10

# Schleife über diameter-range: 2, 4, 6, ..., 24
for ((diameter=$START; diameter<=$END; diameter+=$STEP))
do
    echo "=========================================="
    echo "Starte diameter-range = $diameter"
    echo "=========================================="

    # Wiederhole den Benchmark-Befehl 100 mal
    for ((i=1; i<=$REPEATS; i++))
    do
        echo "Durchlauf $i von $REPEATS (diameter=$diameter)"

        sudo python3 -m main \
            --protocols kira olsrd2 batmand babeld \
            --topology grid \
            --diameter-range $diameter \
            --loss 0

    done

    echo "Fertig mit diameter-range = $diameter"
done

echo "Alle Benchmarks abgeschlossen!"
