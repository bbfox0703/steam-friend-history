import os
import sys
import time
from datetime import datetime, timedelta
from utils.db import (
    get_achievements_by_date,
    get_playtime_by_date,
    get_all_dates,
    insert_or_update_achievement,
    insert_or_update_playtime,
    get_appids_from_playtime_trend,
    get_appids_from_achievement_trend,
    get_connection
)
from utils.steam_api import fetch_recent_games, fetch_achievement_summary

LOG_DIR = "./logs"
LOG_FILE = os.path.join(LOG_DIR, "achievement_trend.log")

def log(msg):
    timestamp = time.strftime('%Y-%m-%d %H:%M:%S')
    full_msg = f"[{timestamp}] {msg}"
    print(full_msg)
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(full_msg + "\n")

def find_nearest_available_day(table: str, before_day: str) -> str | None:
    conn = get_connection()
    c = conn.cursor()

    check_day = datetime.strptime(before_day, "%Y-%m-%d")
    while True:
        day_str = check_day.strftime("%Y-%m-%d")
        c.execute(f'SELECT COUNT(*) FROM {table} WHERE date = ?', (day_str,))
        count = c.fetchone()[0]
        if count > 0:
            conn.close()
            return day_str
        check_day -= timedelta(days=1)
        if check_day.year < 2000:
            conn.close()
            return None  # 保險：找不到任何資料

def update_trends():
    today = datetime.today().strftime('%Y-%m-%d')

    # 🛡️ 先確認抓得到資料。抓不到（非公開、key 失效）就整次不寫入，避免沿用舊值蓋住問題
    try:
        recent_games = fetch_recent_games()
    except Exception as e:
        log(f"❌ update_trends(): 無法取得近期遊玩資料，本次不寫入：{e}")
        return False

    yesterday = (datetime.today() - timedelta(days=1)).strftime('%Y-%m-%d')

    log(f"📈 更新成就與遊玩時間趨勢 - {today}")

    # 成就資料
    try:
        nearest_day_achievements = find_nearest_available_day('achievement_trend', yesterday)
        if nearest_day_achievements:
            yesterday_achievements = get_achievements_by_date(nearest_day_achievements) or {}
            log(f"📅 update_trends(): 成就資料使用最近的 {nearest_day_achievements}")
        else:
            yesterday_achievements = {}
            log(f"⚠️ update_trends(): 沒有任何成就歷史資料，視為空集合")
    except Exception as e:
        yesterday_achievements = {}
        log(f"⚠️ update_trends(): 成就資料讀取錯誤: {e}，使用空集合")

    # 遊玩時間資料
    try:
        nearest_day_playtimes = find_nearest_available_day('playtime_trend', yesterday)
        if nearest_day_playtimes:
            yesterday_playtimes = get_playtime_by_date(nearest_day_playtimes) or {}
            log(f"📅 update_trends(): 遊玩時間資料使用最近的 {nearest_day_playtimes}")
        else:
            yesterday_playtimes = {}
            log(f"⚠️ update_trends(): 沒有任何遊玩時間歷史資料，視為空集合")
    except Exception as e:
        yesterday_playtimes = {}
        log(f"⚠️ update_trends(): 遊玩時間資料讀取錯誤: {e}，使用空集合")

    # 抓今天 Steam 資料
    log(f"🎮 update_trends(): 抓到最近遊玩 {len(recent_games)} 款遊戲")

    achievements_today = {}
    playtimes_today = {}
    failed = []

    # 上次已知值：今天稍早寫過的優先，其次是最近一天
    known_achievements = {**yesterday_achievements, **get_achievements_by_date(today)}
    known_playtimes = {**yesterday_playtimes, **get_playtime_by_date(today)}

    for idx, game in enumerate(recent_games):
        appid = game['appid']
        playtime = game.get('playtime_forever', 0)

        # 🛡️ 累計時數不會減少；變少代表時數被隱藏或資料異常，保留舊值
        known_playtime = known_playtimes.get(str(appid)) or 0
        if playtime < known_playtime:
            log(f"⚠️ update_trends(): AppID {appid} 時數異常（{known_playtime} → {playtime}），保留舊值")
            playtime = known_playtime

        try:
            achievement_summary = fetch_achievement_summary(appid)
            if achievement_summary:
                achievements_today[str(appid)] = achievement_summary.get('unlocked', 0)
            elif not known_achievements.get(str(appid)):
                achievements_today[str(appid)] = 0  # 遊戲沒有成就
            else:
                log(f"⚠️ update_trends(): AppID {appid} 原有成就但這次回傳空清單，保留舊值")

        except Exception as e:
            # 🛡️ 不寫 0：留給下方沿用舊值；沒有舊值的新遊戲則等下次成功再寫入
            failed.append(str(appid))
            log(f"⚠️ update_trends(): AppID {appid} 抓成就失敗，保留舊值: {e}")

        playtimes_today[str(appid)] = playtime

        if idx % 3 == 0:
            time.sleep(3)

    log(f"🎯 update_trends(): 成就 {len(achievements_today)} 筆，遊玩時間 {len(playtimes_today)} 筆")

    # 新出現 AppID（資料庫從未出現過）
    existing_achievement_appids = set(get_appids_from_achievement_trend())
    existing_playtime_appids = set(get_appids_from_playtime_trend())

    new_achievement_apps = set(achievements_today.keys()) - existing_achievement_appids
    new_playtime_apps = set(playtimes_today.keys()) - existing_playtime_appids

    if new_achievement_apps:
        log(f"➕ update_trends(): 新成就AppID: {', '.join(map(str, new_achievement_apps))}")
    if new_playtime_apps:
        log(f"➕ update_trends(): 新遊玩時間AppID: {', '.join(map(str, new_playtime_apps))}")

    all_dates = get_all_dates()
    if not all_dates:
        all_dates = [yesterday]
        log(f"📅 update_trends(): 資料庫無歷史日期，初始化為昨日 {yesterday}")

    for appid in known_playtimes:
        if appid not in playtimes_today:
            playtimes_today[appid] = known_playtimes[appid]

    log(f"🔄 update_trends(): 對歷史日期回填: {', '.join(all_dates)}")

    # ✅ 用今天的值補過去日期（避免補 0）
    for date in all_dates:
        for appid in new_playtime_apps:
            value = playtimes_today.get(appid, 0)
            insert_or_update_playtime(date, appid, value)

    # ✅ 回填新成就 AppID 的所有歷史日期，
    #    以今天的累計值作為基準避免 chart 跳動
    for date in all_dates:
        for appid in new_achievement_apps:
            value = achievements_today.get(appid, 0)
            insert_or_update_achievement(date, appid, value)

    # 🔁 這次沒有抓到的，沿用上次已知值（不可用昨天的值蓋掉今天稍早已更新的值）
    for appid in known_achievements:
        if appid not in achievements_today:
            achievements_today[appid] = known_achievements[appid]
            log(f"🔁 AppID {appid} 本次沒有資料，使用上次已知成就值 {known_achievements[appid]}")

    # ✅ 正式寫入今天成就
    for appid, value in achievements_today.items():
        current = get_achievements_by_date(today).get(str(appid), None)

        if current is None:
            insert_or_update_achievement(today, appid, value)
        else:
            if value != current:
                insert_or_update_achievement(today, appid, value)
            else:
                log(f"🛑 update_trends(): AppID {appid} 成就數未變 ({value})，跳過更新")

    # ✅ 寫入今天的遊玩時間
    for appid, value in playtimes_today.items():
        insert_or_update_playtime(today, appid, value)

    if failed:
        log(f"⚠️ update_trends(): {len(failed)}/{len(recent_games)} 款成就抓取失敗: {', '.join(failed)}")
    log("✅ update_trends(): 今日資料更新完成")
    return True

if __name__ == "__main__":
    sys.exit(0 if update_trends() else 1)
