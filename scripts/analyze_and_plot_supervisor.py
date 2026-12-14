#!/usr/bin/env python3
"""
RouteBudget Lab — Comprehensive Fair Statistical Analysis & 300-DPI Figure Generator (2026-12-12)

Consumes VERIFIED_RESULTS.csv (cohorts A, B, C) and produces:
  - experiments/SUMMARY_STATS.json (complete exact statistics for manuscript tables & prose)
  - experiments/PAIRWISE_COMPARISONS.csv
  - experiments/PER_MAP_AND_LOMO.csv
  - figures/fig1_architecture.png .. fig6_warehouse_anytime_demo.png (300 DPI, grayscale-safe)
"""
from __future__ import annotations

import csv
import json
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np
from scipy import stats


def pct_improvement(comp_cost: float, iar_cost: float) -> float:
    if comp_cost == 0:
        return 0.0
    return 100.0 * (comp_cost - iar_cost) / comp_cost


def bootstrap_mean_ci(diffs: List[float], n_boot: int = 10000, seed: int = 42) -> Tuple[float, float]:
    if not diffs:
        return (0.0, 0.0)
    arr = np.asarray(diffs, dtype=float)
    if len(arr) == 1 or np.all(arr == arr[0]):
        return (float(arr[0]), float(arr[0]))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
    means = arr[idx].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return (float(lo), float(hi))


def exact_sign_p(wins: int, losses: int) -> float:
    n = wins + losses
    if n == 0:
        return 1.0
    return float(stats.binomtest(wins, n, 0.5, alternative="two-sided").pvalue)


def wilcoxon_p(diffs: List[float]) -> float:
    nz = [d for d in diffs if d != 0]
    if len(nz) == 0:
        return 1.0
    if len(nz) == 1:
        return 1.0
    try:
        res = stats.wilcoxon(nz, zero_method="wilcox", alternative="two-sided", method="auto")
        return float(res.pvalue)
    except Exception:
        return 1.0


def holm_adjust(pvals: List[float]) -> List[float]:
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adj = [1.0] * m
    running_max = 0.0
    for rank, idx in enumerate(order):
        val = min(1.0, pvals[idx] * (m - rank))
        running_max = max(running_max, val)
        adj[idx] = running_max
    return adj


def summarize_pair(rows_a: Dict[str, Dict[str, Any]], rows_b: Dict[str, Dict[str, Any]], label: str, scope: str, pol_a: str, pol_b: str) -> Dict[str, Any]:
    keys = sorted(set(rows_a.keys()) & set(rows_b.keys()))
    diffs: List[float] = []
    pcts: List[float] = []
    by_map: Dict[str, List[float]] = defaultdict(list)
    by_inst: Dict[str, List[float]] = defaultdict(list)
    wins = ties = losses = 0
    for k in keys:
        ra, rb = rows_a[k], rows_b[k]
        assert ra["initial_plan_sha256"] == rb["initial_plan_sha256"], f"Init hash mismatch on {k}"
        ca = float(ra["cost_at_deadline"])
        cb = float(rb["cost_at_deadline"])
        d = ca - cb  # Negative favors Policy A (lower arrival cost)
        diffs.append(d)
        pcts.append(pct_improvement(cb, ca))
        by_map[ra["map"]].append(d)
        by_inst[f"{ra['map']}__s{ra['scen_idx']}"].append(d)
        if d < 0:
            wins += 1
        elif d > 0:
            losses += 1
        else:
            ties += 1
    mean_d = float(np.mean(diffs)) if diffs else 0.0
    med_d = float(np.median(diffs)) if diffs else 0.0
    mean_pct = float(np.mean(pcts)) if pcts else 0.0
    med_pct = float(np.median(pcts)) if pcts else 0.0
    ci_lo, ci_hi = bootstrap_mean_ci(diffs)
    sp = exact_sign_p(wins, losses)
    wp = wilcoxon_p(diffs)

    # Map-clustered sensitivity
    map_means = {m: float(np.mean(vs)) for m, vs in sorted(by_map.items())}
    m_vals = list(map_means.values())
    m_wins = sum(1 for v in m_vals if v < 0)
    m_ties = sum(1 for v in m_vals if v == 0)
    m_losses = sum(1 for v in m_vals if v > 0)
    m_wilc_p = wilcoxon_p(m_vals)

    # Instance-clustered sensitivity
    inst_vals = [float(np.mean(vs)) for _, vs in sorted(by_inst.items())]
    i_wins = sum(1 for v in inst_vals if v < 0)
    i_ties = sum(1 for v in inst_vals if v == 0)
    i_losses = sum(1 for v in inst_vals if v > 0)
    i_wilc_p = wilcoxon_p(inst_vals)

    # Leave-one-map-out (LOMO) sensitivity
    lomo = {}
    for drop_m in sorted(by_map.keys()):
        rem = [d for m, vs in by_map.items() if m != drop_m for d in vs]
        lomo[drop_m] = float(np.mean(rem)) if rem else 0.0

    return {
        "label": label,
        "scope": scope,
        "policy_a": pol_a,
        "policy_b": pol_b,
        "n": len(keys),
        "wins": wins,
        "ties": ties,
        "losses": losses,
        "wtl": f"{wins}/{ties}/{losses}",
        "mean_diff": round(mean_d, 2),
        "median_diff": round(med_d, 2),
        "mean_pct_imp": round(mean_pct, 3),
        "median_pct_imp": round(med_pct, 3),
        "ci_lo": round(ci_lo, 2),
        "ci_hi": round(ci_hi, 2),
        "sign_p": sp,
        "wilcoxon_p": wp,
        "holm_p": None,
        "map_cluster_wtl": f"{m_wins}/{m_ties}/{m_losses}",
        "map_cluster_mean": round(float(np.mean(m_vals)) if m_vals else 0.0, 2),
        "map_cluster_wilcoxon_p": m_wilc_p,
        "instance_cluster_wtl": f"{i_wins}/{i_ties}/{i_losses}",
        "instance_cluster_wilcoxon_p": i_wilc_p,
        "per_map_means": {m: round(v, 2) for m, v in map_means.items()},
        "lomo_min_mean": round(min(lomo.values()), 2) if lomo else 0.0,
        "lomo_max_mean": round(max(lomo.values()), 2) if lomo else 0.0,
        "lomo_means": {m: round(v, 2) for m, v in lomo.items()},
    }


def make_figures(out_dir: Path, rows: List[Dict[str, Any]], summary: Dict[str, Any]) -> None:
    fig_dir = out_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 9,
        "axes.titlesize": 10,
        "axes.labelsize": 9,
        "xtick.labelsize": 8.5,
        "ytick.labelsize": 8.5,
        "legend.fontsize": 8,
        "figure.dpi": 300,
        "savefig.dpi": 300,
    })

    # --- Fig 1: Clean Architecture Schematic ---
    fig, ax = plt.subplots(figsize=(7.4, 3.45))
    ax.set_xlim(0, 10.6)
    ax.set_ylim(0, 4.6)
    ax.axis("off")

    def box(x, y, w, h, title, body, fc="#F3F4F6", ec="#111827", lw=1.2):
        r = mpatches.FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.06,rounding_size=0.08",
                                    facecolor=fc, edgecolor=ec, linewidth=lw)
        ax.add_patch(r)
        ax.text(x + w / 2, y + h - 0.22, title, ha="center", va="top", fontsize=7.8, fontweight="bold", color="#111827")
        ax.text(x + w / 2, y + h - 0.50, body, ha="center", va="top", fontsize=7.3, color="#1F2937", linespacing=1.28)

    def arrow(x1, y1, x2, y2, lbl="", lx=0, ly=0, style="-|>", rad=0.0):
        ax.annotate("", xy=(x2, y2), xytext=(x1, y1),
                    arrowprops=dict(arrowstyle=style, color="#111827", lw=1.1,
                                    connectionstyle=f"arc3,rad={rad}"))
        if lbl:
            ax.text((x1 + x2) / 2 + lx, (y1 + y2) / 2 + ly, lbl, fontsize=6.9, ha="center", va="center",
                    bbox=dict(boxstyle="round,pad=0.14", fc="white", ec="none", alpha=0.92))

    box(0.15, 2.55, 2.20, 1.55, "1. Immutable Incumbent", "Plan $\\Pi_v$, Cost $C_v$,\nPathTable $R_v$, Versions\n(Always valid at $t \\leq B$)", fc="#E5E7EB")
    box(2.85, 2.55, 2.40, 1.55, "2. Preempted Repair", "Selector (Random / BALANCE)\nPrioritized Space-Time A*\nSlice Budget ($\\tau$ / $E_{\\max}$)", fc="#FFFFFF")
    box(6.05, 2.55, 2.15, 1.55, "3. Atomic Commit", "Full-plan validator\nStrict $C' < C_v$ & $t \\leq B$\nRollback on late/fail", fc="#E5E7EB")
    box(8.70, 2.55, 1.75, 1.55, "4. Deadline Plan", "Dual validated:\nC++ rbl_validate\n+ Pure Python", fc="#F9FAFB")

    box(0.15, 0.20, 2.95, 1.65, "5. Bounded Store ($K=2$)", "Macro-prefix $(N_c, \\sigma_c, r, P_c, v_c)$\nSkip empty ($r=0$); StopReason $\\mu_c$\nPeak $\\leq 29$ KB (incl. versions)", fc="#F9FAFB")
    box(3.65, 0.20, 2.95, 1.65, "6. IAR Scheduler (Alg. 2)", "Classify stall ($\\Phi_{\\mathrm{det}}$ vs Timer)\nCooldown $C=3$, MaxDefer$=2$\nWake deferred on $v_{\\mathrm{cur}} \\neq v_{\\mathrm{fail}}$", fc="#FFFFFF")
    box(7.45, 0.20, 3.00, 1.65, "7. Two-Stage Validator", "Stage 1: $O(1)$ version match\nStage 2: Mutated/Vertex/Swap/\nGoal/Cost-bound check", fc="#E5E7EB")

    arrow(2.42, 3.32, 2.78, 3.32)
    arrow(5.32, 3.32, 5.98, 3.32, "Complete", ly=0.22)
    arrow(8.27, 3.32, 8.63, 3.32)
    arrow(7.10, 4.18, 1.25, 4.18, "Incumbent $v \\leftarrow v+1$", ly=0.22, rad=0.10)
    arrow(3.95, 2.48, 2.10, 1.92, "Slice stop ($r>0$)", lx=-0.25, ly=0.05)
    arrow(3.17, 1.02, 3.58, 1.02)
    arrow(6.67, 1.02, 7.38, 1.02, "Wake/\nCheck", ly=0.28)
    arrow(8.30, 1.92, 4.75, 2.48, "Compatible -> Resume", lx=0.35, ly=0.05)

    plt.tight_layout(pad=0.2)
    fig.savefig(fig_dir / "fig1_architecture.png", bbox_inches="tight")
    plt.close(fig)

    # --- Fig 2: Regime Breakdown (IAR vs DISCARD and IAR vs FIFO) ---
    reg_order = ["timer_0.5ms", "timer_1.0ms", "combined_5ms_500", "expansion_500"]
    reg_labels = ["Timer\n0.5 ms", "Timer\n1.0 ms", "Combined\n5 ms + 500", "Expansion\n500"]
    iar_vs_disc = [summary["core_by_regime"][r]["IAR_vs_DISCARD"] for r in reg_order]
    iar_vs_fifo = [summary["core_by_regime"][r]["IAR_vs_FIFO"] for r in reg_order]

    x = np.arange(len(reg_order))
    w = 0.36
    fig, ax = plt.subplots(figsize=(6.8, 3.5))
    vals_d = [-d["mean_diff"] for d in iar_vs_disc]
    err_d_lo = [max(0.0, (-d["mean_diff"]) - (-d["ci_hi"])) for d in iar_vs_disc]
    err_d_hi = [max(0.0, (-d["ci_lo"]) - (-d["mean_diff"])) for d in iar_vs_disc]
    vals_f = [-d["mean_diff"] for d in iar_vs_fifo]
    err_f_lo = [max(0.0, (-d["mean_diff"]) - (-d["ci_hi"])) for d in iar_vs_fifo]
    err_f_hi = [max(0.0, (-d["ci_lo"]) - (-d["mean_diff"])) for d in iar_vs_fifo]

    b1 = ax.bar(x - w/2, vals_d, w, yerr=[err_d_lo, err_d_hi], capsize=3,
                color="#1F2937", edgecolor="black", label="IAR saving over DISCARD")
    b2 = ax.bar(x + w/2, vals_f, w, yerr=[err_f_lo, err_f_hi], capsize=3,
                color="#9CA3AF", edgecolor="black", hatch="//", label="IAR saving over Legacy FIFO")
    ax.axhline(0, color="black", lw=0.8)
    ax.set_xticks(x)
    ax.set_xticklabels(reg_labels)
    ax.set_ylabel("Mean Deadline SoC Saving (steps, higher = better)")
    ax.set_title("Core Confirmation (n=12 tasks/regime): IAR Deadline Cost Savings with 95% Bootstrap CI")
    ax.grid(axis="y", linestyle=":", alpha=0.5)
    ax.legend(frameon=True, loc="upper left")
    for bars, items, e_hi in [(b1, iar_vs_disc, err_d_hi), (b2, iar_vs_fifo, err_f_hi)]:
        for bar, it, eh in zip(bars, items, e_hi):
            h = bar.get_height()
            top = h + eh + 8
            ax.text(bar.get_x() + bar.get_width()/2, top, f"{h:+.1f}\n({it['wtl']})",
                    ha="center", va="bottom", fontsize=7.0)
    ymin, ymax = ax.get_ylim()
    ax.set_ylim(min(ymin, -30), max(ymax, 375))
    plt.tight_layout()
    fig.savefig(fig_dir / "fig2_core_regime_comparison.png", bbox_inches="tight")
    plt.close(fig)

    # --- Fig 3: Per-Map Savings (Tier A vs Tier B) ---
    maps_order = ["maze-32-32-2", "warehouse-10-20-10-2-1", "random-64-64-20", "room-64-64-8", "warehouse-20-40-10-2-1", "ost003d"]
    short_m = ["maze-32\n(Tier A)", "wh-10-20\n(Tier A)", "rand-64\n(Tier B)", "room-64\n(Tier B)", "wh-20-40\n(Tier B)", "ost003d\n(Tier B)"]
    pm_d = [-summary["core_pooled"]["IAR_vs_DISCARD"]["per_map_means"][m] for m in maps_order]
    pm_f = [-summary["core_pooled"]["IAR_vs_FIFO"]["per_map_means"][m] for m in maps_order]
    x = np.arange(len(maps_order))
    fig, ax = plt.subplots(figsize=(7.0, 3.4))
    ax.bar(x - w/2, pm_d, w, color="#1F2937", edgecolor="black", label="IAR saving over DISCARD")
    ax.bar(x + w/2, pm_f, w, color="#9CA3AF", edgecolor="black", hatch="//", label="IAR saving over Legacy FIFO")
    ax.axvline(1.5, color="#4B5563", linestyle="--", lw=1.0)
    ax.axhline(0, color="black", lw=0.8)
    ax.set_xticks(x)
    ax.set_xticklabels(short_m)
    ax.set_ylabel("Mean Deadline SoC Saving (steps)")
    ax.set_title("Per-Map Paired Savings Across 6 Maps (8 Tasks/Map; Tier A vs. Tier B Fresh Scenarios)")
    ax.grid(axis="y", linestyle=":", alpha=0.5)
    ax.legend(loc="upper right", frameon=True)
    for i, (vd, vf) in enumerate(zip(pm_d, pm_f)):
        ax.text(i - w/2, max(0, vd) + 7, f"{vd:+.0f}", ha="center", va="bottom", fontsize=7.5)
        ax.text(i + w/2, max(0, vf) + 7, f"{vf:+.1f}" if abs(vf) < 1 else f"{vf:+.0f}", ha="center", va="bottom", fontsize=7.5)
    ax.set_ylim(-15, max(pm_d) * 1.18)
    plt.tight_layout()
    fig.savefig(fig_dir / "fig3_per_map_lomo.png", bbox_inches="tight")
    plt.close(fig)

    # --- Fig 4: Reason-Awareness Isolation & Live Stage 2 Lifecycle ---
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.2, 3.2))
    # Left panel: Repeated expansions & deadline cost diff vs IAR across schedulers
    pol_list = ["RESUMPTION_NO_PA", "STALL_ONLY_RESUME", "REASON_BLIND_DEFER", "STOP_AWARE_RESUME"]
    pol_lbls = ["Legacy\nFIFO", "Stall-Only\n(m=1)", "Reason-Blind\nDefer", "IAR\n(Stop-Aware)"]
    rep_m = [summary["core_policy_totals"][p]["repeated_expansions"] / 1e6 for p in pol_list]
    colors = ["#D1D5DB", "#9CA3AF", "#6B7280", "#111827"]
    bars = ax1.bar(range(4), rep_m, color=colors, edgecolor="black")
    ax1.set_xticks(range(4))
    ax1.set_xticklabels(pol_lbls)
    ax1.set_ylabel("Repeated Expansions (Millions, 48 tasks)")
    ax1.set_title("(a) Wasted Repeated Search Work")
    ax1.grid(axis="y", linestyle=":", alpha=0.5)
    for b, v in zip(bars, rep_m):
        ax1.text(b.get_x() + b.get_width()/2, v + 0.4, f"{v:.2f}M", ha="center", va="bottom", fontsize=7.5)
    ax1.set_ylim(0, max(rep_m) * 1.18 if rep_m else 1)

    # Right panel: Stage 2 end-to-end funnel for IAR
    s2 = summary["core_policy_totals"]["STOP_AWARE_RESUME"]
    stages = ["Stage 2\nChecked", "Prefix\nRetained", "Resumed\nSlices", "Completed\nRepairs", "Accepted\nCommits"]
    counts = [
        s2["stage2_validations"],
        s2["stage2_compatible_retained"],
        s2["stage2_retained_resumed"],
        s2["stage2_retained_completed"],
        s2["stage2_retained_committed"],
    ]
    bars2 = ax2.bar(range(5), counts, color=["#E5E7EB", "#9CA3AF", "#6B7280", "#374151", "#111827"], edgecolor="black")
    ax2.set_xticks(range(5))
    ax2.set_xticklabels(stages, fontsize=7.5)
    ax2.set_ylabel("Count across 48 Core Tasks")
    ax2.set_title("(b) Live Stage 2 Validation Lifecycle (IAR)")
    ax2.grid(axis="y", linestyle=":", alpha=0.5)
    for b, v in zip(bars2, counts):
        ax2.text(b.get_x() + b.get_width()/2, v + max(counts)*0.02 + 1, str(v), ha="center", va="bottom", fontsize=7.5)
    ax2.set_ylim(0, max(counts) * 1.18 + 5 if counts else 10)
    plt.tight_layout()
    fig.savefig(fig_dir / "fig4_reason_and_stage2_lifecycle.png", bbox_inches="tight")
    plt.close(fig)

    # --- Fig 5: Genuine External BALANCE Selector Study (Cohort C) ---
    fig, ax = plt.subplots(figsize=(6.8, 3.5))
    groups = [
        ("BALANCE Fixed-k\nTimer 1.0 ms (n=24)", summary["balance_fixedk_timer"]["IAR_vs_DISCARD"], summary["balance_fixedk_timer"]["IAR_vs_FIFO"], summary["balance_fixedk_timer"]["IAR_vs_REASON_BLIND"]),
        ("BALANCE Fixed-k\nCombined (n=12)", summary["balance_fixedk_combined"]["IAR_vs_DISCARD"], summary["balance_fixedk_combined"]["IAR_vs_FIFO"], summary["balance_fixedk_combined"]["IAR_vs_REASON_BLIND"]),
        ("BALANCE Bi-Level\nPooled (n=8)", summary["balance_bilevel_pooled"]["IAR_vs_DISCARD"], summary["balance_bilevel_pooled"]["IAR_vs_FIFO"], None),
    ]
    x = np.arange(len(groups))
    w3 = 0.25
    d_vals = [-g[1]["mean_diff"] for g in groups]
    f_vals = [-g[2]["mean_diff"] for g in groups]
    r_vals = [-g[3]["mean_diff"] if g[3] else 0.0 for g in groups]
    b_d = ax.bar(x - w3, d_vals, w3, color="#111827", edgecolor="black", label="IAR vs. BALANCE+DISCARD")
    b_f = ax.bar(x, f_vals, w3, color="#9CA3AF", edgecolor="black", hatch="//", label="IAR vs. BALANCE+FIFO")
    b_r = ax.bar(x[:2] + w3, r_vals[:2], w3, color="#E5E7EB", edgecolor="black", hatch="..", label="IAR vs. BALANCE+ReasonBlind")
    ax.axhline(0, color="black", lw=0.8)
    ax.set_xticks(x)
    ax.set_xticklabels([g[0] for g in groups])
    ax.set_ylabel("Mean Deadline SoC Saving (steps)")
    ax.set_title("External Upstream BALANCE Selector on Fresh Scenarios (random-17, 18, 20)", pad=22)
    ax.grid(axis="y", linestyle=":", alpha=0.5)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.13), ncol=3, frameon=True, fontsize=7.6)
    for bar, v in zip(b_d, d_vals):
        ax.text(bar.get_x() + bar.get_width()/2, v + 3.5, f"{v:+.1f}", ha="center", va="bottom", fontsize=7.6)
    for bar, v in zip(b_f, f_vals):
        ax.text(bar.get_x() + bar.get_width()/2, v + 3.5, f"{v:+.1f}", ha="center", va="bottom", fontsize=7.6)
    for bar, v in zip(b_r, r_vals[:2]):
        ax.text(bar.get_x() + bar.get_width()/2, v + (3.5 if v >= 0 else -4.0), f"{v:+.1f}", ha="center", va="bottom" if v >= 0 else "top", fontsize=7.6)
    ax.set_ylim(-24, max(d_vals) * 1.20)
    plt.tight_layout()
    fig.savefig(fig_dir / "fig5_balance_external_study.png", bbox_inches="tight")
    plt.close(fig)

    # --- Fig 6: Dual-Panel Anytime Cost-vs-Time Warehouse Trajectories ---
    raw_a = out_dir / "experiments" / "raw" / "A_core"
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.4, 3.2))
    curves = [
        ("DISCARD_NO_PA", "DISCARD", "--", "#6B7280", 1.3),
        ("RESUMPTION_NO_PA", "Legacy FIFO", ":", "#374151", 1.5),
        ("STOP_AWARE_RESUME", "IAR (Proposed)", "-", "#111827", 2.0),
        ("UNINTERRUPTED_REPAIR", "Uninterrupted", "-", "#9CA3AF", 1.3),
    ]
    panels = [
        (ax1, "A_core__warehouse-10-20-10-2-1__s15__a100__timer_0.5ms__k8__b1.0__seed101__random__",
         "(a) warehouse-10-20 (Pure Timer 0.5 ms)"),
        (ax2, "A_core__warehouse-20-40-10-2-1__s16__a100__combined_5ms_500__k8__b1.0__seed102__random__",
         "(b) warehouse-20-40 (Combined 5 ms + 500)"),
    ]
    for ax, pref, title in panels:
        for pol, lbl, ls, col, lw in curves:
            fp = raw_a / f"{pref}{pol}.json"
            if fp.is_file():
                d = json.loads(fp.read_text(encoding="utf-8"))
                traj = d.get("anytime_cost_trajectory", [])
                xs = [pt["timestamp_s"] for pt in traj] + [d["time_budget_s"]]
                ys = [pt["cost"] for pt in traj] + [d["cost_at_deadline"]]
                ax.step(xs, ys, where="post", linestyle=ls, color=col, lw=lw, label=f"{lbl} ({d['cost_at_deadline']:,})")
        ax.axvline(1.0, color="black", linestyle=":", lw=0.8)
        ax.set_xlabel("Planning Time (s)")
        ax.set_title(title, fontsize=8.8)
        ax.grid(True, linestyle=":", alpha=0.5)
        ax.legend(loc="lower left", frameon=True, fontsize=7.2)
    ax1.set_ylabel("Incumbent Sum of Arrival Costs")
    plt.tight_layout()
    fig.savefig(fig_dir / "fig6_warehouse_anytime_demo.png", bbox_inches="tight")
    plt.close(fig)


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else (repo_root / "results" / "2026-12-12_678_run_study")
    csv_path = out_dir / "VERIFIED_RESULTS.csv"
    with csv_path.open("r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    # Convert numeric fields
    int_cols = [
        "num_agents", "k", "seed", "scen_idx", "initial_cost", "cost_at_deadline", "final_cost",
        "cost_reduction_at_deadline", "makespan", "peak_checkpoint_memory_bytes", "total_iterations",
        "fresh_actions_count", "resumed_actions_count", "accepted_repairs", "total_interrupted_repairs",
        "stopped_clock_slice", "stopped_expansion_cap", "stopped_both_limits", "stopped_global_deadline",
        "total_expansions", "repeated_expansions", "checkpoints_saved", "checkpoints_deferred",
        "avoided_deterministic_retries", "avoided_timer_stall_retries", "empty_prefix_skips",
        "starvation_retries", "aging_evictions", "deadline_guard_skips", "reason_aware_divergent_decisions",
        "stage1_validations", "stage2_validations", "stage2_compatible_retained", "stage2_retained_resumed",
        "stage2_retained_completed", "stage2_retained_committed", "stage2_retained_cost_saved",
        "stage2_rejected_mutated", "stage2_rejected_vertex", "stage2_rejected_edge_swap",
        "stage2_rejected_stay_at_goal", "stage2_rejected_cost_bound", "discard_on_change_discards",
        "pa_committed", "pa_total_gain", "late_commit_rejections",
        "balance_rw_pulls", "balance_int_pulls", "balance_rnd_pulls", "balance_pos_updates",
    ]
    float_cols = ["total_solve_time_s", "deadline_overshoot_ms", "max_slice_duration_ms", "scheduling_overhead_us", "time_budget_s"]
    for r in rows:
        for c in int_cols:
            r[c] = int(r[c])
        for c in float_cols:
            r[c] = float(r[c])
        r["dual_valid"] = (r["dual_valid"] == "True")
        r["deadline_matches_final_plan"] = (r["deadline_matches_final_plan"] == "True")

    # Helper to index by task_key for a filtered subset
    def by_pol(sub_rows: List[Dict[str, Any]], pol: str) -> Dict[str, Dict[str, Any]]:
        return {r["task_key"]: r for r in sub_rows if r["policy"] == pol}

    rows_a = [r for r in rows if r["cohort"] == "A_core"]
    rows_b1 = [r for r in rows if r["cohort"] == "B1_gated"]
    rows_b2 = [r for r in rows if r["cohort"] == "B2_k4"]
    rows_b3 = [r for r in rows if r["cohort"] == "B3_b2s"]
    rows_b4 = [r for r in rows if r["cohort"] == "B4_adaptive_k"]
    rows_c1 = [r for r in rows if r["cohort"] == "C1_balance_fixedk"]
    rows_c2 = [r for r in rows if r["cohort"] == "C2_balance_bilevel"]

    # Prespecified 7-comparison Holm family on Cohort A (n=48)
    core_pairs_spec = [
        ("IAR_vs_DISCARD", "STOP_AWARE_RESUME", "DISCARD_NO_PA"),
        ("IAR_vs_FIFO", "STOP_AWARE_RESUME", "RESUMPTION_NO_PA"),
        ("IAR_vs_REASON_BLIND", "STOP_AWARE_RESUME", "REASON_BLIND_DEFER"),
        ("IAR_vs_STALL_ONLY", "STOP_AWARE_RESUME", "STALL_ONLY_RESUME"),
        ("IAR_vs_DOC", "STOP_AWARE_RESUME", "STOP_AWARE_DISCARD_ON_CHANGE"),
        ("IAR_vs_NO_COOLDOWN", "STOP_AWARE_RESUME", "STOP_AWARE_NO_COOLDOWN"),
        ("UNINT_vs_IAR", "UNINTERRUPTED_REPAIR", "STOP_AWARE_RESUME"),
    ]
    core_pooled: Dict[str, Any] = {}
    p_list = []
    keys_order = []
    for lbl, pa, pb in core_pairs_spec:
        res = summarize_pair(by_pol(rows_a, pa), by_pol(rows_a, pb), lbl, "Core Pooled (n=48)", pa, pb)
        core_pooled[lbl] = res
        p_list.append(res["wilcoxon_p"])
        keys_order.append(lbl)
    holm_ps = holm_adjust(p_list)
    for k, hp in zip(keys_order, holm_ps):
        core_pooled[k]["holm_p"] = hp
    # Also add FIFO vs DISCARD reference (outside the 7-test IAR Holm family)
    core_pooled["FIFO_vs_DISCARD"] = summarize_pair(
        by_pol(rows_a, "RESUMPTION_NO_PA"), by_pol(rows_a, "DISCARD_NO_PA"),
        "FIFO_vs_DISCARD", "Core Pooled Ref (n=48)", "RESUMPTION_NO_PA", "DISCARD_NO_PA"
    )
    core_pooled["REASON_BLIND_vs_FIFO"] = summarize_pair(
        by_pol(rows_a, "REASON_BLIND_DEFER"), by_pol(rows_a, "RESUMPTION_NO_PA"),
        "REASON_BLIND_vs_FIFO", "Core Pooled Ref (n=48)", "REASON_BLIND_DEFER", "RESUMPTION_NO_PA"
    )

    # Subgroups of Cohort A
    def subgroup_stats(sub: List[Dict[str, Any]], scope_name: str) -> Dict[str, Any]:
        return {
            "IAR_vs_DISCARD": summarize_pair(by_pol(sub, "STOP_AWARE_RESUME"), by_pol(sub, "DISCARD_NO_PA"), "IAR_vs_DISCARD", scope_name, "STOP_AWARE_RESUME", "DISCARD_NO_PA"),
            "IAR_vs_FIFO": summarize_pair(by_pol(sub, "STOP_AWARE_RESUME"), by_pol(sub, "RESUMPTION_NO_PA"), "IAR_vs_FIFO", scope_name, "STOP_AWARE_RESUME", "RESUMPTION_NO_PA"),
            "IAR_vs_REASON_BLIND": summarize_pair(by_pol(sub, "STOP_AWARE_RESUME"), by_pol(sub, "REASON_BLIND_DEFER"), "IAR_vs_REASON_BLIND", scope_name, "STOP_AWARE_RESUME", "REASON_BLIND_DEFER"),
            "IAR_vs_STALL_ONLY": summarize_pair(by_pol(sub, "STOP_AWARE_RESUME"), by_pol(sub, "STALL_ONLY_RESUME"), "IAR_vs_STALL_ONLY", scope_name, "STOP_AWARE_RESUME", "STALL_ONLY_RESUME"),
            "IAR_vs_DOC": summarize_pair(by_pol(sub, "STOP_AWARE_RESUME"), by_pol(sub, "STOP_AWARE_DISCARD_ON_CHANGE"), "IAR_vs_DOC", scope_name, "STOP_AWARE_RESUME", "STOP_AWARE_DISCARD_ON_CHANGE"),
        }

    core_by_regime = {
        reg: subgroup_stats([r for r in rows_a if r["regime"] == reg], f"Regime {reg}")
        for reg in ["timer_0.5ms", "timer_1.0ms", "combined_5ms_500", "expansion_500"]
    }
    core_timer = subgroup_stats([r for r in rows_a if r["slice_mode"] == "timer"], "Pure Timer Pooled (n=24)")
    core_cap_comb = subgroup_stats([r for r in rows_a if r["slice_mode"] in ("combined", "expansion")], "Cap+Combined Pooled (n=24)")
    core_tier_a = subgroup_stats([r for r in rows_a if r["tier"] == "TierA_NeverLNS"], "Tier A Never-LNS (n=16)")
    core_tier_b = subgroup_stats([r for r in rows_a if r["tier"] == "TierB_FreshScen"], "Tier B Fresh Scen (n=32)")

    # Policy totals & overhead denominators in Cohort A
    core_policy_totals: Dict[str, Any] = {}
    for pol in sorted({r["policy"] for r in rows_a}):
        pr = [r for r in rows_a if r["policy"] == pol]
        core_policy_totals[pol] = {
            "n": len(pr),
            "mean_cost_at_deadline": round(float(np.mean([r["cost_at_deadline"] for r in pr])), 2),
            "mean_cost_reduction": round(float(np.mean([r["cost_reduction_at_deadline"] for r in pr])), 2),
            "total_expansions": sum(r["total_expansions"] for r in pr),
            "repeated_expansions": sum(r["repeated_expansions"] for r in pr),
            "accepted_repairs": sum(r["accepted_repairs"] for r in pr),
            "checkpoints_saved": sum(r["checkpoints_saved"] for r in pr),
            "checkpoints_deferred": sum(r["checkpoints_deferred"] for r in pr),
            "avoided_deterministic_retries": sum(r["avoided_deterministic_retries"] for r in pr),
            "reason_aware_divergent_decisions": sum(r["reason_aware_divergent_decisions"] for r in pr),
            "stage1_validations": sum(r["stage1_validations"] for r in pr),
            "stage2_validations": sum(r["stage2_validations"] for r in pr),
            "stage2_compatible_retained": sum(r["stage2_compatible_retained"] for r in pr),
            "stage2_retained_resumed": sum(r["stage2_retained_resumed"] for r in pr),
            "stage2_retained_completed": sum(r["stage2_retained_completed"] for r in pr),
            "stage2_retained_committed": sum(r["stage2_retained_committed"] for r in pr),
            "stage2_retained_cost_saved": sum(r["stage2_retained_cost_saved"] for r in pr),
            "stage2_rejected_mutated": sum(r["stage2_rejected_mutated"] for r in pr),
            "stage2_rejected_vertex": sum(r["stage2_rejected_vertex"] for r in pr),
            "stage2_rejected_edge_swap": sum(r["stage2_rejected_edge_swap"] for r in pr),
            "stage2_rejected_stay_at_goal": sum(r["stage2_rejected_stay_at_goal"] for r in pr),
            "stage2_rejected_cost_bound": sum(r["stage2_rejected_cost_bound"] for r in pr),
            "discard_on_change_discards": sum(r["discard_on_change_discards"] for r in pr),
            "mean_sched_overhead_us": round(float(np.mean([r["scheduling_overhead_us"] for r in pr])), 2),
            "mean_sched_overhead_pct_budget": round(100.0 * float(np.mean([r["scheduling_overhead_us"] / (r["time_budget_s"] * 1e6) for r in pr])), 4),
            "max_peak_memory_bytes": max(r["peak_checkpoint_memory_bytes"] for r in pr),
            "max_peak_memory_kb": round(max(r["peak_checkpoint_memory_bytes"] for r in pr) / 1024.0, 2),
            "max_deadline_overshoot_ms": round(max(r["deadline_overshoot_ms"] for r in pr), 4),
            "late_commit_rejections": sum(r["late_commit_rejections"] for r in pr),
        }

    # Per-regime timing & stop-reason attribution for IAR in Cohort A
    iar_regime_timing = {}
    for reg in ["timer_0.5ms", "timer_1.0ms", "combined_5ms_500", "expansion_500"]:
        rr = [r for r in rows_a if r["policy"] == "STOP_AWARE_RESUME" and r["regime"] == reg]
        tot_clk = sum(r["stopped_clock_slice"] for r in rr)
        tot_exp = sum(r["stopped_expansion_cap"] for r in rr)
        tot_both = sum(r["stopped_both_limits"] for r in rr)
        tot_dl = sum(r["stopped_global_deadline"] for r in rr)
        tot_all = tot_clk + tot_exp + tot_both + tot_dl
        iar_regime_timing[reg] = {
            "n": len(rr),
            "stopped_clock_slice": tot_clk,
            "stopped_expansion_cap": tot_exp,
            "stopped_both_limits": tot_both,
            "stopped_global_deadline": tot_dl,
            "clock_share_pct": round(100.0 * tot_clk / tot_all, 2) if tot_all else 0.0,
            "exp_share_pct": round(100.0 * tot_exp / tot_all, 2) if tot_all else 0.0,
            "median_max_slice_ms": round(float(np.median([r["max_slice_duration_ms"] for r in rr])), 3),
            "max_slice_ms": round(max(r["max_slice_duration_ms"] for r in rr), 3),
            "max_overshoot_ms": round(max(r["deadline_overshoot_ms"] for r in rr), 4),
            "reason_aware_divergences": sum(r["reason_aware_divergent_decisions"] for r in rr),
        }

    # Cohort B secondary
    b1_stats = {
        "GATED_vs_FIFO": summarize_pair(by_pol(rows_b1, "GATED_BLOCKER_CLOSURE"), by_pol(rows_b1, "RESUMPTION_NO_PA"), "GATED_vs_FIFO", "B1 Gated vs FIFO (n=6)", "GATED_BLOCKER_CLOSURE", "RESUMPTION_NO_PA"),
        "GATED_vs_RESERVE_CTRL": summarize_pair(by_pol(rows_b1, "GATED_BLOCKER_CLOSURE"), by_pol(rows_b1, "RESUMPTION_RESERVE_CONTROL"), "GATED_vs_RESERVE_CTRL", "B1 Gated vs Reserve Ctrl (n=6)", "GATED_BLOCKER_CLOSURE", "RESUMPTION_RESERVE_CONTROL"),
        "IAR_vs_GATED": summarize_pair(by_pol(rows_b1, "STOP_AWARE_RESUME"), by_pol(rows_b1, "GATED_BLOCKER_CLOSURE"), "IAR_vs_GATED", "B1 IAR vs Gated (n=6)", "STOP_AWARE_RESUME", "GATED_BLOCKER_CLOSURE"),
    }
    b2_k4 = {
        "IAR_vs_DISCARD": summarize_pair(by_pol(rows_b2, "STOP_AWARE_RESUME"), by_pol(rows_b2, "DISCARD_NO_PA"), "k4_IAR_vs_DISCARD", "B2 k=4 (n=12)", "STOP_AWARE_RESUME", "DISCARD_NO_PA"),
        "IAR_vs_FIFO": summarize_pair(by_pol(rows_b2, "STOP_AWARE_RESUME"), by_pol(rows_b2, "RESUMPTION_NO_PA"), "k4_IAR_vs_FIFO", "B2 k=4 (n=12)", "STOP_AWARE_RESUME", "RESUMPTION_NO_PA"),
    }
    b3_b2s = {
        "IAR_vs_DISCARD": summarize_pair(by_pol(rows_b3, "STOP_AWARE_RESUME"), by_pol(rows_b3, "DISCARD_NO_PA"), "b2s_IAR_vs_DISCARD", "B3 B=2s (n=6)", "STOP_AWARE_RESUME", "DISCARD_NO_PA"),
        "IAR_vs_FIFO": summarize_pair(by_pol(rows_b3, "STOP_AWARE_RESUME"), by_pol(rows_b3, "RESUMPTION_NO_PA"), "b2s_IAR_vs_FIFO", "B3 B=2s (n=6)", "STOP_AWARE_RESUME", "RESUMPTION_NO_PA"),
    }
    # Match B4 adaptive-k against Cohort A IAR on same (map, s15, regime)
    a_s15_iar = {f"{r['map']}__{r['regime']}": r for r in rows_a if r["scen_idx"] == 15 and r["policy"] == "STOP_AWARE_RESUME" and r["regime"] in ("timer_1.0ms", "combined_5ms_500")}
    b4_adk_idx = {f"{r['map']}__{r['regime']}": r for r in rows_b4 if r["policy"] == "STOP_AWARE_ADAPTIVE_K"}
    b4_adk_vs_iar = summarize_pair(b4_adk_idx, a_s15_iar, "ADAPTIVE_K_vs_IAR", "B4 Adaptive-k vs IAR (n=12)", "STOP_AWARE_ADAPTIVE_K", "STOP_AWARE_RESUME")

    # Cohort C: Genuine External BALANCE Selector
    def bal_sub(sub: List[Dict[str, Any]], scope: str, include_rb: bool = True, include_unint: bool = True) -> Dict[str, Any]:
        d = {
            "IAR_vs_DISCARD": summarize_pair(by_pol(sub, "STOP_AWARE_RESUME"), by_pol(sub, "DISCARD_NO_PA"), "BAL_IAR_vs_DISCARD", scope, "STOP_AWARE_RESUME", "DISCARD_NO_PA"),
            "IAR_vs_FIFO": summarize_pair(by_pol(sub, "STOP_AWARE_RESUME"), by_pol(sub, "RESUMPTION_NO_PA"), "BAL_IAR_vs_FIFO", scope, "STOP_AWARE_RESUME", "RESUMPTION_NO_PA"),
        }
        if include_rb:
            d["IAR_vs_REASON_BLIND"] = summarize_pair(by_pol(sub, "STOP_AWARE_RESUME"), by_pol(sub, "REASON_BLIND_DEFER"), "BAL_IAR_vs_RB", scope, "STOP_AWARE_RESUME", "REASON_BLIND_DEFER")
        if include_unint:
            d["UNINT_vs_IAR"] = summarize_pair(by_pol(sub, "UNINTERRUPTED_REPAIR"), by_pol(sub, "STOP_AWARE_RESUME"), "BAL_UNINT_vs_IAR", scope, "UNINTERRUPTED_REPAIR", "STOP_AWARE_RESUME")
        return d

    bal_fixedk_pooled = bal_sub(rows_c1, "BALANCE Fixed-k Pooled (n=36)")
    bal_fixedk_timer = bal_sub([r for r in rows_c1 if r["regime"] == "timer_1.0ms"], "BALANCE Fixed-k Pure Timer 1.0ms (n=24)")
    bal_fixedk_combined = bal_sub([r for r in rows_c1 if r["regime"] == "combined_5ms_500"], "BALANCE Fixed-k Combined 5ms+500 (n=12)")
    bal_bilevel_pooled = bal_sub(rows_c2, "BALANCE Bi-Level Pooled (n=8)", include_rb=False, include_unint=False)

    # Also compute BALANCE arm pulls & IAR telemetry in Cohort C1
    c1_iar = [r for r in rows_c1 if r["policy"] == "STOP_AWARE_RESUME"]
    c1_bal_telemetry = {
        "n_iar": len(c1_iar),
        "total_rw_pulls": sum(r["balance_rw_pulls"] for r in c1_iar),
        "total_int_pulls": sum(r["balance_int_pulls"] for r in c1_iar),
        "total_rnd_pulls": sum(r["balance_rnd_pulls"] for r in c1_iar),
        "total_pos_updates": sum(r["balance_pos_updates"] for r in c1_iar),
        "stage2_validations": sum(r["stage2_validations"] for r in c1_iar),
        "stage2_compatible_retained": sum(r["stage2_compatible_retained"] for r in c1_iar),
        "stage2_retained_committed": sum(r["stage2_retained_committed"] for r in c1_iar),
        "stage2_retained_cost_saved": sum(r["stage2_retained_cost_saved"] for r in c1_iar),
        "reason_aware_divergent_decisions": sum(r["reason_aware_divergent_decisions"] for r in c1_iar),
    }

    summary = {
        "total_runs": len(rows),
        "dual_valid_runs": sum(1 for r in rows if r["dual_valid"]),
        "deadline_matches_final_runs": sum(1 for r in rows if r["deadline_matches_final_plan"]),
        "cohort_counts": {c: sum(1 for r in rows if r["cohort"] == c) for c in sorted({r["cohort"] for r in rows})},
        "core_pooled": core_pooled,
        "core_timer": core_timer,
        "core_cap_comb": core_cap_comb,
        "core_tier_a": core_tier_a,
        "core_tier_b": core_tier_b,
        "core_by_regime": core_by_regime,
        "core_policy_totals": core_policy_totals,
        "iar_regime_timing": iar_regime_timing,
        "b1_gated": b1_stats,
        "b2_k4": b2_k4,
        "b3_b2s": b3_b2s,
        "b4_adaptive_k_vs_iar": b4_adk_vs_iar,
        "balance_fixedk_pooled": bal_fixedk_pooled,
        "balance_fixedk_timer": bal_fixedk_timer,
        "balance_fixedk_combined": bal_fixedk_combined,
        "balance_bilevel_pooled": bal_bilevel_pooled,
        "balance_c1_telemetry": c1_bal_telemetry,
    }

    exp_dir = out_dir / "experiments"
    (exp_dir / "SUMMARY_STATS.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    # Export clean flat pairwise CSV
    flat_pairs = []
    for dct in [core_pooled, core_timer, core_cap_comb, core_tier_a, core_tier_b, b1_stats, b2_k4, b3_b2s, bal_fixedk_pooled, bal_fixedk_timer, bal_fixedk_combined, bal_bilevel_pooled]:
        for v in dct.values():
            flat_pairs.append({k: v[k] for k in ["scope", "label", "policy_a", "policy_b", "n", "wtl", "mean_diff", "median_diff", "mean_pct_imp", "ci_lo", "ci_hi", "sign_p", "wilcoxon_p", "holm_p", "map_cluster_wtl", "map_cluster_wilcoxon_p", "instance_cluster_wtl", "instance_cluster_wilcoxon_p", "lomo_min_mean", "lomo_max_mean"]})
    flat_pairs.append({k: b4_adk_vs_iar[k] for k in ["scope", "label", "policy_a", "policy_b", "n", "wtl", "mean_diff", "median_diff", "mean_pct_imp", "ci_lo", "ci_hi", "sign_p", "wilcoxon_p", "holm_p", "map_cluster_wtl", "map_cluster_wilcoxon_p", "instance_cluster_wtl", "instance_cluster_wilcoxon_p", "lomo_min_mean", "lomo_max_mean"]})
    with (exp_dir / "PAIRWISE_COMPARISONS.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(flat_pairs[0].keys()))
        w.writeheader()
        w.writerows(flat_pairs)

    make_figures(out_dir, rows, summary)
    print(f"[ANALYZE COMPLETE] {len(rows)} rows, {summary['dual_valid_runs']}/{len(rows)} dual valid. Figures & stats saved to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
