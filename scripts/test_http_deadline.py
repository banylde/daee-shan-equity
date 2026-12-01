#!/usr/bin/env python3
"""请求超时必须在墙钟内返回并留下输出；观察名单刷新只动报价；301717 不进五绝。不访问外网。"""
import json, os, sys, time, copy, threading, datetime as dt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import common
import fetch_fin
import build

def fail(msg):
    print("FAIL", msg)
    sys.exit(1)

class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

class Handler(BaseHTTPRequestHandler):
    hits = {"hang": 0, "nope": 0}
    def do_GET(self):
        if self.path.startswith("/hang"):
            Handler.hits["hang"] += 1
            time.sleep(30)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"late")
            return
        Handler.hits["nope"] += 1
        self.send_response(501)
        self.end_headers()
    def log_message(self, *args):
        return

def test_hang_writes_output():
    srv = QuietServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    outp = os.path.join(ROOT, "data", ".timeout-test.json")
    t0 = time.monotonic()
    try:
        try:
            common.get(f"http://127.0.0.1:{port}/hang", tries=2, timeout=0.3)
            status = "ok"
        except Exception as e:
            status = "timeout:" + type(e).__name__
        with open(outp, "w", encoding="utf-8") as f:
            json.dump({"status": status, "elapsed": round(time.monotonic() - t0, 3)}, f)
        try:
            common.get(f"http://127.0.0.1:{port}/nope", tries=6, timeout=1)
            fail("501 应当失败")
        except Exception as e:
            if "501" not in str(e):
                fail(f"501 错误没有原样抛出: {e}")
        if Handler.hits["nope"] != 1:
            fail(f"HTTP 501 被重试了 {Handler.hits['nope']} 次")
    finally:
        srv.shutdown()
    elapsed = time.monotonic() - t0
    if elapsed > 3:
        fail(f"挂起的请求把调用拖到了 {elapsed:.2f}s")
    got = json.load(open(outp, encoding="utf-8"))
    if not str(got.get("status", "")).startswith("timeout"):
        fail(f"超时后没有写下失败输出: {got}")
    os.remove(outp)

def test_bounded_map_returns():
    def slow(x):
        time.sleep(3)
        return x
    t0 = time.monotonic()
    out, timed = common.bounded_map(slow, [1, 2], timeout=0.2, workers=2)
    elapsed = time.monotonic() - t0
    marker = os.path.join(ROOT, "data", ".bounded-test.json")
    with open(marker, "w", encoding="utf-8") as f:
        json.dump({"out": [None if v is None else v for v in out], "timed": timed}, f)
    if elapsed > 2:
        fail(f"到点后仍在等挂起任务: {elapsed:.2f}s")
    if not timed or out != [None, None]:
        fail(f"超时后没有按未完成返回: {out} {timed}")
    os.remove(marker)

def test_finalize_keeps_old_date():
    old = {"updated_at": "2026-11-07 10:40", "fx": {"HKDCNY": 0.851},
           "cn10y": {"date": "2026-11-06", "yield": 1.5868},
           "stocks": {"000001": {"eps": {"2025": 1.0}}}}
    rows = [("000001", old["stocks"]["000001"], "超过20s未完成", False)]
    payload, stale = fetch_fin.finalize_fin(old, rows, old["fx"], None, old["cn10y"], None, "2026-12-01 10:20", True)
    if not stale:
        fail("超时沿用旧财务却被当成完整成功")
    if payload["updated_at"] != "2026-11-07 10:40":
        fail(f"旧财务被写成了新日期: {payload['updated_at']}")
    if payload["cn10y"]["date"] != "2026-11-06":
        fail("国债日期被改写")
    kept = payload["stocks"]["000001"]
    if kept.get("eps") != {"2025": 1.0} or not kept.get("stale"):
        fail(f"沿用的旧财务被改掉或没标过期: {kept}")
    if kept.get("fetched_at") == "2026-12-01 10:20":
        fail("没取到的财务标成了今天取数")
    fresh_rows = [("000001", {"eps": {"2025": 1.2}}, None, True)]
    bond_fail, stale2 = fetch_fin.finalize_fin(old, fresh_rows, old["fx"], None, None, "空结果", "2026-12-01 10:20", False)
    if not stale2 or bond_fail["updated_at"] != "2026-11-07 10:40":
        fail("国债没更新时仍把财务日期写成了今天")
    if bond_fail["cn10y"]["date"] != "2026-11-06":
        fail("国债失败时改写了旧日期")
    if bond_fail["stocks"]["000001"].get("fetched_at") != "2026-12-01 10:20":
        fail("真正取到的个股没有留下本次取数时间")
    ok, stale3 = fetch_fin.finalize_fin(old, fresh_rows, {"HKDCNY": 0.9}, None, {"date": "2026-11-30", "yield": 1.584}, None, "2026-12-01 10:20", False)
    if stale3 or ok["updated_at"] != "2026-12-01 10:20" or ok["cn10y"]["date"] != "2026-11-30":
        fail(f"完整成功没有更新日期: {ok['updated_at']} {ok.get('fin_stale')} {ok.get('cn10y')}")

def _scrub(doc):
    doc = copy.deepcopy(doc)
    doc.pop("quote_updated_at", None)
    for bucket in ("items", "transferred"):
        for it in doc.get(bucket) or []:
            it.pop("quote", None)
            mc = (it.get("gates") or {}).get("mcap_ceiling") or {}
            if isinstance(mc, dict):
                mc.pop("value_yi", None)
    return doc

def test_watch_quote_only_and_not_official():
    doc = {
        "updated_at": "2026-11-26 18:14",
        "items": [],
        "transferred": [{
            "code": "301717", "name": "超纯应材", "mkt": "sz",
            "in_formal_pool": True, "in_official": False,
            "status": "已转入正式股票池（授权例外）",
            "status_detail": "授权入池，股息仍未达标，不因此进入五绝正式持仓",
            "label": "授权入池，股息仍未达标", "yield_gate": "未通过",
            "quote": {"price": 247.78, "mcap_cny_yi": 252.35, "pe_ttm": 101.69, "shares": 100, "asof": "2026-11-24"},
            "gates": {
                "mcap_ceiling": {"result": "不再适用", "value_yi": 252.35},
                "ttm_yield": {"result": "未通过", "value_pct": 0},
                "roic_3y": {"result": "通过"},
                "ipo_years": {"result": "未满三年（自动筛选不设此门槛）", "asof": "2026-11-24"},
            },
        }],
    }
    now = dt.datetime(2026, 12, 1, 10, 9, tzinfo=common.BJ)
    live = {"sz301717": {"name": "超纯应材", "price": 282.0, "mcap": 287.21,
                         "time": "20261201100954", "prev_close": 288.0}}
    def quotes_fn(syms):
        return {s: live[s] for s in syms}, []
    def bars_fn(sym):
        return [("2026-11-30", 288.0, 1, None)]
    def val_fn(code):
        return {"TRADE_DATE": "2026-11-30 00:00:00", "PE_TTM": 118.47456361, "PB_MRQ": 11.28331231}
    new = build.refresh_research_watch(doc, now=now, quotes_fn=quotes_fn, bars_fn=bars_fn, val_fn=val_fn)
    if _scrub(doc) != _scrub(new):
        fail("观察名单刷新改动了报价以外的字段")
    it = new["transferred"][0]
    if it["in_official"] or it["yield_gate"] != "未通过" or it["gates"]["ttm_yield"]["result"] != "未通过":
        fail(f"结论被报价刷新放宽: {it['yield_gate']} {it['in_official']}")
    if it["gates"]["mcap_ceiling"]["result"] != "不再适用" or it["gates"]["roic_3y"]["result"] != "通过":
        fail("门控结论被改写")
    if it["gates"]["ipo_years"]["asof"] != "2026-11-24":
        fail("上市年限对照日被改掉")
    q = it["quote"]
    if q["asof"] != "2026-11-30" or q["price"] != 288.0:
        fail(f"收盘前应记最近收盘而不是盘中价: {q}")
    if q["pe_ttm"] != 118.47 or q["pb_mrq"] != 11.28:
        fail(f"PE/PB 没有用估值源: {q}")
    if it["gates"]["mcap_ceiling"]["value_yi"] != q["mcap_cny_yi"]:
        fail("市值数字没有跟着报价走")
    official = json.load(open(os.path.join(ROOT, "data/official.json"), encoding="utf-8"))
    if "301717" in (official.get("codes") or []) or any(x.get("code") == "301717" for x in official.get("items") or []):
        fail("301717 进入了五绝正式名单")
    # 刷新函数不写 official，失败的行情也不许把代码塞进五绝
    missed = build.apply_watch_quotes(doc, {"301717": {"error": "超时"}}, "2026-12-01 10:20")
    if missed["transferred"][0]["quote"]["price"] != 247.78:
        fail("行情失败时改写了旧报价")
    if "沿用上次报价" not in missed["transferred"][0]["quote"].get("refresh_error", ""):
        fail("行情失败没有留下原因")
    if missed["transferred"][0]["in_official"]:
        fail("失败刷新把观察标的写进了五绝标记")

def test_retry_cap_in_source():
    if common.HTTP_MAX_TRIES > 3:
        fail("重试上限超过 3 次")
    for rel in ("scripts/build.py", "scripts/fetch_fin.py"):
        src = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        if "tries=6" in src:
            fail(f"{rel} 仍对单次请求重试 6 次")
    if "timeout-minutes: 60" in open(os.path.join(ROOT, ".github/workflows/weekly.yml"), encoding="utf-8").read():
        fail("周度作业仍是会在写盘前被 60 分钟取消的上限")

if __name__ == "__main__":
    test_hang_writes_output()
    test_bounded_map_returns()
    test_finalize_keeps_old_date()
    test_watch_quote_only_and_not_official()
    test_retry_cap_in_source()
    print("ok")
