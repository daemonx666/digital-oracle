"""Verified public Binance Vision spot and open interest archives."""
from __future__ import annotations

import argparse
import csv
import hashlib
import http.client
import io
import math
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timezone,timedelta
from pathlib import Path
import sys
import threading
import time
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.trend_archive import HOLDOUT, SYMBOLS, OTHER, MONTHS, timestamp, STEP
from scripts.perp_archive import verified

CACHE=Path(__file__).resolve().parents[1]/".deps"/"flows"
DATES=MONTHS[-38:]  # October 2023 to November 2026
PRIOR_START="2024-11-29"
OI_START="2025-11-29"
OI_END="2026-12-01"
LOCAL=threading.local()


def days(start,end):
    now=datetime.fromisoformat(start)
    while now<datetime.fromisoformat(end):
        yield now.date().isoformat()
        now+=timedelta(days=1)


def spot(symbol,month):
    return f"spot/monthly/klines/{symbol}/5m/{symbol}-5m-{month}.zip"


def metric(symbol,day):
    return f"futures/um/daily/metrics/{symbol}/{symbol}-metrics-{day}.zip"


def get(rel):
    if not getattr(LOCAL,"session",None):
        LOCAL.session=http.client.HTTPSConnection("data.binance.vision",timeout=15)
    c=LOCAL.session
    c.request("GET","/data/"+rel)
    r=c.getresponse()
    body=r.read(8_000_000)
    if r.status==404:
        raise FileNotFoundError(rel)
    if r.status!=200:
        raise ValueError(f"HTTP {r.status}")
    return body


def download(rel):
    path=CACHE/rel
    if verified(path):
        return
    path.parent.mkdir(parents=True,exist_ok=True)
    for attempt in range(3):
        try:
            expected=get(rel+".CHECKSUM").decode().split()[0]
            body=get(rel)
            if hashlib.sha256(body).hexdigest()!=expected:
                raise ValueError("digest mismatch")
            path.write_bytes(body)
            Path(str(path)+".CHECKSUM").write_text(f"{expected}  {path.name}\n")
            time.sleep(.12)
            return
        except FileNotFoundError:
            raise
        except (http.client.HTTPException,OSError,ValueError,IndexError):
            if getattr(LOCAL,"session",None):
                LOCAL.session.close()
            LOCAL.session=None
            if attempt==2:
                raise
            time.sleep(2**attempt)


def fetch(prior=False):
    files=[spot(s,m) for s in SYMBOLS+OTHER+HOLDOUT for m in DATES]
    files.extend(metric(s,d) for d in days(OI_START,OI_END) for s in SYMBOLS)
    if prior:
        files=[metric(s,d) for d in days(PRIOR_START,OI_START) for s in SYMBOLS]
    failed=[]
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs={pool.submit(download,r):r for r in files}
        for n,task in enumerate(as_completed(jobs),1):
            if task.exception():
                failed.append((jobs[task],str(task.exception())[:80]))
            if n%200==0 or n==len(jobs):
                print(n,len(jobs),len(failed),"failures",flush=True)
    if failed:
        print(failed[:6])
        raise SystemExit(1)


def rows(rel):
    path=CACHE/rel
    if not verified(path):
        raise ValueError("Missing or unverified: "+rel)
    with ZipFile(path) as z:
        with z.open(path.stem+".csv") as f:
            yield from csv.reader(io.TextIOWrapper(f,encoding="utf-8-sig"))


def spot_history(symbol):
    result={}
    for m in DATES:
        for row in rows(spot(symbol,m)):
            if not row or not row[0].isdigit():
                continue
            t=int(row[0])
            if t>=10**15:
                t//=1000
            close,volume,buy=map(float,(row[4],row[5],row[9]))
            if t%STEP or t in result or not (close>0 and 0<=buy<=volume and math.isfinite(close+volume)):
                raise ValueError((symbol,m,t))
            result[t]=(close,volume,buy)
    return result


def interest_history(symbol,start=OI_START,end=OI_END):
    """Unsorted rows are allowed. Discard conflicting boundaries, never backfill."""
    result={}
    for d in days(start,end):
        source=rows(metric(symbol,d))
        header=next(source)
        i=header.index("sum_open_interest")
        for row in source:
            if not row or row[1]!=symbol:
                continue
            t=int(datetime.fromisoformat(row[0]).replace(tzinfo=timezone.utc).timestamp()*1000)
            try:
                value=float(row[i])
            except ValueError:
                continue
            if not math.isfinite(value) or value<=0 or t%STEP:
                continue
            result[t]=value if t not in result or result[t]==value else None
    return {t:v for t,v in result.items() if v is not None}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prior",action="store_true",help="additional earlier OI archives only")
    fetch(parser.parse_args().prior)
