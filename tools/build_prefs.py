#!/usr/bin/env python3
"""CSV survey -> similarity -> preference rankings -> gale-shapley config.yaml

pdm run python tools/build_prefs.py \
  --input realdata.csv \
  --name-col DummyID \
  --group-col "Preferred Floor Type" \
  --proposer-name group1 --responder-name group2 \
  --out-config config/config.yaml \
  --out-sim logs/pairwise_similarity.csv
"""

from __future__ import annotations
import argparse
from pathlib import Path
from typing import Dict, List
import pandas as pd
import numpy as np
import yaml

# 硬需求列，只要不同则不能匹配
HARD_ATTRS = [
       "Are you open to living in a room with a non-openable window?"
]

# 1) 定义问卷字段与类型
# type: 'ordinal' 用数值距离算相似度；'nominal' 用相等/NoPref=0.5
ATTR_META = {
    "Courtyard Preference 1": {"type": "nominal"},
    "Room Type Preference 1": {"type": "nominal"},

    "I plan on going to bed:  (NO) before 11 PM, (YES) after 1 AM, (No Pref) between 11 PM and 1 AM": {"type": "nominal"},
    "I plan on waking up before 8 AM": {"type": "nominal"},
    "I prefer the room to be this type of space:  (NO) social, (YES) study, (No Pref) balanced": {"type": "nominal"},
    "I am considered to be a: (NO) social, (YES) private, (No Pref) balanced person": {"type": "nominal"},
    "I am considered:  (NO) messier than most, (YES) tidier than most, (No Pref) normal tidy/messy person": {"type": "nominal"},
}

# 2) 每个维度的权重(目前都一样)
WEIGHTS = {col: 1.0 for col in ATTR_META.keys()}

def _encode_row(row: pd.Series) -> Dict[str, str]:
    out = {}
    for col in ATTR_META.keys():
        val = str(row[col]).strip()
        out[col] = val
    return out

def _similarity(a: Dict[str, str], b: Dict[str, str]) -> float:
    """Return weighted similarity in [0,1]."""
    # hard constraint
    for col in HARD_ATTRS:
        if col in a and col in b:
            if str(a[col]).lower() != str(b[col]).lower():
                return 0.0  # 硬需求不满足 → 不可能配对

    score = 0.0
    w_sum = 0.0
    for col in ATTR_META.keys():
        w = WEIGHTS.get(col, 1.0)
        val1, val2 = a[col], b[col]

        if val1 == val2:
            sim = 1.0
        elif "No Pref" in (val1, val2):
            sim = 0.5
        else:
            sim = 0.0

        score += w * sim
        w_sum += w
    return score / w_sum if w_sum > 0 else 0.0

def build_similarity_matrix(df: pd.DataFrame, name_col: str) -> pd.DataFrame:
    enc = {str(row[name_col]): _encode_row(row) for _, row in df.iterrows()}
    names = list(enc.keys())
    n = len(names)
    mat = np.zeros((n, n), dtype=float)
    for i, ni in enumerate(names):
        for j, nj in enumerate(names):
            if i == j:
                mat[i, j] = 0.0
            else:
                mat[i, j] = _similarity(enc[ni], enc[nj])
    return pd.DataFrame(mat, index=names, columns=names)


def rankings_from_similarity(sim: pd.DataFrame, candidates: List[str]) -> Dict[str, List[str]]:
    """For each row entity, sort candidates by similarity desc, tie-break by name asc."""
    out: Dict[str, List[str]] = {}
    for me in sim.index:
        s = sim.loc[me, candidates]
        df = s.reset_index()
        df.columns = ["name", "score"]
        df = df[df["score"] > 0.0]  # 只保留相似度大于 0 的候选人
        df = df.sort_values(by=["score", "name"], ascending=[False, True], kind="mergesort")
        out[me] = df["name"].tolist()
    return out

def make_yaml_config(proposers_rank, responders_rank, proposer_side_name, responder_side_name, log_file="logs.log") -> Dict:
    return {
        "PROPOSER_SIDE_NAME": proposer_side_name,
        "RESPONDER_SIDE_NAME": responder_side_name,
        "NUMBER_OF_PROPOSERS": len(proposers_rank),
        "NUMBER_OF_RESPONDERS": len(responders_rank),
        "PREFERENCE_TYPE": "input",
        "LOG_FILE_NAME": log_file,
        "PROPOSERS": proposers_rank,
        "RESPONDERS": responders_rank,
    }

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True, help="CSV file of responses")
    p.add_argument("--name-col", default="DummyID")
    p.add_argument("--group-col", default=None, help="Optional column splitting two sides")
    p.add_argument("--proposer-name", default="group1")
    p.add_argument("--responder-name", default="group2")
    p.add_argument("--out-config", default="config/config.generated.yaml")
    p.add_argument("--out-sim", default="pairwise_similarity.csv")
    args = p.parse_args()

    df = pd.read_csv(args.input)

    needed = [args.name_col] + list(ATTR_META.keys())
    for col in needed:
        if col not in df.columns:
            raise SystemExit(f"Missing column '{col}' in CSV. Needed: {needed}")

    sim = build_similarity_matrix(df, name_col=args.name_col)
    Path(args.out_sim).parent.mkdir(parents=True, exist_ok=True)
    sim.to_csv(args.out_sim, index=True)

    names = df[args.name_col].astype(str).tolist()

    left_names, right_names = [], []
    if args.group_col and args.group_col in df.columns:
        groups = df[args.group_col].astype(str).tolist()
        uniq = list(dict.fromkeys(groups))
        if len(uniq) == 2:
            # 正常分组
            left_names = [n for n, g in zip(names, groups) if g == uniq[0]]
            right_names = [n for n, g in zip(names, groups) if g == uniq[1]]
        else:
            print(f"[WARN] Detected {len(uniq)} unique groups, will ignore and randomly split.")
    if not left_names or not right_names:
        np.random.shuffle(names)
        half = len(names) // 2
        left_names, right_names = names[:half], names[half:]

    proposers_rank = rankings_from_similarity(sim.loc[left_names, :], right_names)
    responders_rank = rankings_from_similarity(sim.loc[right_names, :], left_names)

    cfg = make_yaml_config(proposers_rank, responders_rank, args.proposer_name, args.responder_name)
    outp = Path(args.out_config)
    outp.parent.mkdir(parents=True, exist_ok=True)
    with outp.open("w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)

    print(f"[OK] Wrote similarity matrix to: {args.out_sim}")
    print(f"[OK] Wrote gale-shapley config to: {args.out_config}")
    print(f"[INFO] PROPOSERS={len(proposers_rank)} RESPONDERS={len(responders_rank)}")

if __name__ == "__main__":
    main()
