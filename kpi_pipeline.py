"""Weekly KPI pipeline: load new files -> clean -> check -> calculate -> report.

python kpi_pipeline.py                     process every new week in inbox/, report on the latest
python kpi_pipeline.py --week 2018-03-05   also choose which week to report on
Exit code 1 if any week failed its checks, so a scheduler can raise an alarm.
"""
import argparse
import html
import sqlite3
import sys
from pathlib import Path

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")   # Windows consoles cannot print symbols otherwise
HERE = Path(__file__).parent
FEEDS = {   # required columns, key, date columns
    "orders": (["order_id", "purchased_at", "state", "item_value", "freight"], ["order_id"], ["purchased_at"]),
    "deliveries": (["order_id", "purchased_at", "delivered_at", "promised_at"], ["order_id"],
                   ["purchased_at", "delivered_at", "promised_at"]),
    "reviews": (["review_id", "order_id", "review_score", "answered_at"], ["review_id", "order_id"], ["answered_at"]),
}
MAX_REJECTED = 0.05      # stop if more than 5% of a file is unusable
KPIS = {                 # label, format, which direction is good
    "orders": ("Orders", "{:,.0f}", "up"), "revenue": ("Revenue (R$)", "{:,.0f}", "up"),
    "avg_order_value": ("Avg order value (R$)", "{:,.0f}", "up"), "late_pct": ("Late deliveries", "{:.1f}%", "down"),
    "delivery_days": ("Avg delivery days", "{:.1f}", "down"), "avg_review": ("Avg review", "{:.2f}", "up"),
    "bad_review_pct": ("1-2 star reviews", "{:.1f}%", "down"),
}


class CheckFailed(Exception):
    """The week's data is not safe to load."""


def clean(name, df):
    """Return usable rows and a list of (issue, row count). Raise CheckFailed if unsafe."""
    columns, key, dates = FEEDS[name]
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise CheckFailed(f"{name}: missing columns {missing}")
    if df.empty:
        raise CheckFailed(f"{name}: file has no rows")
    df, issues, total = df[columns].copy(), [], len(df)

    dup = df.duplicated(key, keep="last")
    if dup.any():
        issues.append((f"{name}: duplicate rows removed", int(dup.sum())))
        df = df[~dup]

    bad = df[key].isna().any(axis=1)
    for c in dates:
        parsed = pd.to_datetime(df[c], errors="coerce")
        bad |= parsed.isna()
        df[c] = parsed.dt.strftime("%Y-%m-%d %H:%M:%S")
    if name == "orders":
        value = pd.to_numeric(df["item_value"], errors="coerce")
        bad |= value.isna() | (value <= 0)
    if name == "deliveries":
        bad |= df["delivered_at"] < df["purchased_at"]
    if name == "reviews":
        bad |= ~pd.to_numeric(df["review_score"], errors="coerce").isin([1, 2, 3, 4, 5])
    if bad.any():
        issues.append((f"{name}: invalid rows rejected", int(bad.sum())))
    if bad.sum() > MAX_REJECTED * total:
        raise CheckFailed(f"{name}: {bad.sum()} of {total} rows invalid (limit {MAX_REJECTED:.0%})")
    return df[~bad], issues


def setup(con):
    con.executescript("""
        CREATE TABLE IF NOT EXISTS orders(order_id TEXT PRIMARY KEY, purchased_at TEXT, state TEXT,
            item_value REAL, freight REAL, week TEXT);
        CREATE TABLE IF NOT EXISTS deliveries(order_id TEXT PRIMARY KEY, purchased_at TEXT, delivered_at TEXT,
            promised_at TEXT, week TEXT);
        CREATE TABLE IF NOT EXISTS reviews(review_id TEXT, order_id TEXT, review_score INTEGER, answered_at TEXT,
            week TEXT, PRIMARY KEY (review_id, order_id));
        CREATE TABLE IF NOT EXISTS load_log(week TEXT PRIMARY KEY, status TEXT, detail TEXT);""")


def load_week(con, folder):
    """Load one week completely or not at all."""
    week = folder.name
    try:
        frames, issues = {}, []
        for name in FEEDS:
            path = folder / f"{name}.csv"
            if not path.exists():
                raise CheckFailed(f"{name}.csv is missing")
            try:
                raw = pd.read_csv(path)
            except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError) as e:
                raise CheckFailed(f"{name}.csv cannot be read: {e}")
            frames[name], found = clean(name, raw)
            issues += found
        with con:       # one transaction for the whole week
            for name, df in frames.items():
                cols = FEEDS[name][0] + ["week"]
                rows = df.assign(week=week)[cols].astype(object).values.tolist()
                con.executemany(f"INSERT OR REPLACE INTO {name}({','.join(cols)}) "
                                f"VALUES ({','.join('?' * len(cols))})", rows)
            detail = "; ".join(f"{i} ({n})" for i, n in issues) or "No issues"
            con.execute("INSERT OR REPLACE INTO load_log VALUES (?, 'loaded', ?)", (week, detail))
        return True
    except CheckFailed as e:
        with con:
            con.execute("INSERT OR REPLACE INTO load_log VALUES (?, 'FAILED', ?)", (week, str(e)))
        print(f"FAILED {week}: {e}", file=sys.stderr)
        return False


def load_new(con, inbox):
    done = {w for (w,) in con.execute("SELECT week FROM load_log WHERE status = 'loaded'")}
    new = [f for f in sorted(inbox.iterdir()) if f.is_dir() and f.name not in done]
    return len(new), sum(not load_week(con, f) for f in new)


def calculate(con):
    df = pd.read_sql((HERE / "kpis.sql").read_text(encoding="utf-8"), con)
    # unusual = more than 2 standard deviations from the previous 8 weeks
    z = (df["value"] - df["normal"]) / df["spread"].where(df["spread"] > 0)
    df["unusual"] = (z.abs() > 2) & (df["weeks_of_history"] >= 8)
    good_up = df["kpi"].map(lambda k: KPIS[k][2] == "up")
    df["status"] = "normal"
    df.loc[df.unusual & ((z > 0) == good_up), "status"] = "better"
    df.loc[df.unusual & ((z > 0) != good_up), "status"] = "worse"
    return df


def line_chart(hist, kpi):
    """Small inline SVG with hover values."""
    label, fmt, _ = KPIS[kpi]
    h = hist[hist.kpi == kpi].tail(26)
    top = h.value.max() * 1.15 or 1
    X = lambda i: 10 + i * 440 / max(len(h) - 1, 1)
    Y = lambda v: 120 - v / top * 100
    pts = [(X(i), Y(v), w, v) for i, (w, v) in enumerate(zip(h.week, h.value))]
    path = " ".join(f"{x:.1f},{y:.1f}" for x, y, _, _ in pts)
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="9" fill="transparent">'
                   f'<title>Week of {w}: {fmt.format(v)}</title></circle>' for x, y, w, v in pts)
    x, y, _, v = pts[-1]
    return f"""<figure><figcaption>{label}, last {len(h)} weeks</figcaption>
<svg viewBox="0 0 520 145" role="img" aria-label="{label} by week">
<line x1="10" x2="450" y1="120" y2="120" stroke="#e4e4e4"/>
<polyline points="{path}" fill="none" stroke="#257de0" stroke-width="2" stroke-linejoin="round"/>
<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="#257de0"/>
<text x="{x + 8:.1f}" y="{y + 4:.1f}">{fmt.format(v)}</text>
<text class="m" x="10" y="138">{h.week.iloc[0]}</text><text class="m" x="450" y="138" text-anchor="end">{h.week.iloc[-1]}</text>
{dots}</svg></figure>"""


def summary_lines(now):
    """Plain-language headline sentences."""
    lines = []
    for r in now[now.status != "normal"].itertuples():
        label, fmt, _ = KPIS[r.kpi]
        mark = "▲ Better" if r.status == "better" else "▼ Worse"
        lines.append(f"{mark} than usual: {label} was {fmt.format(r.value)}; the 8-week average is {fmt.format(r.normal)}.")
    return lines or ["Every KPI is within its normal range."]


def write_report(kpis, log, week, out):
    out.mkdir(exist_ok=True)
    now = kpis[kpis.week == week].set_index("kpi").reindex(list(KPIS)).reset_index()
    now = now[now.value.notna()]
    hist = kpis[kpis.week <= week]
    rows = ""
    for r in now.itertuples():
        label, fmt, _ = KPIS[r.kpi]
        show = lambda v: fmt.format(v) if pd.notna(v) else "n/a"
        state = {"normal": "Normal", "better": "▲ Better than usual", "worse": "▼ Worse than usual"}[r.status]
        rows += (f"<tr class='{r.status}'><td>{label}</td><td>{show(r.value)}</td>"
                 f"<td>{show(r.last_week)}</td><td>{show(r.normal)}</td><td>{state}</td></tr>")
    bullets = "".join(f"<li>{html.escape(s)}</li>" for s in summary_lines(now))
    checks = "".join(f"<tr><td>{w}</td><td>{s}</td><td>{html.escape(d)}</td></tr>"
                     for w, s, d in log[log.week <= week].tail(4).iloc[::-1].itertuples(index=False))
    failed = log[log.status == "FAILED"]
    warn = (f"<p class='fail'>⚠ {len(failed)} week(s) failed checks and are not included: "
            f"{html.escape(', '.join(failed.week))}</p>" if len(failed) else "")
    page = f"""<!DOCTYPE html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Weekly KPI report, {week}</title><style>
body{{font:15px/1.5 "Segoe UI",system-ui,sans-serif;color:#191919;max-width:960px;margin:32px auto;padding:0 20px}}
h1{{font-size:24px;margin:0}}h2{{font-size:17px;margin:28px 0 8px}}.sub{{color:#666;margin:0 0 16px}}
table{{border-collapse:collapse;width:100%}}td,th{{padding:8px 10px;border-bottom:1px solid #e4e4e4;text-align:left}}
.k td:nth-child(n+2):nth-child(-n+4),.k th:nth-child(n+2):nth-child(-n+4){{text-align:right;font-variant-numeric:tabular-nums}}
.worse td:last-child{{color:#b32627;font-weight:600}}.better td:last-child{{color:#006c10;font-weight:600}}
.fail{{background:#fdecec;padding:10px 14px;border-radius:6px}}
.charts{{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:20px}}
figure{{margin:0}}figcaption{{font-weight:600}}svg{{width:100%}}svg text{{font-size:13px;fill:#191919}}svg .m{{fill:#666;font-size:11px}}
</style><h1>Weekly KPI report</h1><p class="sub">Week starting Monday {week}</p>{warn}
<h2>What stands out</h2><ul>{bullets}</ul>
<h2>KPIs</h2><table class="k"><tr><th>KPI</th><th>This week</th><th>Last week</th><th>8-week average</th><th>Status</th></tr>{rows}</table>
<h2>Trends</h2><div class="charts">{''.join(line_chart(hist, k) for k in ("orders", "late_pct", "avg_review", "delivery_days"))}</div>
<h2>Data checks</h2><table><tr><th>Week</th><th>Status</th><th>Detail</th></tr>{checks}</table></html>"""
    (out / f"report_{week}.html").write_text(page, encoding="utf-8")
    (out / "latest.html").write_text(page, encoding="utf-8")
    wide = hist.pivot(index="week", columns="kpi", values="value")[list(KPIS)].round(2)
    wide.rename(columns={k: v[0] for k, v in KPIS.items()}).to_excel(out / "kpi_history.xlsx")


def run(inbox, db, out, week=None):
    con = sqlite3.connect(db)
    try:
        setup(con)
        new, failed = load_new(con, inbox)
        kpis = calculate(con)
        if kpis.empty:
            print("No data loaded, so no report was written.", file=sys.stderr)
            return 1
        week = week or kpis.week.max()
        if week not in set(kpis.week):
            print(f"No loaded data for week {week}.", file=sys.stderr)
            return 1
        log = pd.read_sql("SELECT * FROM load_log ORDER BY week", con)
        write_report(kpis, log, week, out)
        print(f"New weeks: {new}, failed: {failed}. Report for {week}: {out / 'latest.html'}")
        for line in summary_lines(kpis[kpis.week == week]):
            print(" ", line)
        return 1 if failed else 0
    finally:
        con.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--week", help="Monday of the week to report on, YYYY-MM-DD")
    sys.exit(run(HERE / "inbox", HERE / "kpi.db", HERE / "reports", ap.parse_args().week))
