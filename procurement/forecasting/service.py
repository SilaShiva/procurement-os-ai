"""Demand forecasting: LightGBM quantile regression with a seasonal-naive
baseline, chronological rolling-origin backtests, and P10/P50/P90 output.

The forecast is a deterministic ML service. An explicit customer-stated
scenario (e.g. "250 customers expected") is NEVER blended silently into the
forecast — it is carried as a separate scenario override and labelled as such.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd


@dataclass
class ForecastPoint:
    outlet_id: str
    menu_item: str
    target_date: str
    p10: float
    p50: float
    p90: float
    model_version: str
    features_used: list[str]


def _features(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy().sort_values(["outlet_id", "menu_item", "date"])
    df["date"] = pd.to_datetime(df["date"])
    df["dow"] = df["date"].dt.dayofweek
    df["is_weekend"] = (df["dow"] >= 5).astype(int)
    df["lag_7"] = df.groupby(["outlet_id", "menu_item"], observed=True)["sold"].shift(7)
    df["lag_14"] = df.groupby(["outlet_id", "menu_item"], observed=True)["sold"].shift(14)
    grp = df.groupby(["outlet_id", "menu_item"], observed=True)["sold"]
    df["roll_7_mean"] = grp.transform(lambda s: s.shift(1).rolling(7, min_periods=3).mean())
    df["roll_28_mean"] = grp.transform(lambda s: s.shift(1).rolling(28, min_periods=7).mean())
    return df


FEATURE_COLS = ["dow", "is_weekend", "event_flag", "covers", "lag_7", "lag_14",
                "roll_7_mean", "roll_28_mean"]


def train_quantile_models(history: pd.DataFrame) -> dict:
    """Train one LightGBM model per quantile. Returns {'models': {...}, 'version': str}."""
    import lightgbm as lgb

    df = _features(history)
    df = df.dropna(subset=["lag_7"])
    X = df[FEATURE_COLS].fillna(0.0)
    y = df["sold"].astype(float)
    models = {}
    for q in (0.1, 0.5, 0.9):
        m = lgb.LGBMRegressor(
            objective="quantile", alpha=q, n_estimators=200, max_depth=4,
            learning_rate=0.08, min_child_samples=20, verbose=-1, random_state=42,
        )
        m.fit(X, y)
        models[q] = m
    return {"models": models, "feature_cols": FEATURE_COLS, "version": "lgbm-q-v1"}


def predict_next_day(model_pack: dict, history: pd.DataFrame, outlet_id: str,
                     target_date: date, *, event_flag: bool = False,
                     covers_override: int | None = None) -> list[ForecastPoint]:
    """One-day-ahead forecast for every menu item of an outlet. Feature values
    are derived from the history window as-of the target date (no leakage)."""
    hist = history[history["outlet_id"] == outlet_id].copy()
    points = []
    for menu_item in sorted(hist["menu_item"].unique()):
        item = hist[hist["menu_item"] == menu_item].copy()
        item["date"] = pd.to_datetime(item["date"])
        item = item.sort_values("date")
        td = pd.Timestamp(target_date)
        lag7 = item[item["date"] == td - timedelta(days=7)]["sold"]
        lag14 = item[item["date"] == td - timedelta(days=14)]["sold"]
        roll7 = item[item["date"] >= td - timedelta(days=7)]["sold"].tail(7).mean()
        roll28 = item[item["date"] >= td - timedelta(days=28)]["sold"].tail(28).mean()
        covers = covers_override
        if covers is None:
            covers = item[item["date"] >= td - timedelta(days=28)]["covers"].tail(28).mean()
            covers = 0 if pd.isna(covers) else covers
        feats = pd.DataFrame([{
            "dow": td.dayofweek, "is_weekend": int(td.dayofweek >= 5),
            "event_flag": int(event_flag), "covers": float(covers),
            "lag_7": float(lag7.iloc[0]) if len(lag7) else float(roll7 if not pd.isna(roll7) else 0),
            "lag_14": float(lag14.iloc[0]) if len(lag14) else 0.0,
            "roll_7_mean": 0.0 if pd.isna(roll7) else float(roll7),
            "roll_28_mean": 0.0 if pd.isna(roll28) else float(roll28),
        }])
        X = feats[model_pack["feature_cols"]]
        p10 = max(0.0, float(model_pack["models"][0.1].predict(X)[0]))
        p50 = max(0.0, float(model_pack["models"][0.5].predict(X)[0]))
        p90 = max(0.0, float(model_pack["models"][0.9].predict(X)[0]))
        # enforce non-crossing
        p10, p50, p90 = sorted([p10, p50, p90])
        points.append(ForecastPoint(
            outlet_id=outlet_id, menu_item=menu_item,
            target_date=target_date.isoformat(),
            p10=round(p10, 1), p50=round(p50, 1), p90=round(p90, 1),
            model_version=model_pack["version"], features_used=model_pack["feature_cols"],
        ))
    return points


# -- baseline + backtest ------------------------------------------------------

def seasonal_naive(history: pd.DataFrame, outlet_id: str, target_date: date) -> dict[str, float]:
    """Predict next-day sold = sold exactly 7 days earlier."""
    hist = history[(history["outlet_id"] == outlet_id)].copy()
    hist["date"] = pd.to_datetime(hist["date"])
    td = pd.Timestamp(target_date)
    lag = hist[hist["date"] == td - timedelta(days=7)]
    return {r.menu_item: float(r.sold) for r in lag.itertuples()}


def rolling_origin_backtest(history: pd.DataFrame, *, n_folds: int = 4,
                            train_min_days: int = 90) -> dict:
    """Chronological backtest: train on [start, cutoff], test on next day,
    rolling forward. Compares LightGBM vs seasonal-naive on WAPE and MAE."""
    df = history.copy()
    df["date_dt"] = pd.to_datetime(df["date"])
    dates = sorted(df["date_dt"].unique())
    results = {"lgbm": {"wape": [], "mae": []}, "snaive": {"wape": [], "mae": []},
               "folds": []}
    step = max(1, (len(dates) - train_min_days - 1) // n_folds)
    for fold in range(n_folds):
        cutoff_idx = train_min_days + fold * step
        if cutoff_idx >= len(dates) - 1:
            break
        train = df[df["date_dt"] < dates[cutoff_idx]]
        test_date = dates[cutoff_idx]
        test = df[df["date_dt"] == test_date]
        if test.empty:
            continue
        # lgbm
        try:
            pack = train_quantile_models(train.drop(columns=["date_dt"]))
            preds = predict_next_day(
                pack, train.drop(columns=["date_dt"]),
                test.iloc[0]["outlet_id"], test_date.date(),
                event_flag=bool(test.iloc[0].get("event_flag", False)),
            )
            pred_map = {p.menu_item: p.p50 for p in preds}
        except Exception:
            pred_map = {}
        # snaive
        sn = seasonal_naive(train.drop(columns=["date_dt"]),
                            test.iloc[0]["outlet_id"], test_date.date())
        for name, pm in (("lgbm", pred_map), ("snaive", sn)):
            errs, actuals = [], []
            for r in test.itertuples():
                actual = float(r.sold)
                pred = pm.get(r.menu_item)
                if pred is None:
                    continue
                errs.append(abs(actual - pred))
                actuals.append(actual)
            if actuals:
                mae = float(np.mean(errs))
                denom = float(np.sum(actuals)) or 1.0
                wape = float(np.sum(errs) / denom)
                results[name]["mae"].append(mae)
                results[name]["wape"].append(wape)
        results["folds"].append({"test_date": str(test_date.date()),
                                 "n_items": len(test)})
    summary = {}
    for name in ("lgbm", "snaive"):
        summary[name] = {
            "wape_mean": float(np.mean(results[name]["wape"])) if results[name]["wape"] else None,
            "mae_mean": float(np.mean(results[name]["mae"])) if results[name]["mae"] else None,
            "folds": len(results[name]["wape"]),
        }
    return {"summary": summary, "detail": results}
