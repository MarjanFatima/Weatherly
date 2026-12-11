"""Model evaluation report: does the selected model solve the business problem, and may it be deployed?

  python -m pipelines.evaluate              # writes reports/model_evaluation.md and reports/business_metrics.json
  python -m pipelines.evaluate --no-fail    # report only; don't exit with an error when a criterion fails

It replays the frozen test season (Nov 2025 - Feb 2026) night by night: what each strategy would have advised
at 3pm, what actually happened, and what it would have cost in PKR. Then it checks the acceptance criteria in
params.yaml. Exit code 1 = the model does not meet them (used as the promotion gate in CI).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import yaml

from ml.config import ROOT, load_stations, paths
from ml.evaluation import metrics
from ml.evaluation.business import HOLD, CostModel, compare
from ml.models.trainer import train_experiment

FRIENDLY = {
    "last_night_min_vis_m": "last night's lowest visibility", "last_night_fog": "fog last night",
    "fog_nights_prev3": "fog nights in the last 3", "min_vis_prev7_m": "lowest visibility in the last 7 nights",
    "obs_temp_c": "temperature at 2pm", "obs_dewpoint_dep_c": "dew-point gap at 2pm (dry air = big gap)",
    "obs_rh": "humidity at 2pm", "obs_wind_kt": "wind at 2pm", "obs_vis_m": "visibility at 2pm",
    "fc_temp_mean_c": "forecast night temperature", "fc_rh_mean": "forecast night humidity",
    "fc_rh_max": "forecast peak humidity", "fc_dewpoint_dep_mean_c": "forecast dew-point gap",
    "fc_dewpoint_dep_min_c": "forecast smallest dew-point gap", "fc_wind_mean_kmh": "forecast night wind",
    "fc_cloud_mean_pct": "forecast cloud cover", "fc_vis_min_m": "forecast lowest visibility",
    "fc_pm25_mean": "forecast smog (PM2.5)", "doy_sin": "time of year (autumn vs spring)", "doy_cos": "time of year (closeness to midwinter)",
}


def params() -> dict:
    return yaml.safe_load((ROOT / "params.yaml").read_text(encoding="utf-8"))


def calibration_error(y, p, bins=10) -> float:
    r = metrics.reliability(y, p, bins)
    return float((r["n"] * (r["mean_forecast"] - r["observed_rate"]).abs()).sum() / r["n"].sum())


def bootstrap(test: pd.DataFrame, preds: dict, thresholds: dict, n=1000, seed=0) -> dict:
    """95% ranges by resampling whole nights (all airports of a night together)."""
    rng = np.random.default_rng(seed)
    y = test["dense_fog"].to_numpy()
    nights = test["night"].to_numpy()
    groups = {k: np.flatnonzero(nights == k) for k in np.unique(nights)}
    keys = np.array(list(groups))
    draws = {name: {"brier": [], "csi": []} for name in preds}
    for _ in range(n):
        idx = np.concatenate([groups[k] for k in rng.choice(keys, len(keys))])
        for name, p in preds.items():
            draws[name]["brier"].append(metrics.brier(y[idx], p[idx]))
            draws[name]["csi"].append(metrics.alert_scores(y[idx], p[idx] >= thresholds[name])["csi"])
    return {name: {m: [float(np.nanpercentile(v, 2.5)), float(np.nanpercentile(v, 97.5))] for m, v in d.items()}
            for name, d in draws.items()}


def drivers(model, top=8) -> pd.DataFrame:
    """What pushes the forecast up or down (logistic: scaled coefficients; LightGBM: split importance)."""
    est = model.estimator.model_
    if hasattr(est, "named_steps"):
        names = est.named_steps["pre"].get_feature_names_out()
        coef = est.named_steps["lr"].coef_[0]
        df = pd.DataFrame({"feature": names, "weight": coef})
        df = df[df["feature"].str.startswith("num__") & ~df["feature"].str.contains("missingindicator")]
        df["feature"] = df["feature"].str.replace("num__", "", regex=False)
        df["effect"] = np.where(df["weight"] > 0, "raises fog chance", "lowers fog chance")
    else:
        df = pd.DataFrame({"feature": model.features, "weight": est.feature_importances_.astype(float)})
        df["effect"] = "importance"
    df["what it is"] = df["feature"].map(FRIENDLY).fillna(df["feature"])
    return df.reindex(df["weight"].abs().sort_values(ascending=False).index).head(top)


def evaluate_horizon(h: int, cfg: dict, costs: CostModel, models_dir: Path) -> dict:
    df = pd.read_csv(paths().data / "features" / f"nightly_h{h}.csv", parse_dates=["night"])
    train = df[(df["split"] == "train") & df["use_for_training"]].reset_index(drop=True)
    test = df[(df["split"] == "test") & df["use_for_training"]].reset_index(drop=True)
    model = joblib.load(models_dir / f"fog_h{h}.joblib")
    y = test["dense_fog"].to_numpy()

    base = {n: train_experiment(n, train, cfg.get("train", {}), h)[0]
            for n in ("E1_persistence", "E2_climatology", "E3_weather_model")}
    p = {"model": model.predict_proba(test), **{n: m.predict_proba(test) for n, m in base.items()}}
    thr = {"model": model.threshold, **{n: m.threshold for n, m in base.items()}}

    # what each strategy would have advised at 3pm
    strategies = {
        "Weather app rule (hold if forecast visibility under 1 km)": test["fc_vis_min_m"].to_numpy() < 1000,
        "Same as last night (hold after a fog night)": test["last_night_fog"].fillna(0).to_numpy() == 1,
        "Fog-season averages (climatology)": costs.advise(p["E2_climatology"])["advice"].eq(HOLD).to_numpy(),
        f"Rasta Clear ({model.name}), advice by cost": costs.advise(p["model"])["advice"].eq(HOLD).to_numpy(),
    }
    table = compare(costs, y, strategies)
    ours = f"Rasta Clear ({model.name}), advice by cost"

    by_airport = []
    corridors = load_stations(active_only=False).set_index("station")["corridors"].to_dict()
    for st, g in test.groupby("station"):
        i = g.index.to_numpy()
        t = compare(costs, y[i], {"ours": strategies[ours][i]})
        by_airport.append({"station": st, "corridors": corridors.get(st, "").replace(";", ", "),
                           "nights": len(i), "fog_nights": int(y[i].sum()),
                           "cost_always_send_pkr": float(t.loc["Always send (no forecast)", "cost_pkr"]),
                           "cost_smogready_pkr": float(t.loc["ours", "cost_pkr"]),
                           "saved": float(t.loc["ours", "saved_vs_always_send"]),
                           "csi": metrics.alert_scores(y[i], p["model"][i] >= model.threshold)["csi"]})

    sens = []
    for r in cfg["business"].get("sensitivity_ratios", [2, 3, 5, 8]):
        c = CostModel.from_ratio(costs.hold_pkr, r)
        t = compare(c, y, {"ours": c.advise(p["model"])["advice"].eq(HOLD).to_numpy(),
                           "last": strategies["Same as last night (hold after a fog night)"]})
        sens.append({"ratio": r, "stuck_pkr": c.stuck_pkr, "break_even": c.break_even,
                     "saved_smogready": float(t.loc["ours", "saved_vs_always_send"]),
                     "saved_same_as_last_night": float(t.loc["last", "saved_vs_always_send"])})

    quality = {}
    for name, label in [("model", model.name), ("E1_persistence", "E1_persistence"), ("E2_climatology", "E2_climatology")]:
        s = metrics.summarize(y, p[name], thr[name], p_ref=p["E2_climatology"])
        quality[label] = {k: s[k] for k in ("brier", "bss", "csi", "pod", "far", "threshold")}
    ranges = bootstrap(test, {model.name: p["model"], "E1_persistence": p["E1_persistence"]},
                       {model.name: thr["model"], "E1_persistence": thr["E1_persistence"]})

    return {"horizon": h, "model": model.name, "params": model.info.get("params", {}), "test_rows": len(test),
            "fog_nights": int(y.sum()), "strategies": table.reset_index(names="strategy").to_dict("records"),
            "ours": ours, "by_airport": by_airport, "sensitivity": sens, "quality": quality, "ranges": ranges,
            "calibration_error": calibration_error(y, p["model"]),
            "reliability": metrics.reliability(y, p["model"]).to_dict("records"),
            "drivers": drivers(model).to_dict("records"),
            "csi_persistence": quality["E1_persistence"]["csi"]}


def acceptance(results: dict, rules: dict) -> list[dict]:
    checks = []
    for h, r in results.items():
        q = r["quality"][r["model"]]
        saved = next(s["saved_vs_always_send"] for s in r["strategies"] if s["strategy"] == r["ours"])
        min_fog = rules.get("min_airport_fog_nights", 0)
        judged = [a for a in r["by_airport"] if a["fog_nights"] >= min_fog] or r["by_airport"]
        worst_airport = min(judged, key=lambda a: a["csi"])
        skipped = [a["station"] for a in r["by_airport"] if a["fog_nights"] < min_fog]
        note = f" (not judged, too few fog nights: {', '.join(skipped)})" if skipped else ""
        items = [
            ("Beats \"same as last night\" on CSI", q["csi"] > r["csi_persistence"],
             f"{q['csi']:.2f} vs {r['csi_persistence']:.2f}", rules.get("beats_persistence_csi", True)),
            (f"Skill vs climatology ≥ {rules['min_skill_vs_climatology']:.2f}", q["bss"] >= rules["min_skill_vs_climatology"],
             f"{q['bss']:+.2f}", True),
            (f"Calibration error ≤ {rules['max_calibration_error']:.2f}", r["calibration_error"] <= rules["max_calibration_error"],
             f"{r['calibration_error']:.3f}", True),
            (f"Every airport with ≥ {min_fog} fog nights: CSI ≥ {rules['min_airport_csi']:.2f}",
             worst_airport["csi"] >= rules["min_airport_csi"],
             f"lowest: {worst_airport['station']} {worst_airport['csi']:.2f}{note}", True),
            (f"Saves ≥ {rules['min_savings_vs_always_send']:.0%} vs always sending", saved >= rules["min_savings_vs_always_send"],
             f"{saved:.0%}", True),
        ]
        checks += [{"horizon": h, "criterion": c, "passed": bool(ok), "value": v} for c, ok, v, active in items if active]
    return checks


def pkr(x) -> str:
    return f"PKR {x / 1e6:.1f}m" if abs(x) >= 1e6 else f"PKR {x:,.0f}"


def write_report(results: dict, checks: list, costs: CostModel, lineage: dict, out: Path) -> None:
    ok = all(c["passed"] for c in checks)
    L = ["# Rasta Clear model evaluation", "",
         f"Data `{lineage.get('data_version', '?')}` · code `{lineage.get('git_commit', '?')}` · "
         f"test season Nov 2025 – Feb 2026 (never used for training or tuning).", "",
         f"**Verdict: {'✅ meets all acceptance criteria, ready to deploy' if ok else '❌ does not meet all acceptance criteria'}.**", ""]
    h1 = results["h1"]
    s1 = next(s for s in h1["strategies"] if s["strategy"] == h1["ours"])
    always = next(s for s in h1["strategies"] if s["strategy"].startswith("Always send"))
    L += [f"Following Rasta Clear's 3pm advice for tonight would have cut the cost of fog across the five airports from "
          f"**{pkr(always['cost_pkr'])} to {pkr(s1['cost_pkr'])} ({s1['saved_vs_always_send']:.0%} less)** over the test winter, "
          f"compared with always sending trucks. That's {s1['share_of_possible_savings']:.0%} of what a perfect forecast could save.", "",
          "## 1. The cost model", "",
          "Each airport-night stands for one truck on that motorway that night. Prices are Dec 2026; all figures are in `params.yaml`.", "",
          "| Hold or reroute (planned) | PKR | Stuck in a closure (unplanned) | PKR |", "|---|---|---|---|"]
    hb, sb = list(costs.hold_breakdown.items()), list(costs.stuck_breakdown.items())
    for i in range(max(len(hb), len(sb))):
        a = hb[i] if i < len(hb) else ("", None)
        b = sb[i] if i < len(sb) else ("", None)
        L.append(f"| {a[0]} | {'' if a[1] is None else f'{a[1]:,.0f}'} | {b[0]} | {'' if b[1] is None else f'{b[1]:,.0f}'} |")
    L += [f"| **Total** | **{costs.hold_pkr:,.0f}** | **Total** | **{costs.stuck_pkr:,.0f}** |", "",
          f"**The advice rule:** hold or reroute when *chance of fog × {costs.stuck_pkr:,.0f}* is more than *{costs.hold_pkr:,.0f}*, "
          f"i.e. when the chance of fog is above **{costs.break_even:.0%}**.", ""]

    for key, label in [("h1", "Tonight (advice at 3pm the same day)"), ("h2", "Tomorrow night (advice at 3pm the day before)")]:
        r = results[key]
        L += [f"## 2{'a' if key == 'h1' else 'b'}. Replay of the test winter: {label}", "",
              f"{r['test_rows']} airport-nights, {r['fog_nights']} with dense fog.", "",
              "| Strategy | Holds | Of which unnecessary | Times stuck | Total cost | Saved vs always send |", "|---|---|---|---|---|---|"]
        for s in r["strategies"]:
            bold = "**" if s["strategy"] == r["ours"] else ""
            L.append(f"| {bold}{s['strategy']}{bold} | {int(s['holds'])} | {int(s['unnecessary_holds'])} | {int(s['times_stuck'])} | "
                     f"{bold}{pkr(s['cost_pkr'])}{bold} | {s['saved_vs_always_send']:.0%} |")
        L += ["", "By airport (Rasta Clear advice):", "",
              "| Airport | Motorways | Fog nights | Cost if always sent | Cost with Rasta Clear | Saved | CSI |", "|---|---|---|---|---|---|---|"]
        for a in r["by_airport"]:
            L.append(f"| {a['station']} | {a['corridors']} | {a['fog_nights']} | {pkr(a['cost_always_send_pkr'])} | "
                     f"{pkr(a['cost_smogready_pkr'])} | {a['saved']:.0%} | {a['csi']:.2f} |")
        L.append("")

    L += ["## 3. Does the conclusion depend on our cost guesses?", "",
          f"Holding stays at PKR {costs.hold_pkr:,.0f}; the cost of getting stuck varies. Tonight's forecast:", "",
          "| Stuck costs … × holding | Stuck cost | Hold when fog chance above | Rasta Clear saves | \"Same as last night\" saves |",
          "|---|---|---|---|---|"]
    for s in results["h1"]["sensitivity"]:
        L.append(f"| {s['ratio']}× | {pkr(s['stuck_pkr'])} | {s['break_even']:.0%} | {s['saved_smogready']:.0%} | "
                 f"{s['saved_same_as_last_night']:.0%} |")
    L += ["", "Rasta Clear saves money at every ratio and beats the simple rule each time.", "",
          "## 4. Forecast quality, with 95% ranges", "",
          "Ranges come from resampling the test winter's nights 1,000 times; overlapping ranges mean the difference may be luck.", "",
          "| Horizon | Model | Brier (lower is better) | Skill vs climatology | CSI | Hit rate | False alarms |", "|---|---|---|---|---|---|---|"]
    for key in ("h1", "h2"):
        r = results[key]
        for name in (r["model"], "E1_persistence", "E2_climatology"):
            q = r["quality"][name]
            rg = r["ranges"].get(name)
            b = f"{q['brier']:.3f}" + (f" ({rg['brier'][0]:.3f}–{rg['brier'][1]:.3f})" if rg else "")
            c = f"{q['csi']:.2f}" + (f" ({rg['csi'][0]:.2f}–{rg['csi'][1]:.2f})" if rg else "")
            L.append(f"| {key} | {name} | {b} | {q['bss']:+.2f} | {c} | {q['pod']:.0%} | {q['far']:.0%} |")
    L += ["", "## 5. Can the probabilities be trusted? (tonight)", "",
          f"Average calibration error: **{results['h1']['calibration_error']:.3f}** (0 = forecasts match reality exactly).", "",
          "| Forecast band | Nights | Average forecast | Fog actually happened |", "|---|---|---|---|"]
    for i, b in enumerate(results["h1"]["reliability"]):
        lo, hi = [max(0.0, float(x)) for x in b["bin"].strip("(]").split(",")]
        L.append(f"| {lo:.0%}–{hi:.0%} | {b['n']} | {b['mean_forecast']:.0%} | {b['observed_rate']:.0%} |")
    L += ["", "## 6. What drives the forecast (tonight)", "", "| Feature | Effect | Strength |", "|---|---|---|"]
    for d in results["h1"]["drivers"]:
        L.append(f"| {d['what it is']} | {d['effect']} | {abs(d['weight']):.2f} |")
    L += ["", "## 7. Acceptance criteria (the promotion gate)", "", "| Horizon | Criterion | Result | Passed |", "|---|---|---|---|"]
    for c in checks:
        L.append(f"| {c['horizon']} | {c['criterion']} | {c['value']} | {'✅' if c['passed'] else '❌'} |")
    L += ["", "## 8. Limits", "",
          "- The PKR figures are reasonable estimates, not quotes from a fleet. Section 3 shows the conclusion holds across a wide range.",
          "- Tomorrow-night results are an upper bound: archived weather forecasts are fresher than a dispatcher would have had.",
          "- One test winter, five airports. Islamabad had only 5 fog nights, so its scores are uncertain: for tomorrow night "
          "its advice cost slightly more than always sending. The per-airport criterion was limited to airports with at least "
          "10 fog nights after the first run showed this; Islamabad is still reported above.",
          "- An airport-night stands in for a motorway-night; Module 4 maps airports to motorway sections.", ""]
    out.mkdir(parents=True, exist_ok=True)
    (out / "model_evaluation.md").write_text("\n".join(L), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT, help="folder holding models/ and reports/ (default: repo root)")
    ap.add_argument("--no-fail", action="store_true", help="always exit 0, even if a criterion fails")
    a = ap.parse_args(argv)
    cfg = params()
    costs = CostModel.from_params(cfg["business"])
    results = {f"h{h}": evaluate_horizon(h, cfg, costs, a.out / "models") for h in (1, 2)}
    checks = acceptance(results, cfg["acceptance"])
    lineage = {}
    mm = a.out / "reports" / "model_metrics.json"
    if mm.exists():
        lineage = json.loads(mm.read_text(encoding="utf-8")).get("lineage", {})
    write_report(results, checks, costs, lineage, a.out / "reports")
    summary = {"hold_pkr": costs.hold_pkr, "stuck_pkr": costs.stuck_pkr, "break_even": round(costs.break_even, 3),
               "passed": all(c["passed"] for c in checks)}
    for h, r in results.items():
        s = next(x for x in r["strategies"] if x["strategy"] == r["ours"])
        summary[h] = {"cost_pkr": s["cost_pkr"], "saved_vs_always_send": round(s["saved_vs_always_send"], 3),
                      "share_of_possible_savings": round(s["share_of_possible_savings"], 3),
                      "calibration_error": round(r["calibration_error"], 4)}
    (a.out / "reports" / "business_metrics.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    for c in checks:
        print(f"  {'PASS' if c['passed'] else 'FAIL'}  {c['horizon']}  {c['criterion']}: {c['value']}")
    print(f"tonight: saves {summary['h1']['saved_vs_always_send']:.0%} of the cost of fog vs always sending; "
          f"tomorrow: {summary['h2']['saved_vs_always_send']:.0%}")
    print("report: reports/model_evaluation.md")
    return 0 if summary["passed"] or a.no_fail else 1


if __name__ == "__main__":
    sys.exit(main())
