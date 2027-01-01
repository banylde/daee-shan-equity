#!/usr/bin/env python3
"""下次换仓日不得落在周末或沪深法定休市日。不访问网络，不改名单。"""
import json, os, sys, datetime as dt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import common

def fail(msg):
    print("FAIL", msg)
    sys.exit(1)

def expect(got, want, label):
    if got != want:
        fail(f"{label}: got {got}, want {want}")

# 周末顺延到下一个周一
expect(common.roll_to_ashare_trading_day("2026-12-26").isoformat(), "2026-12-28", "周六应顺延到周一")
expect(common.roll_to_ashare_trading_day("2026-12-27").isoformat(), "2026-12-28", "周日应顺延到周一")
expect(common.is_ashare_trading_day("2026-12-26"), False, "周六不是交易日")
expect(common.is_ashare_trading_day("2026-12-28"), True, "普通周一是交易日")

# 2027 元旦：上交所 1月1日（周五）至1月3日休市，1月4日开市
expect(common.is_ashare_trading_day("2027-01-01"), False, "2027-01-01 元旦休市")
expect(common.is_ashare_trading_day("2027-01-02"), False, "2027-01-02 周六休市")
expect(common.is_ashare_trading_day("2027-01-03"), False, "2027-01-03 周日休市")
expect(common.is_ashare_trading_day("2027-01-04"), True, "2027-01-04 开市")
expect(common.roll_to_ashare_trading_day("2027-01-01").isoformat(), "2027-01-04", "元旦休市应顺延到1月4日")
expect(common.roll_to_ashare_trading_day("2027-01-02").isoformat(), "2027-01-04", "元旦周六应顺延到1月4日")
expect(common.roll_to_ashare_trading_day("2027-01-03").isoformat(), "2027-01-04", "元旦周日应顺延到1月4日")

# 生成逻辑：调仓日后的下一个周五，休市则顺延
expect(common.next_weekly_rebalance("2026-12-18").isoformat(), "2026-12-25", "普通周五仍为下一周五")
expect(common.next_weekly_rebalance("2026-12-25").isoformat(), "2027-01-04", "2026-12-25 的下次换仓日应为 2027-01-04")
expect(common.next_weekly_rebalance(dt.date(2026, 12, 25)).isoformat(), "2027-01-04", "date 输入同样顺延")

# 春节长假：2027-02-05 至 02-13 休市，下一交易日 02-15
expect(common.next_weekly_rebalance("2027-01-29").isoformat(), "2027-02-15", "春节休市周五应顺延到节后首个交易日")

# 已写入的休市日只改正日期
stale = {"next_rebalance": "2027-01-01", "codes": ["603605"], "rebalance_date": "2026-12-25"}
if not common.align_next_rebalance(stale):
    fail("休市日 next_rebalance 应被校正")
expect(stale["next_rebalance"], "2027-01-04", "校正后的下次换仓日")
expect(stale["codes"], ["603605"], "校正日期不得改名单")
ok = {"next_rebalance": "2027-01-04"}
if common.align_next_rebalance(ok):
    fail("已是交易日时不应改写")

# 仓库内展示与落盘字段一致，且当前值是交易日
def load(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return json.load(f)

official = load("data/official.json")
latest = load("data/latest.json")
shown = ((latest.get("portfolio") or {}).get("official") or {}).get("next_rebalance")
if official.get("next_rebalance") != shown:
    fail(f"official.json 与 latest.json 的 next_rebalance 不一致: {official.get('next_rebalance')} {shown}")
if not common.is_ashare_trading_day(official.get("next_rebalance")):
    fail(f"已写入的 next_rebalance 落在非交易日: {official.get('next_rebalance')}")
expect(official.get("next_rebalance"), "2027-01-04", "当前正式名单下次换仓日")
expect(official.get("rebalance_date"), "2026-12-25", "本次只校正下次换仓日，不改调仓日")
expect(official.get("codes"), ["603605", "06049", "06862", "03998", "601528"], "本次不得改正式名单")

src = open(os.path.join(ROOT, "scripts", "build.py"), encoding="utf-8").read()
if "next_weekly_rebalance" not in src or "align_next_rebalance" not in src:
    fail("build.py 未接入交易日顺延")
html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
if "P.official.next_rebalance" not in html:
    fail("页面未展示 next_rebalance")

print("ok", official.get("next_rebalance"), shown)
