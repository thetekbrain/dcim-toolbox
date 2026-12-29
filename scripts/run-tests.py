"""Alle Tests in kleinen Paketen mit je eigenem Prozess, mehrere gleichzeitig. Aufruf: uv run python scripts/run-tests.py

In einem Stück werden die Fenstertests immer langsamer, vermutlich weil Qt die alten Hauptfenster jedes Mal mit gestaltet.
Am Ende muss jeder gesammelte Test genau einmal gelaufen sein, sonst gilt der Lauf als gescheitert.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACK = 8  # Tests je Prozess
HANG = 60  # Sekunden, nach denen ein hängender Test abbricht und zeigt, wo er steht
PYTEST = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
ENV = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "OMP_NUM_THREADS": "2"}


def collect() -> list[str]:
    result = subprocess.run([*PYTEST, "--collect-only"], cwd=ROOT, env=ENV, capture_output=True, text=True)
    tests = [line for line in result.stdout.splitlines() if "::" in line]
    if result.returncode or not tests:
        sys.exit(f"Die Tests ließen sich nicht sammeln:\n{result.stdout}{result.stderr}")
    return tests


def run(number: int, tests: list[str], folder: Path) -> tuple[Counter, str]:
    """Ein Paket ausführen. Liefert Zahlen und bei Problemen die Ausgabe."""
    names, report = folder / f"{number}.txt", folder / f"{number}.xml"
    names.write_text("\n".join(tests), encoding="utf-8")
    result = subprocess.run([*PYTEST, f"--basetemp={folder / str(number)}", f"--junitxml={report}",
                             "-o", f"faulthandler_timeout={HANG}", "-o", "faulthandler_exit_on_timeout=true", f"@{names}"],
                            cwd=ROOT, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    count = Counter()
    if report.is_file():  # fehlt nach einem Absturz oder Zeitlimit
        for case in ElementTree.parse(report).getroot().iter("testcase"):
            count["gelaufen"] += 1
            count["übersprungen"] += case.find("skipped") is not None
            count["fehlerhaft"] += case.find("failure") is not None or case.find("error") is not None
    failed = result.returncode != 0 or count["gelaufen"] != len(tests)
    count["Pakete mit Fehler"] += failed
    return count, f"Paket {number}, Exit {result.returncode}:\n" + "\n".join(tests) + f"\n\n{result.stdout}" if failed else ""


def main() -> int:
    parser = argparse.ArgumentParser(description="Alle Tests in Paketen ausführen")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="so viele Pakete gleichzeitig")
    jobs = max(1, parser.parse_args().jobs)
    start, tests, total = time.monotonic(), collect(), Counter()
    packs = [tests[i:i + PACK] for i in range(0, len(tests), PACK)]
    print(f"{len(tests)} Tests in {len(packs)} Paketen, {jobs} gleichzeitig", flush=True)
    with tempfile.TemporaryDirectory(prefix="dip-tests-") as folder, ThreadPoolExecutor(jobs) as pool:
        waiting = [pool.submit(run, number, pack, Path(folder)) for number, pack in enumerate(packs, 1)]
        for done, future in enumerate(as_completed(waiting), 1):
            count, output = future.result()
            total += count
            if output:
                print(f"\n{output}", flush=True)
            elif done % 10 == 0:
                print(f"{done} von {len(packs)} Paketen fertig", flush=True)
    print(f"gesammelt {len(tests)}, " + ", ".join(f"{name} {total[name]}" for name in (
        "gelaufen", "übersprungen", "fehlerhaft", "Pakete mit Fehler")) + f", {time.monotonic() - start:.0f} s")
    return int(total["Pakete mit Fehler"] > 0)


if __name__ == "__main__":
    sys.exit(main())
