#!/usr/bin/env python3
"""每周：抓财务、分红、估值历史（东方财富数据中心），写 data/fin.json。只保存原始披露数字与简单派生，不做打分。
自动候选之外，一并抓 config.manual_pool 里尚未自动通过的例外，供日度/周度打分使用。不把它们写回 candidates。"""
import re, statistics as st
from common import *

def f(x):
    return None if x is None else float(x)

def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None

def sd(xs):
    xs = [x for x in xs if x is not None]
    return st.pstdev(xs) if len(xs) >= 3 else None


def fscore(cur, prev, keys):
    """Piotroski F-score（简化，用主要指标年报字段）。keys: roa,cfo_ps,eps,lev,cr,shares,gm,ato。返回(得分,有效项数)"""
    g = lambda d, k: None if d is None or d.get(keys[k]) is None else float(d[keys[k]])
    tests = [
        (g(cur, "roa"), lambda a: a > 0),
        (g(cur, "cfo_ps"), lambda a: a > 0),
        ((g(cur, "roa"), g(prev, "roa")), lambda a: a[0] > a[1]),
        ((g(cur, "cfo_ps"), g(cur, "eps")), lambda a: a[0] > a[1]),
        ((g(cur, "lev"), g(prev, "lev")), lambda a: a[0] <= a[1]),
        ((g(cur, "cr"), g(prev, "cr")), lambda a: a[0] > a[1]),
        ((g(cur, "shares"), g(prev, "shares")), lambda a: a[0] <= a[1] * 1.001),
        ((g(cur, "gm"), g(prev, "gm")), lambda a: a[0] > a[1]),
        ((g(cur, "ato"), g(prev, "ato")), lambda a: a[0] > a[1]),
    ]
    sc = n = 0
    for v, fn in tests:
        if v is None or (isinstance(v, tuple) and None in v): continue
        n += 1; sc += 1 if fn(v) else 0
    return sc, n

def a_stock(code, mkt, typ):
    sec = f'{code}.{mkt.upper()}'
    flt = f'(SECUCODE="{sec}")(REPORT_TYPE="年报")'
    mi = em("RPT_F10_FINANCE_MAINFINADATA", flt, size=6, sort="REPORT_DATE")
    latest = em("RPT_F10_FINANCE_MAINFINADATA", f'(SECUCODE="{sec}")', cols="REPORT_DATE_NAME", size=1, sort="REPORT_DATE")
    r = {"currency": "CNY", "fin_period": mi[0]["REPORT_DATE"][:10] if mi else None,
         "latest_period": latest[0]["REPORT_DATE_NAME"] if latest else None}
    yrs = [m["REPORT_DATE"][:4] for m in mi]
    r["years"] = yrs
    r["eps"] = {m["REPORT_DATE"][:4]: f(m["EPSJB"]) for m in mi}
    r["np"] = {m["REPORT_DATE"][:4]: f(m["PARENTNETPROFIT"]) for m in mi}
    r["rev"] = {m["REPORT_DATE"][:4]: f(m.get("TOTALOPERATEREVE")) for m in mi}
    r["np_kf"] = {m["REPORT_DATE"][:4]: f(m.get("KCFJCXSYJLR")) for m in mi}
    r["roe"] = [f(m.get("ROEKCJQ")) if m.get("ROEKCJQ") is not None else f(m.get("ROEJQ")) for m in mi[:5]]
    r["roic"] = [f(m.get("ROIC")) for m in mi[:5]]
    r["gm"] = [f(m.get("XSMLL")) for m in mi[:5]]
    r["shares"] = f(mi[0]["TOTAL_SHARE"]) if mi else None
    r["ocf_ni_y"] = [(f(m["MGJYXJJE"]) / f(m["EPSJB"])) if m.get("MGJYXJJE") is not None and m.get("EPSJB") else None for m in mi[:3]]
    if mi:
        m = mi[0]
        r.update(npl=f(m.get("NONPERLOAN")), provision=f(m.get("BLDKBBL")), cet1=f(m.get("HXYJBCZL")),
                 solvency=f(m.get("SOLVENCY_AR")), ev=f(m.get("NHJZ_CURRENT_AMT")), nbv_rate=f(m.get("NBV_RATE")))
        if typ == "general" and len(mi) >= 2:
            r["fscore"], r["fscore_n"] = fscore(mi[0], mi[1], {"roa": "ZZCJLL", "cfo_ps": "MGJYXJJE", "eps": "EPSJB", "lev": "ZCFZL", "cr": "LD", "shares": "TOTAL_SHARE", "gm": "XSMLL", "ato": "TOAZZL"})
    # 分红
    dv = em("RPT_SHAREBONUS_DET", f'(SECURITY_CODE="{code}")', size=60, sort="REPORT_DATE")
    ev, byyear = [], {}
    for d in dv:
        if d.get("ASSIGN_PROGRESS") != "实施分配" or not d.get("PRETAX_BONUS_RMB"):
            continue
        amt = f(d["PRETAX_BONUS_RMB"]) / 10
        ev.append({"ex": (d.get("EX_DIVIDEND_DATE") or "")[:10], "amt": amt, "special": False, "plan": d.get("IMPL_PLAN_PROFILE")})
        y = d["REPORT_DATE"][:4]; byyear[y] = byyear.get(y, 0) + amt
    r["div_events"], r["dps"] = ev, byyear
    if typ == "general":
        cf = em("RPT_F10_FINANCE_GCASHFLOW", flt, cols="REPORT_DATE,NETCASH_OPERATE,CONSTRUCT_LONG_ASSET", size=3, sort="REPORT_DATE")
        inc = em("RPT_F10_FINANCE_GINCOME", flt, cols="REPORT_DATE,TOTAL_PROFIT,FE_INTEREST_EXPENSE", size=1, sort="REPORT_DATE")
        bal = em("RPT_F10_FINANCE_GBALANCE", flt, cols="REPORT_DATE,SHORT_LOAN,LONG_LOAN,BOND_PAYABLE,NONCURRENT_LIAB_1YEAR,MONETARYFUNDS,TOTAL_PARENT_EQUITY,TOTAL_EQUITY,GOODWILL", size=4, sort="REPORT_DATE")
        r["fcf3"] = sum(f(c["NETCASH_OPERATE"] or 0) - f(c["CONSTRUCT_LONG_ASSET"] or 0) for c in cf) if len(cf) == 3 else None
        div3 = [byyear.get(y) for y in yrs[:3]]
        r["div3"] = sum(x * r["shares"] for x in div3 if x) if len(yrs) >= 3 and r["shares"] else None
        def nde(b):
            debt = sum(f(b.get(k) or 0) for k in ("SHORT_LOAN", "LONG_LOAN", "BOND_PAYABLE", "NONCURRENT_LIAB_1YEAR"))
            eq = f(b.get("TOTAL_EQUITY") or 0)
            return (debt - f(b.get("MONETARYFUNDS") or 0)) / eq * 100 if eq else None
        r["nde"] = nde(bal[0]) if bal else None
        r["nde_3y_ago"] = nde(bal[3]) if len(bal) >= 4 else None
        r["goodwill_eq"] = (f(bal[0].get("GOODWILL") or 0) / f(bal[0]["TOTAL_PARENT_EQUITY"]) * 100) if bal and bal[0].get("TOTAL_PARENT_EQUITY") else None
        if inc and inc[0].get("FE_INTEREST_EXPENSE"):
            ie = f(inc[0]["FE_INTEREST_EXPENSE"])
            r["int_cover"] = (f(inc[0]["TOTAL_PROFIT"]) + ie) / ie if ie > 0 else None
    pl = em("RPT_CSDC_LIST", f'(SECURITY_CODE="{code}")', cols="TRADE_DATE,PLEDGE_RATIO", size=1, sort="TRADE_DATE")
    r["pledge"] = f(pl[0]["PLEDGE_RATIO"]) if pl else None
    # 5年估值历史（日度，取每5个交易日采样）
    vh = em("RPT_VALUEANALYSIS_DET", f'(SECURITY_CODE="{code}")', cols="TRADE_DATE,PE_TTM,PB_MRQ", size=1250, sort="TRADE_DATE")
    r["pe_hist"] = [f(v["PE_TTM"]) for v in vh[::5] if v.get("PE_TTM") is not None]
    r["pb_hist"] = [f(v["PB_MRQ"]) for v in vh[::5] if v.get("PB_MRQ") is not None]
    r["hist_note"] = "日度(5日采样)"
    return r

def items(report, sec, date):
    rows = em(report, f'(SECUCODE="{sec}")(DATE_TYPE_CODE="001")(REPORT_DATE=\'{date}\')', cols="STD_ITEM_NAME,AMOUNT", size=300)
    return {x["STD_ITEM_NAME"]: f(x["AMOUNT"]) for x in rows if x.get("AMOUNT") is not None}

def hk_val_hist(code, allq, k):
    if not k: return [], []
    try:
        d = json.loads(get(f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=hk{code},day,,,1300,", tries=2))["data"]["hk" + code]
        kl = d.get("day") or d.get("qfqday") or []
    except Exception:
        return [], []
    q = sorted([(dt.datetime.strptime(x["REPORT_DATE"][:10], "%Y-%m-%d") + dt.timedelta(days=90), f(x.get("EPS_TTM")), f(x.get("BPS")))
                for x in allq if x.get("REPORT_DATE")], key=lambda t: t[0])
    pe, pb = [], []
    for row in kl[::5]:
        day = dt.datetime.strptime(row[0], "%Y-%m-%d"); c = float(row[2])
        cur = [t for t in q if t[0] <= day]
        if not cur: continue
        _, e, b = cur[-1]
        if e and e > 0: pe.append(c / (e * k))
        if b and b > 0: pb.append(c / (b * k))
    return pe, pb

def hk_stock(code, typ, fx):
    sec = f"{code}.HK"
    mi = em("RPT_HKF10_FN_MAININDICATOR", f'(SECUCODE="{sec}")(DATE_TYPE_CODE="001")', size=6, sort="REPORT_DATE")
    allq = em("RPT_HKF10_FN_MAININDICATOR", f'(SECUCODE="{sec}")', cols="REPORT_DATE,REPORT_TYPE,PE_TTM,PB_TTM,EPS_TTM,BPS,CURRENCY", size=22, sort="REPORT_DATE")
    cur = (mi[0].get("CURRENCY") if mi else None) or "HKD"
    k = 1.0 if cur == "HKD" else (1 / fx["HKDCNY"] if cur in ("CNY", "RMB") else (fx["USDHKD"] if cur == "USD" else None))
    r = {"currency": cur, "to_hkd": k, "fin_period": mi[0]["REPORT_DATE"][:10] if mi else None,
         "latest_period": allq[0]["REPORT_TYPE"] if allq else None}
    yrs = [m["REPORT_DATE"][:4] for m in mi]
    r["years"] = yrs
    r["eps"] = {m["REPORT_DATE"][:4]: f(m["BASIC_EPS"]) for m in mi}
    r["np"] = {m["REPORT_DATE"][:4]: f(m["HOLDER_PROFIT"]) for m in mi}
    r["rev"] = {m["REPORT_DATE"][:4]: f(m.get("OPERATE_INCOME")) for m in mi}
    r["np_kf"] = r["np"]  # 港股无扣非口径，用归母净利润代替
    r["roe"] = [f(m.get("ROE_AVG")) for m in mi[:5]]
    r["roic"] = [f(m.get("ROIC_YEARLY")) for m in mi[:5]]
    r["gm"] = [f(m.get("GROSS_PROFIT_RATIO")) for m in mi[:5]]
    r["shares"] = f(mi[0].get("ISSUED_COMMON_SHARES")) if mi else None
    if typ == "general" and len(mi) >= 2:
        for m in mi[:2]: m["_ato"] = (f(m["OPERATE_INCOME"]) / f(m["TOTAL_ASSETS"])) if m.get("OPERATE_INCOME") and m.get("TOTAL_ASSETS") else None
        r["fscore"], r["fscore_n"] = fscore(mi[0], mi[1], {"roa": "ROA", "cfo_ps": "PER_NETCASH_OPERATE", "eps": "BASIC_EPS", "lev": "DEBT_ASSET_RATIO", "cr": "CURRENT_RATIO", "shares": "ISSUED_COMMON_SHARES", "gm": "GROSS_PROFIT_RATIO", "ato": "_ato"})
    r["ocf_ni_y"] = [(f(m["PER_NETCASH_OPERATE"]) / f(m["BASIC_EPS"])) if m.get("PER_NETCASH_OPERATE") is not None and m.get("BASIC_EPS") else None for m in mi[:3]]
    if allq:
        r["eps_ttm"], r["bps"] = f(allq[0].get("EPS_TTM")), f(allq[0].get("BPS"))
    # 估值历史：东财港股PE_TTM/PB_TTM历史列为当前值重复（不可用），改为 日K收盘(不复权) ÷ 当时可得的EPS_TTM/BPS
    # 报告期+90天视为可得；财报币种按当前汇率折港币（近似）；5日采样；不足8点则build记为不确定
    r["pe_hist"], r["pb_hist"] = hk_val_hist(code, allq, k)
    r["hist_note"] = "日K收盘÷当期EPS_TTM/BPS(5日采样,报告期+90天可得,现汇率折算)"
    dv = em("RPT_HKF10_MAIN_DIVBASIC", f'(SECUCODE="{sec}")', cols="YEAR,REPORT_TYPE,EX_DIVIDEND_DATE,PLAN_EXPLAIN", size=40, sort="NOTICE_DATE")
    ev, byyear = [], {}
    for d in dv:
        p = d.get("PLAN_EXPLAIN") or ""
        m = re.search(r"相当于港币([\d.]+)", p) or re.search(r"每股派港币([\d.]+)", p)
        if not m or "取消" in p:
            continue
        amt = float(m.group(1)); spec = "特别" in (d.get("REPORT_TYPE") or "") + p
        ev.append({"ex": (d.get("EX_DIVIDEND_DATE") or "").replace("/", "-")[:10], "amt": amt, "special": spec, "plan": p})
        if not spec:
            y = d["YEAR"]; byyear[y] = byyear.get(y, 0) + amt
    r["div_events"], r["dps"] = ev, byyear  # 港币
    if typ == "general" and len(yrs) >= 3:
        fcf = div = 0; ok = True
        for y in yrs[:3]:
            c = items("RPT_HKF10_FN_CASHFLOW_PC", sec, mi[yrs.index(y)]["REPORT_DATE"][:10])
            if "经营业务现金净额" not in c: ok = False; break
            fcf += c["经营业务现金净额"] - c.get("购建固定资产", 0) - c.get("购建无形资产及其他资产", 0)
            div += c.get("已付股息(融资)", 0)
            if y == yrs[0]:
                ie = c.get("加:利息支出")
                r["int_cover"] = (c.get("除税前溢利(业务利润)", 0) + ie) / ie if ie else None
        r["fcf3"], r["div3"] = (fcf, div) if ok else (None, None)
        def nde(date):
            b = items("RPT_HKF10_FN_BALANCE_PC", sec, date)
            eq = b.get("总权益")
            if not eq: return None, None
            debt = sum(b.get(x, 0) for x in ("短期贷款", "长期贷款", "应付票据(非流动)", "可转换票据及债券"))
            return (debt - b.get("现金及等价物", 0) - b.get("短期存款", 0)) / eq * 100, b.get("商誉", 0) / b.get("股东权益", eq) * 100
        r["nde"], r["goodwill_eq"] = nde(mi[0]["REPORT_DATE"][:10])
        if len(mi) >= 4:
            r["nde_3y_ago"] = nde(mi[3]["REPORT_DATE"][:10])[0]
    return r

def fx_rates():
    out = {}
    for s in ("HKDCNY", "USDHKD"):
        t = get(f"https://qt.gtimg.cn/q=fx{s}", "gbk")
        out[s] = float(t.split("~")[3])
    return out

def finalize_fin(old_doc, rows, fx, fx_err, bond, bond_err, now_str, timed_out):
    """部分失败时保留已取到的数字，但不得把旧财务的更新日期写成今天。
    返回 (payload, stale)。stale 为真时调用方必须以非零状态退出。"""
    old_doc = old_doc or {}
    old_stocks = old_doc.get("stocks") or {}
    failed, stocks = [], {}
    fresh_n = 0
    for code, rec, err, fresh in rows:
        if fresh and rec is not None:
            rec = dict(rec)
            rec.pop("stale", None)
            rec.pop("stale_reason", None)
            rec["fetched_at"] = now_str
            stocks[code] = rec
            fresh_n += 1
            continue
        failed.append(code)
        kept = rec if rec is not None else old_stocks.get(code)
        if kept is None:
            continue
        kept = dict(kept)
        kept["stale"] = True
        kept["stale_reason"] = err or "本次未取到，沿用上次财务"
        stocks[code] = kept
    all_fresh = bool(rows) and fresh_n == len(rows) and not timed_out and not failed
    if fx_err or not fx:
        fx = old_doc.get("fx")
    if bond_err or not bond:
        bond = old_doc.get("cn10y")
    reasons = []
    if timed_out:
        reasons.append("财务抓取超过总时限，未完成的标的沿用上次披露，没有把旧日期写成今天")
    if failed:
        show = "、".join(failed[:12])
        extra = f" 等{len(failed)}只" if len(failed) > 12 else ""
        reasons.append(f"财务未更新：{show}{extra}")
    if fx_err:
        reasons.append("汇率未更新，沿用上次")
    if bond_err:
        reasons.append("10年国债收益率未更新，沿用上次日期")
    # 只要有一块没取到，更新日期就停在上次完整成功，避免用旧财报冒充新日期。
    complete = all_fresh and not fx_err and not bond_err and bool(fx) and bool(bond)
    stale = not complete
    payload = {
        "updated_at": now_str if complete else old_doc.get("updated_at"),
        "refresh_attempt_at": now_str,
        "fin_stale": stale,
        "fin_stale_reason": "；".join(reasons),
        "fx": fx,
        "cn10y": bond,
        "failed": failed,
        "stocks": stocks,
    }
    return payload, stale

def main():
    cfg = load("config.json")
    old_doc = load("data/fin.json", {}) or {}
    old = old_doc.get("stocks") or {}
    fx, fx_err = old_doc.get("fx"), None
    try:
        fx = fx_rates()
    except Exception as e:
        fx_err = str(e)
        print("汇率失败", e, file=sys.stderr)
    pool = list(load("data/candidates.json")["candidates"])
    seen = {p["code"] for p in pool}
    for rec in annotate_pool_exceptions(cfg, seen):
        if not rec.get("pool_exception") or rec["code"] in seen or not rec.get("mkt"):
            continue
        pool.append({"code": rec["code"], "name": rec.get("name"), "mkt": rec["mkt"], "type": rec.get("type") or "general"})
        seen.add(rec["code"])
    def one(p):
        code, mkt, name, typ = p["code"], p["mkt"], p["name"], p["type"]
        token = http_deadline.set(time.monotonic() + 60)
        try:
            return code, (hk_stock(code, typ, fx) if mkt == "hk" else a_stock(code, mkt, typ)), None, True
        except Exception as e:
            print(f"{code} {name} 失败: {e}", file=sys.stderr)
            return code, old.get(code), str(e), False
        finally:
            http_deadline.reset(token)
    seen_n = {"n": 0}
    lock = threading.Lock()
    def one_counted(p):
        row = one(p)
        with lock:
            seen_n["n"] += 1
            n = seen_n["n"]
        if n % 40 == 0 or not row[3]:
            print(f"进度 {n}/{len(pool)} {p['code']} {'ok' if row[3] else 'fail'}", file=sys.stderr, flush=True)
        return row
    mapped, timed_out = bounded_map(one_counted, pool, timeout=25 * 60, workers=8)
    rows = []
    for p, item in zip(pool, mapped):
        if isinstance(item, tuple):
            rows.append(item)
        else:
            err = "财务请求超时，沿用上次披露" if old.get(p["code"]) else "财务请求超时且无历史"
            if isinstance(item, Exception):
                err = str(item)
            rows.append((p["code"], old.get(p["code"]), err, False))
    bond, bond_err = None, None
    try:
        got = em("RPTA_WEB_TREASURYYIELD", "", cols="SOLAR_DATE,EMM00166466", size=1, sort="SOLAR_DATE")
        if got:
            bond = {"date": got[0]["SOLAR_DATE"][:10], "yield": got[0]["EMM00166466"]}
        else:
            bond_err = "国债收益率空结果"
    except Exception as e:
        bond_err = str(e)
        print("国债收益率失败", e, file=sys.stderr)
    now_str = now_bj().strftime("%Y-%m-%d %H:%M")
    payload, stale = finalize_fin(old_doc, rows, fx, fx_err, bond, bond_err, now_str, timed_out)
    save("data/fin.json", payload)
    print("ok", len(rows), "failed", payload["failed"], "stale", stale, "updated_at", payload["updated_at"])
    if stale:
        print(payload["fin_stale_reason"], file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
