import json, os, sys, time, datetime as dt, urllib.request, urllib.parse, urllib.error
import socket, threading, contextvars, queue
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"}
BJ = dt.timezone(dt.timedelta(hours=8))
EM = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
# 单次请求的墙钟上限。urlopen 的 timeout 会被慢速滴流重置，所以另外用线程 join 封死总时长。
HTTP_TIMEOUT = 20
# 调用方即使传入 tries=6 也不能超过这一次。HTTP 501 等确定性错误一次就停。
HTTP_MAX_TRIES = 3
http_deadline = contextvars.ContextVar("http_deadline", default=None)

def _retryable(exc):
    """限次重试只留给超时、断连和 5xx。501 与其他 4xx 重试也不会好，直接换备用源。"""
    if isinstance(exc, urllib.error.HTTPError):
        code = int(exc.code or 0)
        if code in (408, 429):
            return True
        if 500 <= code <= 599 and code != 501:
            return True
        return False
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, (socket.timeout, ConnectionError)):
        return True
    if isinstance(exc, urllib.error.URLError):
        return True
    return False

def _once(url, timeout):
    req = urllib.request.Request(url, headers=UA)
    box = {}
    def run():
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                box["v"] = r.read()
        except Exception as e:
            box["e"] = e
    th = threading.Thread(target=run, daemon=True)
    th.start()
    grace = min(1.0, max(0.2, float(timeout)))
    th.join(float(timeout) + grace)
    if th.is_alive():
        raise TimeoutError(f"超过{timeout}s未完成: {url}")
    if "e" in box:
        raise box["e"]
    if "v" not in box:
        raise TimeoutError(f"空响应: {url}")
    return box["v"]

def get(url, enc="utf-8", tries=3, timeout=None):
    tries = max(1, min(int(tries), HTTP_MAX_TRIES))
    timeout = HTTP_TIMEOUT if timeout is None else float(timeout)
    dl = http_deadline.get()
    err = None
    for i in range(tries):
        remain = None if dl is None else dl - time.monotonic()
        if remain is not None and remain <= 0:
            raise TimeoutError("单次抓取已超过时限") from err
        this = timeout if remain is None else min(timeout, max(1.0, remain))
        try:
            return _once(url, this).decode(enc, "ignore")
        except Exception as e:
            err = e
            if (not _retryable(e)) or i + 1 >= tries:
                break
            time.sleep(min(0.5 * (i + 1), 1.5))
    raise err

def bounded_map(fn, items, timeout, workers=8):
    """在 timeout 秒内收集 fn(item)。到点就返回，未完成的位置是 None。
    工作线程从创建起就是 daemon：单请求还有自己的硬超时，进程不必等它们把作业拖满墙钟。"""
    items = list(items)
    if not items:
        return [], False
    work = queue.Queue()
    for i, it in enumerate(items):
        work.put((i, it))
    slots = [None] * len(items)
    def worker():
        while True:
            try:
                i, it = work.get_nowait()
            except queue.Empty:
                return
            try:
                val = fn(it)
            except Exception as e:
                val = e
            slots[i] = (True, val)
    threads = []
    for _ in range(min(workers, len(items))):
        t = threading.Thread(target=worker, daemon=True)
        t.start()
        threads.append(t)
    deadline = time.monotonic() + float(timeout)
    for t in threads:
        remain = deadline - time.monotonic()
        if remain <= 0:
            break
        t.join(remain)
    timed = any(t.is_alive() for t in threads)
    return [None if slot is None else slot[1] for slot in slots], timed

def em(report, filt, cols="ALL", size=50, sort=None, order=-1):
    q = {"reportName": report, "columns": cols, "filter": filt, "pageSize": size, "pageNumber": 1}
    if sort: q.update(sortColumns=sort, sortTypes=order)
    d = json.loads(get(EM + "?" + urllib.parse.urlencode(q)))
    return ((d.get("result") or {}).get("data")) or []

def now_bj():
    return dt.datetime.now(BJ)

# 沪深A股休市日（不含周末；周末一律休市）。日期来自上交所年度休市安排：
# 2026：上证公告〔2025〕45号；2027：上证函〔2026〕4229号。深交所同期安排一致。
# 调休上班的周末仍休市，不把周末改成交易日。
ASHARE_CLOSED = frozenset({
    # 2026 元旦、春节、清明、劳动节、端午、中秋、国庆的工作日休市
    "2026-01-01", "2026-01-02",
    "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20", "2026-02-23",
    "2026-04-06",
    "2026-05-01", "2026-05-04", "2026-05-05",
    "2026-06-19",
    "2026-09-25",
    "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07",
    # 2027 元旦、春节、清明、劳动节、端午、中秋、国庆的工作日休市
    "2027-01-01",
    "2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10", "2027-02-11", "2027-02-12",
    "2027-04-05",
    "2027-05-03", "2027-05-04", "2027-05-05",
    "2027-06-09",
    "2027-09-15",
    "2027-10-01", "2027-10-04", "2027-10-05", "2027-10-06", "2027-10-07",
})

def as_date(d):
    if isinstance(d, dt.datetime):
        return d.date()
    if isinstance(d, dt.date):
        return d
    return dt.date.fromisoformat(str(d)[:10])

def is_ashare_trading_day(d):
    """A股交易日：周一至周五，且不在已公布的法定休市日。"""
    day = as_date(d)
    return day.weekday() < 5 and day.isoformat() not in ASHARE_CLOSED

def roll_to_ashare_trading_day(d):
    """若日期落在周末或法定休市日，顺延至下一个A股交易日。"""
    day = as_date(d)
    for _ in range(40):
        if is_ashare_trading_day(day):
            return day
        day += dt.timedelta(days=1)
    raise RuntimeError(f"找不到下一个A股交易日: {d}")

def next_weekly_rebalance(rebalance_date):
    """下次换仓日：调仓日后的下一个周五；若该日休市则顺延至下一个交易日。"""
    day = as_date(rebalance_date)
    nxt = day + dt.timedelta(days=(4 - day.weekday()) % 7 or 7)
    return roll_to_ashare_trading_day(nxt)

def align_next_rebalance(official):
    """已写入的 next_rebalance 若落在休市日，只改正日期，不改名单。返回是否改过。"""
    if not official:
        return False
    raw = official.get("next_rebalance")
    if not raw:
        return False
    rolled = roll_to_ashare_trading_day(raw).isoformat()
    if rolled == raw:
        return False
    official["next_rebalance"] = rolled
    return True

def load(p, default=None):
    p = os.path.join(ROOT, p)
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else default

def save(p, obj):
    with open(os.path.join(ROOT, p), "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=0, separators=(",", ":"))


def manual_pool_entries(cfg):
    """config.manual_pool.entries：鹅哥点名授权进入正式股票池的例外。不放宽 screen 门槛。"""
    block = (cfg or {}).get("manual_pool") or {}
    out = []
    for e in block.get("entries") or []:
        if not isinstance(e, dict):
            continue
        code = str(e.get("code") or "").strip()
        if not code or code.startswith("_"):
            continue
        out.append(e)
    return out


def annotate_pool_exceptions(cfg, auto_codes, live_yield=None):
    """把人工入池名单标成例外或自动通过。

    auto_codes 是本期自动筛选已写入 candidates 的代码（表示股息等门槛已通过）。
    不在其中的名单代码：auto_pass=False、pool_exception=True、yield_gate=未通过，
    即使名单上的收益率数字写错，也不得标成自动通过。
    已在 auto_codes 中的：不再伪装成未达标例外，yield_gate=通过。
    """
    live_yield = live_yield or {}
    auto_codes = {str(c) for c in (auto_codes or [])}
    out = []
    for e in manual_pool_entries(cfg):
        code = str(e["code"]).strip()
        if code in live_yield and live_yield[code] is not None:
            y = float(live_yield[code])
        elif code not in auto_codes and e.get("ttm_yield") is not None:
            y = float(e["ttm_yield"])
        else:
            y = None
        rec = {"code": code, "ttm_yield": None if y is None else round(y, 2)}
        for k in ("name", "mkt", "ind", "ind2", "ind_src", "type", "cyc", "roic",
                  "authorized_on", "authorized_by", "reason", "note"):
            if e.get(k) is not None:
                rec[k] = e[k]
        rec["type"] = rec.get("type") or "general"
        rec["cyc"] = 0 if rec.get("cyc") is None else rec.get("cyc")
        if code in auto_codes:
            rec.update(auto_pass=True, pool_exception=False, yield_gate="通过", label="已过自动筛选")
        else:
            rec.update(auto_pass=False, pool_exception=True, yield_gate="未通过",
                       label=e.get("label") or "授权入池，股息仍未达标")
        out.append(rec)
    return out


def assemble_pool(auto_rows, exc_rows, manual_entries, pool_size):
    """自动入池只取 pool_size 只；人工名单追加在后，不占这 pool_size 个名额，也不因落选被丢掉。

    auto_rows 不应再包含 pool_exception 行。返回 (展示用行, 正式池代码)。
    没有行情行的人工代码仍写入代码列表，下次任务再试。
    """
    manual_codes, seen = [], set()
    for e in manual_entries or []:
        c = str((e or {}).get("code") or "").strip() if isinstance(e, dict) else str(e or "").strip()
        if not c or c.startswith("_") or c in seen:
            continue
        manual_codes.append(c)
        seen.add(c)
    top = [r for r in auto_rows if not r.get("fin_fail")][:pool_size]
    rows = list(top)
    have = {r["code"] for r in rows}
    by_auto = {r["code"]: r for r in auto_rows}
    by_exc = {r["code"]: r for r in exc_rows}
    for c in manual_codes:
        if c in have:
            continue
        src = by_auto.get(c) or by_exc.get(c)
        if src is not None:
            rows.append(src)
            have.add(c)
    codes = [r["code"] for r in rows]
    for c in manual_codes:
        if c not in have:
            codes.append(c)
            have.add(c)
    return rows, codes


def official_exception_block(row):
    """授权入池例外不得因此进入五绝。股息未过门槛时写明未达标。"""
    if not row or not row.get("pool_exception"):
        return None
    if row.get("yield_gate") == "未通过" or not row.get("screen"):
        return "授权入池例外，股息仍未达标，不入五绝"
    return "授权入池例外，不因此进入五绝"
