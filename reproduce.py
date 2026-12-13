"""Check the synthetic memory and commit experiments against archived measurements."""
import argparse
import csv
from pathlib import Path
from statistics import mean
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
STUDY = ROOT / "study"
ARCHIVE = ROOT / "analysis"
sys.path.insert(0, str(STUDY / "src"))
from runners import memory_runner
from coherence.spec import load_scenario


def records(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def granularity(work):
    fields = "srr_stale srr_reads uwr_hidden uwr_unit_steps rebuilt meta_total_bytes meta_units".split()
    path = work / "granularity.csv"
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, ["scenario", "seed", "method", *fields])
        writer.writeheader()
        for source in sorted((STUDY / "scenarios/suite").glob("*/*.yaml")):
            sc = load_scenario(source)
            seed = int(source.stem.rsplit("-", 1)[1])
            for method in ("B4", "M"):
                score = memory_runner.score(memory_runner.run_scenario(sc, method, seed))
                writer.writerow(dict(scenario=sc["id"], seed=seed, method=method,
                                     **{key: score[key] for key in fields}))
    data = records(path)
    require(len(data) == 960 and data == records(ARCHIVE / path.name),
            "Mismatch in granularity.csv")
    print("PASS 960 item-level and unit-level measurements")
    for method in ("B4", "M"):
        rows = [r for r in data if r["method"] == method]
        print(f"{method}: {rate(rows, 'uwr_hidden', 'uwr_unit_steps'):.1%} unaffected reads withheld,"
              f" {total(rows, 'meta_total_bytes') / total(rows, 'meta_units'):.1f} metadata bytes/unit")


def total(rows, field):
    return sum(int(r[field]) for r in rows)


def rate(rows, numerator, denominator):
    # Each seed has 48 scenarios. Average the ten within-seed ratios.
    blocks = [[r for r in rows if int(r["seed"]) == i] for i in range(1, 11)]
    require(all(len(b) == 48 for b in blocks), "Incorrect seed block size")
    return mean(total(b, numerator) / total(b, denominator) for b in blocks)


def verify(work):
    path = work / "ablation_counts.csv"
    subprocess.run([sys.executable, "-B", str(ARCHIVE / "replay.py"),
                    str(STUDY), str(path)], check=True, cwd=work)
    rows = records(path)
    require(len(rows) == 4320 and rows == records(ARCHIVE / path.name),
            "Mismatch in ablation_counts.csv")
    print("PASS 4,320 scenario and policy combinations")
    for p in ("0.0", "0.1", "0.25", "0.5"):
        group = [r for r in rows if r["setting"] == "omission_" + p]
        print(f"Omission {p}: {rate(group, 'srr_stale', 'srr_reads'):.1%} stale affected reads,"
              f" {total(group, 'sic_bad')}/{total(group, 'committed')} stale-input commits,"
              f" {total(group, 'success')}/{total(group, 'success_n')} successful workflows")
    granularity(work)
    print("Full synthetic replay passed.")


def example():
    # replay.py reads its study path from argv at import time. Load it with
    # the same study path as the full experiment.
    import runpy
    from unittest.mock import patch
    with patch.object(sys, "argv", ["replay.py", str(STUDY)]):
        api = runpy.run_path(str(ARCHIVE / "replay.py"))
    sc = load_scenario(STUDY / "scenarios/suite/travel_booking/out_of_order-6.yaml")
    for p, expected in [(0.0, (0, 290, 0, 0)), (0.1, (141, 290, 1, 1))]:
        read = api["memory_check"](sc, 6, p)
        commit = api["commit_check"](sc, 6, True, True, True, p)
        actual = (read["srr_stale"], read["srr_reads"], commit["sic_bad"], commit["committed"])
        require(actual == expected, f"Mismatch at {p}: {actual}")
        print(f"Omission {p}: {actual[0]}/{actual[1]} affected reads stale,"
              f" {actual[3]} result(s) committed, {actual[2]} with stale inputs")
    print("Travel-booking example passed. Run without --quick for the full replay.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="check one travel-booking scenario")
    parser.add_argument("--out", type=Path, help="write full outputs to a new directory")
    args = parser.parse_args()
    if args.quick:
        if args.out:
            parser.error("--out only applies to the full replay")
        example()
    elif args.out:
        args.out.mkdir(parents=True, exist_ok=False)
        verify(args.out.resolve())
    else:
        with tempfile.TemporaryDirectory() as folder:
            verify(Path(folder))
