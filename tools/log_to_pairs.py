#!/usr/bin/env python3
"""
tools/log_to_pairs.py

Parse matching lines from a log file and attach real similarity scores
(from pairwise_similarity.csv) if available.

Usage (example):
  pdm run python tools/log_to_pairs.py \
    --log logs/logs.log \
    --sim logs/pairwise_similarity.csv \
    --out logs/matching_for_ui.csv

Outputs:
  CSV with header: A_ID,B_ID,Score
"""

from __future__ import annotations
import re
import argparse
from pathlib import Path
import pandas as pd
import csv
import sys

PAT = re.compile(r"\b(\d+)\s+is\s+matched\s+to\s+(\d+)\b", flags=re.IGNORECASE)

def parse_log_pairs(log_path: Path):
    pairs = []
    with log_path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            m = PAT.search(line)
            if m:
                a, b = m.group(1), m.group(2)
                # Keep as strings
                pairs.append((a.strip(), b.strip()))
    return pairs

def load_similarity(sim_path: Path):
    if not sim_path.exists():
        return None
    try:
        df = pd.read_csv(sim_path, index_col=0, dtype=str)
        # convert entries to float, but keep index/cols as strings
        df = df.applymap(lambda x: float(x) if pd.notna(x) and str(x).strip()!="" else float("nan"))
        # ensure index/columns are strings
        df.index = df.index.astype(str)
        df.columns = df.columns.astype(str)
        return df
    except Exception as e:
        print(f"[WARN] Failed to load similarity matrix: {e}", file=sys.stderr)
        return None

def score_for_pair(sim_df, a, b):
    # look up a->b, if not found try b->a, else return None
    try:
        return float(sim_df.at[a, b])
    except Exception:
        try:
            return float(sim_df.at[b, a])
        except Exception:
            return None

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--log", default="logs/logs.log", help="Path to log file")
    p.add_argument("--sim", default="logs/pairwise_similarity.csv", help="Path to pairwise similarity CSV (optional)")
    p.add_argument("--out", default="logs/matching_for_ui.csv", help="Output CSV path (A_ID,B_ID,Score)")
    p.add_argument("--missing-score", choices=["zero","one","nan"], default="nan",
                   help="What to fill when score missing in similarity matrix: zero / one / nan (default nan)")
    args = p.parse_args()

    log_path = Path(args.log)
    sim_path = Path(args.sim)
    out_path = Path(args.out)

    if not log_path.exists():
        print(f"[ERROR] Log file not found: {log_path}", file=sys.stderr)
        raise SystemExit(1)

    pairs = parse_log_pairs(log_path)
    if not pairs:
        print("[WARN] No matching lines found in log.", file=sys.stderr)

    sim_df = load_similarity(sim_path) if sim_path.exists() else None
    rows = []
    for a, b in pairs:
        score = None
        if sim_df is not None:
            score = score_for_pair(sim_df, a, b)
        if score is None:
            if args.missing_score == "zero":
                score = 0.0
            elif args.missing_score == "one":
                score = 1.0
            else:
                score = ""  # empty -> papaparse will parse as blank -> treated as 0 by UI? (UI casts Number)
        rows.append((a, b, score))

    # write CSV
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["A_ID", "B_ID", "Score"])
        for a,b,s in rows:
            writer.writerow([a, b, "" if s=="" else float(s)])

    print(f"[OK] Wrote {len(rows)} pairs to: {out_path}")

if __name__ == "__main__":
    main()
