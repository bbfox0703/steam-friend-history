# utils/repair_achievement_gap.py
"""
修正抓取中斷期間的成就趨勢（achievement_trend）。

中斷期間的成就數是沿用舊值，實際解鎖的成就會全部算在恢復那天。
這裡用每個成就的解鎖時間，反推中斷期間每天結束時的成就數：
    當日成就數 = 目前已解鎖數 - 當日結束後才解鎖的數量

只處理「中斷前一天」與「恢復那天」成就數不同的遊戲，修正值限制在這兩個值之間。
遊玩時間沒有每日明細，無法修正。

用法（預設只試算，加 --apply 才寫入；寫入前請先備份 database/steam_data.db）：
    python3 -m utils.repair_achievement_gap 2026-11-25 2026-11-28
    python3 -m utils.repair_achievement_gap 2026-11-25 2026-11-28 --apply
"""
import argparse
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from utils.db import get_achievements_by_date, get_connection
from utils.steam_api import fetch_achievements

TZ = ZoneInfo("Asia/Taipei")


def count_at_end_of_day(achievements, date):
    """date（YYYY-MM-DD）結束時的已解鎖數；沒有解鎖時間的成就視為早已解鎖。"""
    day_end = (datetime.strptime(date, "%Y-%m-%d") + timedelta(days=1)).replace(tzinfo=TZ).timestamp()
    unlocked = [a for a in achievements if a.get("achieved") == 1]
    return len(unlocked) - sum(1 for a in unlocked if a.get("unlocktime", 0) >= day_end)


def plan_repairs(start, end):
    """回傳 ([(date, appid, 舊值, 新值)], [抓取失敗的 appid])"""
    first = datetime.strptime(start, "%Y-%m-%d")
    last = datetime.strptime(end, "%Y-%m-%d")
    if last < first:
        raise ValueError("結束日期早於開始日期")

    dates = [(first + timedelta(days=i)).strftime("%Y-%m-%d") for i in range((last - first).days + 1)]
    before = get_achievements_by_date((first - timedelta(days=1)).strftime("%Y-%m-%d"))
    after = get_achievements_by_date((last + timedelta(days=1)).strftime("%Y-%m-%d"))
    if not before or not after:
        raise ValueError("中斷前一天或恢復那天沒有資料，無法判斷")

    current = {d: get_achievements_by_date(d) for d in dates}
    changes, failed = [], []
    for appid in sorted(before.keys() & after.keys(), key=int):
        low, high = before[appid] or 0, after[appid] or 0
        if high <= low:
            continue
        try:
            achievements = fetch_achievements(appid)
        except Exception as e:
            print(f"❌ AppID {appid} 抓取失敗，不修正: {e}")
            failed.append(appid)
            continue
        for d in dates:
            old = current[d].get(appid)
            if old is None:
                continue  # 該日沒有紀錄，不新增
            new = min(max(count_at_end_of_day(achievements, d), low), high)
            if new != old:
                changes.append((d, appid, old, new))
    return changes, failed


def apply_repairs(changes):
    """單一交易寫入；只改仍是舊值的資料列，有任何一筆不符就全部不寫。"""
    conn = get_connection()
    try:
        with conn:
            for d, appid, old, new in changes:
                cur = conn.execute(
                    "UPDATE achievement_trend SET achievements = ? WHERE date = ? AND appid = ? AND achievements = ?",
                    (new, d, appid, old))
                if cur.rowcount != 1:
                    raise RuntimeError(f"{d} AppID {appid} 的值已被改動，取消全部寫入")
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="修正抓取中斷期間的成就趨勢")
    parser.add_argument("start", help="中斷第一天 YYYY-MM-DD")
    parser.add_argument("end", help="中斷最後一天 YYYY-MM-DD")
    parser.add_argument("--apply", action="store_true", help="實際寫入（預設只試算）")
    args = parser.parse_args()

    changes, failed = plan_repairs(args.start, args.end)
    for d, appid, old, new in changes:
        print(f"CHANGE {d} AppID {appid}: {old} -> {new}")
    print(f"RESULT 共 {len(changes)} 筆需修正，{len(failed)} 款抓取失敗")

    if args.apply and changes:
        apply_repairs(changes)
        print("✅ 已寫入")
    elif changes:
        print("ℹ️ 僅試算，未寫入（加上 --apply 才會寫入）")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
