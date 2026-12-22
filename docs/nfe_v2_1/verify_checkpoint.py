"""Check the published checkpoint, optionally reconciling the original offline ledger."""
import csv
import hashlib
import io
import json
from math import isclose
from pathlib import Path
import sys
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pf(values):
    return sum(x for x in values if x > 0) / -sum(x for x in values if x < 0)


def verify_public(meta):
    archive = HERE / meta["public_archive"]
    require(digest(archive.read_bytes()) == meta["public_sha256"], archive.name)
    with ZipFile(archive) as z:
        require(z.testzip() is None, "archive CRC")
        entries = json.loads(z.read("files.json"))
        require(sorted(entries) == sorted(n for n in z.namelist() if n != "files.json"), "file list")
        for name, checksum in entries.items():
            require(digest(z.read(name)) == checksum, name)
        source = json.loads(z.read("checkpoint.json"))
        require(all(meta[k] == v for k, v in source.items()), "checkpoint metadata")
        local = (HERE.parent / "NFE_V2_1_SUMMARY.md").read_text(encoding="utf-8")
        summary = z.read("SUMMARY.md").decode("utf-8")
        require(summary.partition("## ")[2] == local.partition("## ")[2], "summary")
    rows = meta["metrics"]
    expected = {(c, "M1." + str(i)) for c in (1, 2) for i in range(4)}
    require(len(rows) == 8 and {(r["cost"], r["model"]) for r in rows} == expected, "cases")
    for row in rows:
        base = next(r for r in rows if r["cost"] == row["cost"] and r["model"] == "M1.0")
        require(row["n"] == base["n"] and isclose(row["unit_pf"], base["unit_pf"]), "risk PF")
        require(isclose(row["ret_pct"], row["pnl_usdt"] / 600), "equal-capital return")
    print("Public checkpoint verified. 8 cases.")


def verify_local(meta, original):
    require(digest(original.read_bytes()) == meta["original_sha256"], "original ZIP")
    with ZipFile(original) as z:
        for name, checksum in meta["source_manifests"].items():
            require(digest(z.read(name)) == checksum, name)
        with z.open(meta["paired_ledger"]) as raw:
            trades = list(csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig")))
    require(len(trades) == sum(r["n"] for r in meta["metrics"]), "ledger size")
    for row in meta["metrics"]:
        case = [t for t in trades if int(t["cost"]) == row["cost"] and t["model"] == row["model"]]
        require(len({t["id"] for t in case}) == len(case) == row["n"], "trade IDs")
        cash = [float(t["pnl"]) for t in case]
        unit = [x / float(t["risk"]) for x, t in zip(cash, case)]
        require(isclose(sum(cash), row["pnl_usdt"], abs_tol=1e-7), "PnL")
        require(isclose(pf(cash), row["account_pf"]), "account PF")
        require(isclose(pf(unit), row["unit_pf"]), "unit PF")
        require(isclose(pf([1.5 * x for x in cash]), pf(cash)), "uniform scaling")
    print("Local archive verified.", len(trades), "paired ledger rows.")


if __name__ == "__main__":
    if len(sys.argv) > 2:
        sys.exit("Usage: verify_checkpoint.py [original.zip]")
    checkpoint = json.loads((HERE / "checkpoint.json").read_text(encoding="utf-8"))
    verify_public(checkpoint)
    if len(sys.argv) == 2:
        verify_local(checkpoint, Path(sys.argv[1]))
