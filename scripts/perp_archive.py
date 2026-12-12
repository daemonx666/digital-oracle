"""Download verified Binance USD-M monthly archives for the intraday study."""
from __future__ import annotations

import argparse
import hashlib
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".deps" / "um-5m"
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
MONTHS = [f"{y}-{m:02}" for y in range(2023, 2027) for m in range(1, 13)
          if (2023, 11) <= (y, m) <= (2026, 11)]
EARLY = [f"{y}-{m:02}" for y in (2022, 2023) for m in range(1, 13)
         if (2022, 10) <= (y, m) <= (2023, 10)]
EXTRA = ["2021-12"] + [f"2022-{m:02}" for m in range(1,11)]
BLIND = ["2020-12"] + [f"2021-{m:02}" for m in range(1,13)]
KINDS = ("klines", "markPriceKlines", "fundingRate")


def location(symbol, month, kind):
    suffix = "fundingRate" if kind == "fundingRate" else "5m"
    folder = f"{kind}/{symbol}/" + ("5m/" if suffix == "5m" else "")
    return f"{folder}{symbol}-{suffix}-{month}.zip"


def verified(path):
    digest = Path(str(path) + ".CHECKSUM")
    return (path.is_file() and digest.is_file() and
            hashlib.sha256(path.read_bytes()).hexdigest() == digest.read_text().split(" ")[0].strip())


def fetch(rel, cadence="monthly"):
    path = CACHE / rel
    if verified(path):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://data.binance.vision/data/futures/um/{cadence}/" + rel
    for attempt in range(3):
        try:
            with urlopen(url + ".CHECKSUM", timeout=15) as src:
                digest = src.read(500).decode().split()[0]
            with urlopen(url, timeout=25) as src:
                content = src.read(8_000_000)
            if hashlib.sha256(content).hexdigest() != digest:
                raise ValueError("SHA-256 mismatch")
            path.write_bytes(content)
            Path(str(path) + ".CHECKSUM").write_text(f"{digest}  {path.name}\n")
            return
        except (OSError, ValueError, IndexError):
            if attempt == 2:
                raise
            time.sleep(2**attempt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=5)
    parser.add_argument("--early",action="store_true",help="additional untouched year plus warmup")
    parser.add_argument("--extra",action="store_true",help="2022 small-account audit")
    parser.add_argument("--blind",action="store_true",help="2021 independent paper study")
    args = parser.parse_args()
    months = BLIND if args.blind else EXTRA if args.extra else EARLY if args.early else MONTHS
    files = [location(s, m, k) for m in reversed(months) for s in SYMBOLS for k in KINDS]
    bad = []
    with ThreadPoolExecutor(max_workers=min(max(args.jobs, 1), 8)) as pool:
        jobs = {pool.submit(fetch, rel): rel for rel in files}
        for n, job in enumerate(as_completed(jobs), 1):
            if job.exception():
                bad.append((jobs[job], str(job.exception())))
            if n % 60 == 0 or n == len(files):
                print(f"{n}/{len(files)}, failures={len(bad)}", flush=True)
    if bad:
        raise SystemExit(str(bad[:5]))
    repair(months)



def timestamp(month):
    from datetime import datetime, timezone
    return int(datetime.fromisoformat(month+"-01").replace(tzinfo=timezone.utc).timestamp()*1000)


def after_month(month):
    all_months = BLIND[:-1]+EXTRA[:-1]+EARLY+MONTHS+["2026-12"]
    return timestamp(all_months[all_months.index(month)+1])


def records(path):
    from zipfile import ZipFile
    if not verified(path):
        raise ValueError(f"Missing or invalid checksum: {path}")
    with ZipFile(path) as archive:
        with archive.open(path.stem+".csv") as data:
            for line in data:
                if line[:1].isdigit():
                    yield line.strip().split(b",")


def price_rows(symbol, month, kind, path):
    patches = repairs(symbol, month, kind)
    if not patches:
        return records(path)
    raw = list(records(path))
    mapping = {int(row[0]):row for row in raw}
    if len(mapping)!=len(raw):
        raise ValueError("duplicate mark price")
    for day in patches:
        for row in records(CACHE/location(symbol,day,kind)):
            mapping.setdefault(int(row[0]),row)
    return [mapping[t] for t in sorted(mapping)]


def load_history(symbol, months):
    """Trade OHLC, volume, taker buy and mark OHLC, strictly aligned at 5m."""
    import math
    result, rates = [], {}
    for month in months:
        start = first_bar(month)
        stop = after_month(month)
        keys = [CACHE/location(symbol, month, kind) for kind in KINDS]
        trades = (r for r in price_rows(symbol, month, KINDS[0], keys[0]) if int(r[0])>=start)
        marks = (r for r in price_rows(symbol, month, KINDS[1], keys[1]) if int(r[0])>=start)
        for t, trade, mark in zip(range(start, stop, 300000), trades, marks, strict=True):
            if any(int(row[0]) != t or int(row[6]) != t+299999 for row in (trade, mark)):
                raise ValueError(f"Timestamp mismatch {symbol} {month} {t}")
            o,h,l,c,v = map(float, trade[1:6])
            buy = float(trade[9])
            mo,mh,ml,mc = map(float, mark[1:5])
            if not (0 < l <= min(o,c) <= max(o,c) <= h and 0 < ml <= min(mo,mc) <= max(mo,mc) <= mh
                    and 0 <= buy <= v and math.isfinite(h+mh+v)):
                raise ValueError(f"Bad OHLC {symbol} {t}")
            result.append((t,o,h,l,c,v,buy,mo,mh,ml,mc))
        for row in records(keys[2]):
            when = int(row[0])
            t = when//300000*300000
            if t < start:
                continue
            rate = float(row[2])
            if t in rates or when-t>60_000 or not start<=t<stop or not math.isfinite(rate):
                raise ValueError(f"Bad settlement {symbol} {month} {when}")
            rates[t] = rate
    times = sorted(rates)
    if not times or max(b-a for a,b in zip([result[0][0]]+times, times+[result[-1][0]+300000])) > 9*3600000:
        raise ValueError(f"Funding gap: {symbol}")
    return result, rates



def first_bar(month):
    # Skip missing mark bars in pre-study warmup. Still 480 hourly bars.
    return timestamp(month) + {"2020-12":17, "2023-11":10}.get(month,0)*86400000


REPAIRS = {"2022-10":["2022-10-02"], "2023-02":["2023-02-24"], "2026-06":["2026-06-29"]}


def repairs(symbol,month,kind):
    if kind=="markPriceKlines" and month=="2021-07" and symbol in ("BTCUSDT","SOLUSDT"):
        return [f"{month}-{day:02}" for day in (1,24,25,26,27)]
    extra={
        ("BTCUSDT","2022-07","markPriceKlines"): ["2022-07-31"],
        ("ETHUSDT","2022-07","markPriceKlines"): ["2022-07-12"],
        ("SOLUSDT","2022-02","klines"): ["2022-02-26","2022-02-27","2022-02-28"],
        ("SOLUSDT","2022-04","klines"): ["2022-04-01","2022-04-02"],
    }
    if kind=="markPriceKlines" and month in REPAIRS:
        return REPAIRS[month]
    return extra.get((symbol,month,kind),[])


def repair(months):
    for month in months:
        for symbol in SYMBOLS:
            for kind in KINDS[:2]:
                for day in repairs(symbol,month,kind):
                    fetch(location(symbol,day,kind), "daily")


if __name__ == "__main__":
    main()
