"""Build the untouched cross-market archive, using verified Binance Vision files."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.perp_archive import KINDS, MONTHS, fetch, location, load_history, repairs

OTHER = ("BNBUSDT", "DOGEUSDT", "XRPUSDT")
PERIOD = MONTHS[-13:]  # November 2025 warmup, December 2025 through November 2026


def main():
    requests = [(location(s,m,k),"monthly") for s in OTHER for m in PERIOD for k in KINDS]
    requests.extend((location(s,d,k),"daily") for s in OTHER for m in PERIOD
                    for k in KINDS for d in repairs(s,m,k))
    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs = {pool.submit(fetch,path,kind):path for path,kind in requests}
        failed = [(jobs[j],str(j.exception())) for j in as_completed(jobs) if j.exception()]
    if failed:
        raise SystemExit(str(failed[:5]))
    for s in OTHER:
        prices, funding = load_history(s,PERIOD)
        print(s,len(prices),len(funding))


if __name__=="__main__":
    main()
