"""Local-only paper ledger. Never accepts a price or balance from the client."""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone

from .futures_engine import (START, STRATEGIES, backtest, close_position, funding, indicators,
                             liquidation, open_position, pnl, settings, stats, trigger)
from .futures_market import Market, PERIODS, SYMBOLS, check, fresh, millis
from .monitor_store import rows

SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_account(
    id INTEGER PRIMARY KEY, cash REAL NOT NULL, losses INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS paper_symbols(
    symbol TEXT PRIMARY KEY, position TEXT, plan TEXT, last_bar INTEGER,
    last_mark REAL, last_tick INTEGER, error TEXT
);
CREATE TABLE IF NOT EXISTS paper_fills(
    id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, closed INTEGER NOT NULL,
    net REAL NOT NULL, detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS paper_reports(
    id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, created INTEGER NOT NULL, text TEXT NOT NULL
);
"""


def dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def decode(value):
    return json.loads(value) if value else None


class Paper:
    def __init__(self, store, analyst, market=None):
        self.store, self.analyst = store, analyst
        self.market = market or Market()
        self.locks = {k: threading.Lock() for k in SYMBOLS}
        self.wake = threading.Event()
        self.stop = threading.Event()
        with store.connection(write=True) as db:
            db.executescript(SCHEMA)
            db.execute("INSERT OR IGNORE INTO paper_account VALUES(1,?,0)", (START,))
            db.executemany("INSERT OR IGNORE INTO paper_symbols(symbol) VALUES(?)", [(s,) for s in SYMBOLS])

    @staticmethod
    def positions(db):
        return [decode(r[0]) for r in db.execute("SELECT position FROM paper_symbols WHERE position IS NOT NULL")]

    def state(self):
        with self.store.connection() as db:
            account = dict(db.execute("SELECT * FROM paper_account").fetchone())
            symbols = rows(db, "SELECT * FROM paper_symbols ORDER BY symbol")
            curve, recent = [START], []
            for row in db.execute("SELECT net FROM paper_fills ORDER BY id"):
                curve.append(curve[-1]+row[0])
            for row in db.execute("SELECT detail FROM paper_fills ORDER BY id DESC LIMIT 100"):
                recent.append(decode(row[0]))
            reports = rows(db, "SELECT * FROM paper_reports ORDER BY id DESC LIMIT 15")
        locked = floating = 0
        for item in symbols:
            item["plan"] = decode(item["plan"])
            p = item["position"] = decode(item["position"])
            if p:
                p["liq"] = liquidation(p)
                p["unrealized"] = pnl(p, item["last_mark"]) + p["funding"]
                locked += p["config"]["margin"]
                floating += p["unrealized"]
        return dict(cash=account["cash"], available=account["cash"]-locked, locked=locked,
                    equity=account["cash"]+floating, losses=account["losses"], symbols=symbols,
                    trades=recent, realized=curve[-1]-START, count=len(curve)-1,
                    drawdown=stats([], curve)["drawdown"], model=self.analyst.model, reports=reports)

    def chart(self, symbol, interval):
        bars = self.market.bars(symbol, interval)
        now = millis()
        step = PERIODS[interval]
        # The last cached row might have been fetched just before the boundary.
        # A newer candle is required as evidence that the previous one closed.
        if bars[-1]["t"] != now//step*step:
            raise ValueError("等待新周期行情，暂不计算收线信号")
        closed = bars[:-1]
        features = indicators(closed)
        return dict(bars=bars, feature=features[-1], closed=closed[-1]["t"],
                    lines=[[p["ema12"], p["ema26"]] for p in features])

    def read(self, action, args):
        if action == "account":
            return self.state()
        symbol, interval = args.get("symbol"), args.get("interval", "5m")
        check(symbol, interval)
        if action == "chart":
            return self.chart(symbol, interval)
        if action == "quote":
            return self.market.quote(symbol)
        if action == "sentiment":
            return self.market.sentiment(symbol)
        raise ValueError("行情类型无效")

    def change(self, action, data):
        symbol, interval = data.get("symbol"), data.get("interval", "5m")
        check(symbol, interval)
        strategy = data.get("strategy", "trend")
        if action == "backtest":
            config = settings(data)
            if strategy not in STRATEGIES or config["hold"]*60_000 < PERIODS[interval]:
                raise ValueError("请检查策略，最长持仓至少为一个 K 线周期")
            series = self.market.history(symbol, interval, data.get("count", 500), data.get("through"))
            return backtest(symbol, interval, strategy, config, *series)
        if action == "report":
            return self.report(symbol, interval)
        if action in ("plan", "pause", "resume"):
            with self.store.connection(write=True) as db:
                if action == "resume":
                    db.execute("UPDATE paper_account SET losses=0 WHERE losses>=3")
                else:
                    plan = None
                    if action == "plan":
                        if strategy not in STRATEGIES:
                            raise ValueError("未知策略")
                        if db.execute("SELECT losses FROM paper_account").fetchone()[0] >= 3:
                            raise ValueError("连续亏损暂停中")
                        plan = dump(dict(strategy=strategy, interval=interval, config=settings(data)))
                    db.execute("UPDATE paper_symbols SET plan=?,last_bar=NULL,error=NULL WHERE symbol=?",
                               (plan, symbol))
            self.wake.set()
            return {"ok": True}
        if action not in ("open", "close"):
            raise ValueError("无效操作")
        with self.locks[symbol]:
            self.update(symbol, action, data)
        self.wake.set()
        return {"ok": True}

    def update(self, symbol, action="tick", data=None):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM paper_symbols WHERE symbol=?", (symbol,)).fetchone()
        p, plan, bar, side = decode(row["position"]), decode(row["plan"]), None, 0
        if action == "close" and not p:
            raise ValueError("没有可平仓位")
        if action == "open" and (p or plan):
            raise ValueError("已有仓位或策略正在运行")
        if action == "tick" and not p:
            if not plan:
                return
            step = PERIODS[plan["interval"]]
            if row["last_bar"] is not None and row["last_bar"] >= (millis()//step-1)*step:
                return
            chart = self.chart(symbol, plan["interval"])
            bar = chart["closed"]
            # Do not act on an old signal after an outage or when enabling mid-bar.
            if millis() - (bar+step) <= 30_000:
                side = chart["feature"]["signals"][plan["strategy"]]
        quote = self.market.quote(symbol)
        stamp = millis()
        if p and stamp >= p["next"]:
            rates = self.market.funding(symbol, p["next"]-1000, stamp)
            if not rates or rates[0][0]-p["next"] > 60_000 or quote["next"] <= stamp:
                raise ValueError("等待资金费结算数据，暂缓估值")
            for when, rate, mark in rates:
                if when > p["opened"]:
                    funding(p, rate, mark)
            p["next"] = quote["next"]
        with self.store.connection(write=True) as db:
            current = db.execute("SELECT * FROM paper_symbols WHERE symbol=?", (symbol,)).fetchone()
            if current["position"] != row["position"] or current["plan"] != row["plan"]:
                raise ValueError("状态已变化，请重试")
            fresh(quote["t"])
            if bar is not None:
                db.execute("UPDATE paper_symbols SET last_bar=? WHERE symbol=?", (bar, symbol))
            account = db.execute("SELECT * FROM paper_account").fetchone()
            mark = quote["mark"]
            if p:
                price = quote["bids" if p["side"] == 1 else "asks"][0][0]
                reason = trigger(p, price, price, mark, mark, stamp)
                if reason or action == "close":
                    trade = close_position(p, mark if reason == "模拟强平" else price, stamp, reason or "手动")
                    losses = account["losses"]+1 if trade["net"] < 0 else 0
                    db.execute("INSERT INTO paper_fills(symbol,closed,net,detail) VALUES(?,?,?,?)",
                               (symbol, stamp, trade["net"], dump(trade)))
                    db.execute("UPDATE paper_account SET cash=cash+?, losses=?",
                               (trade["net"]+p["entry_fee"], losses))
                    if losses >= 3:
                        db.execute("UPDATE paper_symbols SET plan=NULL")
                    p = None
            elif action == "open" or side:
                if account["losses"] >= 3:
                    raise ValueError("连续亏损已暂停开仓，请先复盘")
                config = settings(data) if action == "open" else plan["config"]
                direction = data.get("side") if action == "open" else side
                price = quote["asks" if direction == 1 else "bids"][0][0]
                p = open_position(symbol, direction, price, stamp, config,
                                  "manual" if action == "open" else plan["strategy"])
                free = account["cash"] - sum(x["config"]["margin"] for x in self.positions(db))
                if config["margin"] > account["cash"]*0.2 or config["margin"]+p["entry_fee"] > free:
                    raise ValueError("保证金超过钱包余额的 20% 或可用资金不足")
                if quote["next"] <= stamp:
                    raise ValueError("资金费时间异常，请稍后重试")
                p["next"] = quote["next"]
                db.execute("UPDATE paper_account SET cash=cash-?", (p["entry_fee"],))
            db.execute("UPDATE paper_symbols SET position=?,last_mark=?,last_tick=?,error=NULL WHERE symbol=?",
                       (dump(p) if p else None, mark, stamp, symbol))

    def loop(self):
        while not self.stop.is_set():
            try:
                with self.store.connection() as db:
                    active = [r[0] for r in db.execute(
                        "SELECT symbol FROM paper_symbols WHERE plan IS NOT NULL OR position IS NOT NULL")]
                for symbol in active:
                    if self.stop.is_set():
                        return
                    with self.locks[symbol]:
                        try:
                            self.update(symbol)
                        except Exception as exc:
                            error = str(exc)[:160]
                            with self.store.connection(write=True) as db:
                                db.execute("UPDATE paper_symbols SET error=? WHERE symbol=?", (error, symbol))
                            logging.warning("paper tick %s: %s", symbol, error)
            except Exception:
                logging.exception("paper loop")
            self.wake.wait(5)
            self.wake.clear()

    def report(self, symbol, interval):
        if not self.analyst.enabled:
            raise ValueError("请先配置模型")
        chart = self.chart(symbol, interval)
        context = self.market.sentiment(symbol)
        quote = self.market.quote(symbol)
        recent = [t for t in self.state()["trades"] if t["symbol"] == symbol][:10]
        evidence = [{"bar_open_time": chart["closed"], **chart["feature"]}, context, {k:quote[k] for k in ("t","mark","rate","index")},
                    [{k:t[k] for k in ("side","entry","exit","reason","net","fees","funding","closed")} for t in recent]]
        data = dict(title=f"{symbol} {interval} 虚拟交易复盘",
                    question="结合已收盘指标和近期模拟成交，区分费用、信号与风险，不给买卖指令。",
                    generated_at=datetime.now(timezone.utc).isoformat(), notes=["时间戳为毫秒，方向 1 多、-1 空。"],
                    cards=[{"summary_line":dump(e)} for e in evidence], derived_cards=[], errors=context["errors"])
        text = self.analyst.generate(data)
        with self.store.connection(write=True) as db:
            db.execute("INSERT INTO paper_reports(symbol,created,text) VALUES(?,?,?)", (symbol, millis(), text))
        return {"text": text}
