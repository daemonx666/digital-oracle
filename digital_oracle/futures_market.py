"""Read-only USD-M perpetual market data. No account or order endpoints."""
from __future__ import annotations

import math
import socket
import ssl
import time
from datetime import datetime, timezone

from .cache import TTLCache
from .concurrent import gather
from .http import HttpClientError, UrllibJsonClient

SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
PERIODS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000}
BASE = "https://fapi.binance.com"


class MarketOffline(ValueError):
    """Public market transport failure, safe to display without request details."""


def millis():
    return int(time.time() * 1000)


def check(symbol, interval="5m"):
    if symbol not in SYMBOLS or not isinstance(interval, str) or interval not in PERIODS:
        raise ValueError("仅支持 BTC、ETH、SOL 的 USDT 永续和指定周期")


def num(raw, positive=False):
    value = float(raw)
    if not math.isfinite(value) or (positive and value <= 0):
        raise ValueError("行情数值无效")
    return value


def parse_bars(raw, interval):
    step = PERIODS[interval]
    result = []
    for row in raw:
        t = int(row[0])
        o, h, low, c = (num(x, True) for x in row[1:5])
        volume, taker = num(row[5]), num(row[9])
        if (int(row[6]) != t + step - 1 or t % step or not low <= min(o, c) <= max(o, c) <= h
                or not 0 <= taker <= volume or (result and result[-1]["t"] + step != t)):
            raise ValueError("K 线缺失、重复或价格异常")
        result.append(dict(t=t, o=o, h=h, l=low, c=c, v=volume, buy=taker))
    return result


def fresh(timestamp):
    if not -3000 <= millis() - timestamp <= 15000:
        raise ValueError("报价已过期，请检查网络和系统时间")


class Market:
    def __init__(self, client=None):
        self.http = client or UrllibJsonClient(timeout_seconds=6, retry_attempts=1)
        self.cache = TTLCache(max_entries=90)
        self.blocked = 0

    def get(self, path, symbol, ttl=0, **params):
        check(symbol)

        def fetch():
            if self.blocked > time.monotonic():
                raise MarketOffline("行情接口限流，暂缓请求")
            try:
                return self.http.get_json(BASE + path, params={"symbol": symbol, **params})
            except HttpClientError as exc:
                if exc.status in (418, 429):
                    self.blocked = time.monotonic() + 120
                cause = getattr(exc.__cause__, "reason", exc.__cause__)
                if exc.status:
                    reason = f"HTTP {exc.status}"
                elif isinstance(cause, TimeoutError):
                    reason = "连接超时"
                elif isinstance(cause, socket.gaierror):
                    reason = "域名解析失败"
                elif isinstance(cause, ssl.SSLError):
                    reason = "TLS 连接失败"
                else:
                    reason = "未获得有效响应"
                raise MarketOffline(f"币安 {symbol} {path.split('/')[-1]} · {reason}") from None

        return self.cache.get_or_call((symbol, path, tuple(params.items())), ttl, fetch)

    def bars(self, symbol, interval, limit=250, end=None, mark=False):
        check(symbol, interval)
        extra = {"endTime": end} if end is not None else {}
        path = "/fapi/v1/markPriceKlines" if mark else "/fapi/v1/klines"
        data = self.get(path, symbol, 60 if end else 4, interval=interval, limit=limit, **extra)
        bars = parse_bars(data, interval)
        if len(bars) < 40:
            raise ValueError("有效 K 线不足")
        if end and (len(bars) != limit or bars[-1]["t"] + PERIODS[interval] != end + 1):
            raise ValueError("回测时间段数据不完整")
        return bars

    def quote(self, symbol):
        data = gather({
            "mark": lambda: self.get("/fapi/v1/premiumIndex", symbol, 1),
            "depth": lambda: self.get("/fapi/v1/depth", symbol, 1, limit=5),
        })
        if data.errors:
            raise next(iter(data.errors.values()))
        price, book = data.results["mark"], data.results["depth"]
        stamp, event = int(price["time"]), int(book["E"])
        fresh(stamp)
        fresh(event)
        if price["symbol"] != symbol:
            raise ValueError("行情代码不一致")
        levels = {key: [[num(p, True), num(q, True)] for p, q in book[key][:5]]
                  for key in ("bids", "asks")}
        if not all(levels.values()) or levels["bids"][0][0] >= levels["asks"][0][0]:
            raise ValueError("盘口不可用")
        return dict(t=min(stamp, event), mark=num(price["markPrice"], True), index=num(price["indexPrice"], True),
                    rate=num(price["lastFundingRate"]), next=int(price["nextFundingTime"]), **levels)

    def sentiment(self, symbol):
        def interest():
            data = self.get("/fapi/v1/openInterest", symbol, 15)
            return dict(oi=num(data["openInterest"]), oiTime=int(data["time"]))

        def ratio():
            row = self.get("/futures/data/globalLongShortAccountRatio", symbol, 60, period="5m", limit=1)[0]
            return dict(ratio=num(row["longShortRatio"]), ratioTime=int(row["timestamp"]))

        result = gather({"持仓量": interest, "多空比": ratio})
        info = {"errors": {k: str(v) for k, v in result.errors.items()}}
        for values in result.results.values():
            info.update(values)
        return info

    def funding(self, symbol, start, end):
        raw = self.get("/fapi/v1/fundingRate", symbol, 60, startTime=start, endTime=end, limit=1000)
        rows = [(int(r["fundingTime"]), num(r["fundingRate"]), num(r["markPrice"], True)) for r in raw]
        times = [r[0] for r in rows]
        if (len(rows) >= 1000 or times != sorted(set(times)) or any(t < start or t > end for t in times)
                or any(b-a > 9*3600_000 for a,b in zip([start]+times, times+[end]))):
            raise ValueError("资金费历史不完整，请缩短区间或稍后重试")
        return rows

    def history(self, symbol, interval, count, through=None):
        check(symbol, interval)
        if type(count) is not int or not 100 <= count <= 1000:
            raise ValueError("回测范围为 100 至 1000 根 K 线")
        step = PERIODS[interval]
        latest = millis() // step * step - 1
        end = latest
        if through:
            date = datetime.strptime(through, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            end = min(latest, int(date.timestamp()*1000) + 86_400_000 - 1)
        start = end + 1 - count * step
        result = gather({
            "成交价": lambda: self.bars(symbol, interval, count + 40, end),
            "标记价": lambda: self.bars(symbol, interval, count, end, True),
            "资金费": lambda: self.funding(symbol, start, end),
        })
        if result.errors:
            raise ValueError("；".join(f"{k} · {v}" for k, v in result.errors.items()))
        return result.results["成交价"], result.results["标记价"], result.results["资金费"]
