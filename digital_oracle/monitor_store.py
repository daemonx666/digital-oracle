"""One monitor per database. All writes, including alert transitions, are atomic."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .snapshots import list_topics

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
    key TEXT PRIMARY KEY, name TEXT NOT NULL, minutes INTEGER NOT NULL DEFAULT 60,
    enabled INTEGER NOT NULL DEFAULT 0, visible INTEGER NOT NULL DEFAULT 1,
    due INTEGER, queued INTEGER, running INTEGER, last_run INTEGER
);
CREATE TABLE IF NOT EXISTS runs(
    id INTEGER PRIMARY KEY, job TEXT NOT NULL REFERENCES jobs(key), ts INTEGER NOT NULL,
    status TEXT NOT NULL, payload TEXT NOT NULL, summary TEXT NOT NULL,
    analysis TEXT, model TEXT, ai_error TEXT, ai_state TEXT NOT NULL DEFAULT 'idle'
);
CREATE INDEX IF NOT EXISTS run_lookup ON runs(job,id DESC);
CREATE TABLE IF NOT EXISTS samples(
    run INTEGER NOT NULL REFERENCES runs(id), job TEXT NOT NULL, metric TEXT NOT NULL,
    value REAL NOT NULL, as_of TEXT NOT NULL, stale INTEGER NOT NULL,
    PRIMARY KEY(run,metric)
);
CREATE INDEX IF NOT EXISTS metric_lookup ON samples(job,metric,run DESC);
CREATE TABLE IF NOT EXISTS rules(
    id INTEGER PRIMARY KEY, job TEXT NOT NULL REFERENCES jobs(key), metric TEXT NOT NULL,
    title TEXT NOT NULL, unit TEXT NOT NULL, op TEXT NOT NULL, threshold REAL NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1, active INTEGER NOT NULL DEFAULT 0,
    UNIQUE(job,metric,op)
);
CREATE TABLE IF NOT EXISTS events(
    id INTEGER PRIMARY KEY, rule INTEGER NOT NULL REFERENCES rules(id),
    run INTEGER NOT NULL REFERENCES runs(id), value REAL NOT NULL, threshold REAL NOT NULL,
    active INTEGER NOT NULL
);
"""


def rows(db, query, args=()):
    return [dict(r) for r in db.execute(query, args)]


def cards(data):
    return data["cards"] + data["derived_cards"]


def validate_symbol(value):
    if not isinstance(value, str):
        raise ValueError("请输入股票代码")
    symbol = value.strip().upper()
    if not re.fullmatch(r"[0-9]{6}|[A-Z]{1,8}(?:[.-][A-Z]{1,3})?", symbol):
        raise ValueError("请使用六位 A 股代码或美股代码，如 600519、NVDA、BRK-B")
    return symbol.replace(".", "-")


def finite(value):
    return type(value) in (float, int) and abs(value) <= 1e30 and math.isfinite(value)


class Store:
    def __init__(self, path):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.connection(write=True) as db:
            db.executescript(SCHEMA)
            db.executemany("INSERT OR IGNORE INTO jobs(key,name) VALUES(?,?)",
                           [(t.id, t.title) for t in list_topics()])
            # A single process owns the scheduler. Resume interrupted work after restart.
            db.execute("UPDATE jobs SET queued=?,running=NULL WHERE running IS NOT NULL AND visible=1",
                       (int(time.time()),))
            db.execute("UPDATE runs SET ai_state='error',ai_error='服务中断，请重试' WHERE ai_state='running'")

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        finally:
            db.close()

    def state(self):
        with self.connection() as db:
            jobs = rows(db, """SELECT j.*,r.ts,r.status,r.ai_state FROM jobs j
                LEFT JOIN runs r ON r.id=j.last_run WHERE visible=1 ORDER BY j.rowid""")
            rules = rows(db, """SELECT r.* FROM rules r JOIN jobs j ON j.key=r.job
                WHERE j.visible=1 ORDER BY r.id DESC""")
            events = rows(db, """SELECT e.*,r.title,r.unit,r.job,r.op,x.ts FROM events e
                JOIN rules r ON e.rule=r.id JOIN runs x ON x.id=e.run ORDER BY e.id DESC LIMIT 100""")
            return dict(jobs=jobs, rules=rules, events=events)

    def history(self, key, before):
        with self.connection() as db:
            return rows(db, """SELECT id,ts,status,ai_state FROM runs WHERE job=? AND id<?
                        ORDER BY id DESC LIMIT 50""", (key, before))

    def detail(self, run):
        with self.connection() as db:
            item = db.execute("SELECT * FROM runs WHERE id=?", (run,)).fetchone()
            if not item:
                raise ValueError("找不到采集记录")
            return {**item, "payload": json.loads(item["payload"])}

    def samples(self, key, metric, until):
        with self.connection() as db:
            return rows(db, """SELECT s.run,r.ts,s.as_of,s.value,s.stale FROM samples s
                  JOIN runs r ON r.id=s.run WHERE s.job=? AND s.metric=? AND s.run<=?
                  ORDER BY s.run DESC LIMIT 120""", (key, metric, until))[::-1]

    def change(self, action, data):
        now = int(time.time())
        key = data.get("key")
        with self.connection(write=True) as db:
            if action == "watch":
                symbol = validate_symbol(data.get("symbol"))
                key = "stock:" + symbol
                db.execute("""INSERT INTO jobs(key,name) VALUES(?,?)
                    ON CONFLICT(key) DO UPDATE SET visible=1""", (key, symbol))
            if not isinstance(key, str):
                raise ValueError("任务参数错误")
            job = db.execute("SELECT * FROM jobs WHERE key=? AND visible=1", (key,)).fetchone()
            if not job:
                raise ValueError("未找到任务")
            if action in ("watch", "collect"):
                if job["running"] is None and job["queued"] is None:
                    db.execute("UPDATE jobs SET queued=? WHERE key=?", (now, key))
            elif action == "schedule":
                minutes, enabled = data.get("minutes"), data.get("enabled")
                if type(minutes) is not int or not 5 <= minutes <= 10080 or type(enabled) is not bool:
                    raise ValueError("采集间隔须为 5 至 10080 分钟的整数")
                db.execute("UPDATE jobs SET minutes=?,enabled=?,due=? WHERE key=?",
                           (minutes, enabled, now if enabled else None, key))
            elif action == "hide" and key.startswith("stock:"):
                if job["running"] is not None:
                    raise ValueError("正在采集，请完成后再移出")
                db.execute("UPDATE jobs SET visible=0,enabled=0,queued=NULL,due=NULL WHERE key=?", (key,))
                db.execute("UPDATE rules SET enabled=0,active=0 WHERE job=?", (key,))
            elif action == "rule":
                self._rule(db, job, data)
            elif action == "toggle":
                if type(data.get("enabled")) is not bool or type(data.get("id")) is not int:
                    raise ValueError("规则参数错误")
                if not db.execute("UPDATE rules SET enabled=?,active=0 WHERE id=? AND job=? AND enabled<>?",
                                  (data["enabled"], data["id"], key, data["enabled"])).rowcount:
                    raise ValueError("规则已变化，请刷新")
            elif action == "analyze":
                run = data.get("run")
                if type(run) is not int or not db.execute("""UPDATE runs SET ai_state='queued',ai_error=NULL
                        WHERE job=? AND id=? AND status!='failed' AND ai_state IN ('idle','error')""",
                        (key, run)).rowcount:
                    raise ValueError("该记录无可用数据，或已提交分析")
            else:
                raise ValueError("不支持此操作")
        return key

    @staticmethod
    def _rule(db, job, data):
        op, limit = data.get("op"), data.get("threshold")
        if op not in ("gte", "lte") or not finite(limit):
            raise ValueError("请输入有效阈值")
        row = db.execute("SELECT payload FROM runs WHERE id=?", (job["last_run"],)).fetchone()
        matches = [c for c in cards(json.loads(row[0])) if c["id"] == data.get("metric")] if row else []
        if not matches or not finite(matches[0]["latest"]):
            raise ValueError("最近一次采集没有该指标")
        card = matches[0]
        db.execute("""INSERT INTO rules(job,metric,title,unit,op,threshold) VALUES(?,?,?,?,?,?)
            ON CONFLICT(job,metric,op) DO UPDATE SET threshold=excluded.threshold,
            unit=excluded.unit,title=excluded.title,enabled=1,
            active=CASE WHEN rules.threshold=excluded.threshold AND rules.unit=excluded.unit
                        THEN rules.active ELSE 0 END""",
                   (job["key"], card["id"], card["title"], card["unit"], op, limit))

    def claim(self, now):
        with self.connection(write=True) as db:
            job = db.execute("""SELECT * FROM jobs WHERE visible=1 AND running IS NULL
                AND (queued IS NOT NULL OR (enabled=1 AND due<=?))
                ORDER BY COALESCE(queued,due), rowid LIMIT 1""", (now,)).fetchone()
            if job:
                db.execute("UPDATE jobs SET running=?,queued=NULL WHERE key=?", (now, job["key"]))
                return job["key"]

    def save(self, key, data, summary, auto_ai=False):
        now = int(time.time())
        available = cards(data)
        metrics = {c["id"]: c for c in available if finite(c["latest"]) and c["as_of"]}
        degraded = data["errors"] or len(metrics) != len(available) or any(c["stale"] for c in available)
        status = "failed" if not metrics else ("partial" if degraded else "ok")
        with self.connection(write=True) as db:
            run = db.execute("""INSERT INTO runs(job,ts,status,payload,summary,ai_state)
                VALUES(?,?,?,?,?,?)""", (key, now, status, json.dumps(data, ensure_ascii=False, allow_nan=False),
                                        summary, "queued" if auto_ai and metrics else "idle")).lastrowid
            db.executemany("INSERT INTO samples VALUES(?,?,?,?,?,?)", [
                (run, key, mid, c["latest"], c["as_of"], c["stale"]) for mid, c in metrics.items()])
            for rule in db.execute("SELECT * FROM rules WHERE job=? AND enabled=1", (key,)):
                card = metrics.get(rule["metric"])
                if not card or card["stale"] or card["unit"] != rule["unit"]:
                    continue
                value, limit = card["latest"], rule["threshold"]
                hit = value >= limit if rule["op"] == "gte" else value <= limit
                if hit != rule["active"]:
                    db.execute("UPDATE rules SET active=? WHERE id=?", (hit, rule["id"]))
                    db.execute("INSERT INTO events(rule,run,value,threshold,active) VALUES(?,?,?,?,?)",
                               (rule["id"], run, value, limit, hit))
            db.execute("""UPDATE jobs SET running=NULL,last_run=?,
                due=CASE WHEN enabled=1 THEN ?+minutes*60 END WHERE key=?""", (run, now, key))
        return run, status

    def claim_ai(self):
        with self.connection(write=True) as db:
            row = db.execute("SELECT id FROM runs WHERE ai_state='queued' ORDER BY id LIMIT 1").fetchone()
            if row:
                db.execute("UPDATE runs SET ai_state='running' WHERE id=?", (row[0],))
                return row[0]

    def save_ai(self, run, model, text=None, error=None):
        with self.connection(write=True) as db:
            db.execute("UPDATE runs SET ai_state=?,model=?,analysis=?,ai_error=? WHERE id=?",
                       ("error" if error else "done", model, text, error, run))
