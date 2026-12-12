"""Long-span Binance USD-M archive. No gap filling with invented prices."""
from __future__ import annotations

import argparse
import calendar
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
import math
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.perp_archive import CACHE, KINDS, SYMBOLS, records, timestamp, fetch, location, verified
from scripts.extreme_archive import OTHER

STEP=300000
DAY=86400000
MONTHS=[f"{y}-{m:02}" for y in range(2020,2027) for m in range(1,13) if (y,m)<=(2026,11)]
HOLDOUT=("ADAUSDT","LINKUSDT","LTCUSDT")
START={**dict.fromkeys(HOLDOUT,"2022-10"),**dict.fromkeys(SYMBOLS[:2],"2020-01"),"SOLUSDT":"2020-11",**dict.fromkeys(OTHER,"2020-11")}


def available(symbol):
    return MONTHS[MONTHS.index(START[symbol]):]


def end_of(month):
    return timestamp(month)+calendar.monthrange(*map(int,month.split("-")))[1]*DAY


def dates(indices):
    return sorted({datetime.fromtimestamp(t/1000,timezone.utc).date().isoformat() for t in indices})


def download(requests):
    errors=[]
    pending=[(path,kind) for path,kind in requests if not verified(CACHE/path)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs={pool.submit(fetch,path,kind):path for path,kind in pending}
        for i,job in enumerate(as_completed(jobs),1):
            if job.exception():
                errors.append((jobs[job],str(job.exception())))
            if i%100==0 or i==len(pending):
                print(f"{i}/{len(pending)} archive downloads, {len(errors)} errors",flush=True)
    if errors:
        print("Unavailable",errors[:6],flush=True)


def source(symbol,m,kind):
    path=CACHE/location(symbol,m,kind)
    if not path.exists() and kind in KINDS[:2]:
        return {}
    if not verified(path):
        raise ValueError(f"Unverified archive: {path}")
    start,stop=timestamp(m),end_of(m)
    data={}
    for row in records(path):
        t=int(row[0])
        if t in data or not start<=t<stop:
            raise ValueError(f"Invalid timestamp {path} {t}")
        data[t]=row
    return data


def missing_days(symbol,m,kind,rows):
    return dates(set(range(timestamp(m),end_of(m),STEP)).difference(rows))


def repair_requests(symbols):
    for s in symbols:
        for m in available(s):
            for k in KINDS[:2]:
                for day in missing_days(s,m,k,source(s,m,k)):
                    yield location(s,day,k),"daily"


def prices(symbol,month,kind):
    data=source(symbol,month,kind)
    for day in missing_days(symbol,month,kind,data):
        path=CACHE/location(symbol,day,kind)
        if verified(path):
            for row in records(path):
                data.setdefault(int(row[0]),row)
    return data


def inspect(symbol):
    issues=[]
    times=[]
    for m in available(symbol):
        for kind in KINDS[:2]:
            data=prices(symbol,m,kind)
            gap=set(range(timestamp(m),end_of(m),STEP)).difference(data)
            if gap:
                issues.append((m,kind,len(gap),dates(gap)[:4]))
        times.extend(sorted(source(symbol,m,KINDS[2])))
    gaps=[(a,b) for a,b in zip(times,times[1:]) if b-a>9*3600000]
    print(symbol, "price gaps",issues[:12], "funding",len(times),"gaps",len(gaps),dates([a for a,b in gaps])[:5],flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--other", action="store_true")
    parser.add_argument("--holdout",action="store_true",help="independent ADA, LINK and LTC group")
    parser.add_argument("--verify-only",action="store_true")
    args=parser.parse_args()
    symbols=HOLDOUT if args.holdout else OTHER if args.other else SYMBOLS
    if not args.verify_only:
        download((location(s,m,k),"monthly") for s in symbols for m in available(s) for k in KINDS)
        download(repair_requests(symbols))
    for s in symbols:
        inspect(s)


def load(symbol, first, last):
    """Missing market bars suspend entries. A missing mark is never interpolated."""
    data=[]
    rates={}
    holes=set()
    for m in MONTHS[MONTHS.index(first):MONTHS.index(last)+1]:
        start,end=timestamp(m),end_of(m)
        if m<START[symbol]:
            data.extend([None]*((end-start)//STEP))
            continue
        trades,marks=(prices(symbol,m,k) for k in KINDS[:2])
        if min(len(trades),len(marks))<.95*((end-start)//STEP):
            raise ValueError(f"insufficient coverage: {symbol} {m}")
        for t in range(start,end,STEP):
            a,b=trades.get(t),marks.get(t)
            if a is None or b is None:
                holes.add(len(data))
            if a is None:
                data.append(None)
                continue
            if any(int(r[6])!=t+STEP-1 for r in (a,b) if r is not None):
                raise ValueError(f"invalid duration {symbol} {t}")
            o,h,l,c,v=map(float,a[1:6])
            buy=float(a[9])
            if not (0<l<=min(o,c)<=max(o,c)<=h and 0<=buy<=v and math.isfinite(h+v)):
                raise ValueError(f"invalid trade bar {symbol} {t}")
            mark=(None,)*4
            if b is not None:
                mo,mh,ml,mc=map(float,b[1:5])
                if not (0<ml<=min(mo,mc)<=max(mo,mc)<=mh and math.isfinite(mh)):
                    raise ValueError(f"invalid mark {symbol} {t}")
                mark=(mo,mh,ml,mc)
            data.append((t,o,h,l,c,v,buy,*mark))
        for when,r in source(symbol,m,"fundingRate").items():
            t=when//STEP*STEP
            rate=float(r[2])
            if t in rates or when-t>60000 or not math.isfinite(rate):
                raise ValueError(f"invalid funding {symbol} {t}")
            rates[t]=rate
    times=[timestamp(max(first,START[symbol])),*sorted(rates),end_of(last)]
    if any(b-a>9*3600000 for a,b in zip(times,times[1:])):
        raise ValueError(f"funding gap {symbol}")
    return data,rates,holes


if __name__=="__main__":
    main()
