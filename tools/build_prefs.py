#!/usr/bin/env python3
"""
CSV survey -> similarity -> preference rankings -> gale-shapley config.yaml

Usage:
  pdm run python tools/build_prefs.py \
    --input responses.csv \
    --group-col Group \
    --proposer-name Intl --responder-name CN \
    --out-config config/config.generated.yaml \
    --out-sim pairwise_similarity.csv
"""

from __future__ import annotations
import argparse
from pathlib import Path
from typing import Dict, List, Tuple
import pandas as pd
import numpy as np
import yaml

# 1) 定义问卷字段与类型（你可以按实际问卷改写映射）
# type: 'ordinal' 用有序映射算相似度；'nominal' 用等同/不等（汉明相似）
ATTR_META = {
    "Sleep Schedule": {
        "type": "ordinal",
        "map": {"early": 0, "regular": 1, "late": 2},
    },
    "Smoking Tolerance": {
        "type": "ordinal",
        "map": {"low": 0, "medium": 1, "high": 2},
    },
    "Tidiness Level": {
        "type": "ordinal",
        "map": {"low": 0, "medium": 1, "high": 2},
    },
    "Study Habits": {
        "type": "ordinal",
        "map": {"solo": 0, "mixed": 1, "group": 2},
    },
    "Social Level": {
        "type": "ordinal",
        "map": {"low": 0, "medium": 1, "high": 2},
    },
}

# 2) 每个维度的权重（可调），数值越大影响越大
WEIGHTS = {
    "Sleep Schedule": 1.0,
    "Smoking Tolerance": 1.0,
    "Tidiness Level": 1.0,
    "Study Habits": 0.8,
    "Social Level": 0.8,
}

def _encode_row(row: pd.Series) -> Dict[str, float | str]:
    out = {}
    for col, meta in ATTR_META.items():
        val = str(row[col]).strip().lower()
        if meta["type"] == "ordinal":
            m = meta["map"]
            if val not in m:
                raise ValueError(
                    f"Value '{row[col]}' not in mapping for '{col}'. "
                    f"Allowed: {list(m.keys())}"
                )
            out[col] = float(m[val])
        else:
            out[col] = val
    return out

def _similarity(a: Dict[str, float | str], b: Dict[str, float | str]) -> float:
    """Return weighted similarity in [0,1]."""
    score = 0.0
    w_sum = 0.0
    for col, meta in ATTR_META.items():
        w = WEIGHTS.get(col, 1.0)
        if meta["type"] == "ordinal":
            max_gap = max(meta["map"].values()) - min(meta["map"].values())
            gap = abs(float(a[col]) - float(b[col]))
            sim = 1.0 - (gap / max_gap) if max_gap > 0 else 1.0
        else:  # nominal
            sim = 1.0 if a[col] == b[col] else 0.0
        score += w * sim
        w_sum += w
    return score / w_sum if w_sum > 0 else 0.0

def build_similarity_matrix(df: pd.DataFrame, name_col: str) -> pd.DataFrame:
    enc = {row[name_col]: _encode_row(row) for _, row in df.iterrows()}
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

def rankings_from_similarity(
    sim: pd.DataFrame, candidates: List[str]
) -> Dict[str, List[str]]:
    """For each row entity, sort candidates by similarity desc, tie-break by name asc."""
    out: Dict[str, List[str]] = {}
    for me in sim.index:
        # Only consider candidates (usually the opposite side)
        s = sim.loc[me, candidates]
        # Build small DF to allow multi-key sort: score desc, name asc
        df = s.reset_index()
        df.columns = ["name", "score"]
        df = df.sort_values(by=["score", "name"], ascending=[False, True], kind="mergesort")
        out[me] = df["name"].tolist()
    return out


def make_yaml_config(
    proposers_rank: Dict[str, List[str]],
    responders_rank: Dict[str, List[str]],
    proposer_side_name: str,
    responder_side_name: str,
    log_file: str = "logs.log",
) -> Dict:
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
    p.add_argument("--name-col", default="Name")
    p.add_argument("--group-col", default="Group", help="Column splitting two sides")
    p.add_argument("--proposer-name", default="GroupA")
    p.add_argument("--responder-name", default="GroupB")
    p.add_argument("--out-config", default="config/config.generated.yaml")
    p.add_argument("--out-sim", default="pairwise_similarity.csv")
    args = p.parse_args()

    df = pd.read_csv(args.input)
    needed = [args.name_col, args.group_col] + list(ATTR_META.keys())
    for col in needed:
        if col not in df.columns:
            raise SystemExit(f"Missing column '{col}' in CSV. Needed: {needed}")

    # 构造相似度矩阵
    sim = build_similarity_matrix(df, name_col=args.name_col)
    Path(args.out_sim).parent.mkdir(parents=True, exist_ok=True)
    sim.to_csv(args.out_sim, index=True)

# 拆分两边 —— 更稳健：优先使用命令行指定的 proposer/responder 名称（若存在）
    all_groups = list(dict.fromkeys(df[args.group_col].astype(str)))
    names = df[args.name_col].astype(str).tolist()
    groups = df[args.group_col].astype(str).tolist()

    if len(set(groups)) != 2:
        # existing fallback logic (unchanged)
        print("[WARN] Detected !=2 groups. Will attempt to split by alphabetical order.")
        uniq = sorted(set(groups))
        if len(uniq) == 1:
            half = len(names) // 2
            left_names = names[:half]
            right_names = names[half:]
            left_label, right_label = args.proposer_name, args.responder_name
        else:
            g1 = uniq[0]; g2 = uniq[1]
            left_names = [n for n, g in zip(names, groups) if g == g1]
            right_names = [n for n, g in zip(names, groups) if g == g2]
            left_label, right_label = args.proposer_name or g1, args.responder_name or g2
    else:
        # two groups exist
        uniq = list(dict.fromkeys(df[args.group_col].astype(str)))
        g1, g2 = uniq[0], uniq[1]

        # If user explicitly provided proposer/responder names that match groups, respect them
        if args.proposer_name and args.proposer_name in uniq and args.responder_name and args.responder_name in uniq:
            left_names = [n for n,g in zip(names, groups) if g == args.proposer_name]
            right_names = [n for n,g in zip(names, groups) if g == args.responder_name]
            left_label, right_label = args.proposer_name, args.responder_name
        else:
            # fallback: choose proposer to be the smaller group (stable backward-compat)
            left_names = [n for n,g in zip(names, groups) if g == g1]
            right_names = [n for n,g in zip(names, groups) if g == g2]
            if len(left_names) <= len(right_names):
                left_label, right_label = args.proposer_name or g1, args.responder_name or g2
            else:
                left_names, right_names = right_names, left_names
                left_label, right_label = args.proposer_name or g2, args.responder_name or g1

    # 生成两侧的偏好排序
    proposers_rank = rankings_from_similarity(sim.loc[left_names, :], right_names)
    responders_rank = rankings_from_similarity(sim.loc[right_names, :], left_names)

    # 写 YAML 配置
    cfg = make_yaml_config(
        proposers_rank=proposers_rank,
        responders_rank=responders_rank,
        proposer_side_name=left_label,
        responder_side_name=right_label,
    )
    outp = Path(args.out_config)
    outp.parent.mkdir(parents=True, exist_ok=True)
    with outp.open("w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)

    print(f"[OK] Wrote similarity matrix to: {args.out_sim}")
    print(f"[OK] Wrote gale-shapley config to: {args.out_config}")
    print(f"[INFO] PROPOSERS={len(proposers_rank)} RESPONDERS={len(responders_rank)}")

if __name__ == "__main__":
    main()
