# =================================================================
# 脚本名称: 抖音点赞列表 → 默认收藏夹 批量迁移工具
# 版本: V1.0
# 依赖: pip install DrissionPage
# 用法: python douyin_to_collect.py
# =================================================================

from DrissionPage import ChromiumPage, ChromiumOptions
import sqlite3
import json
import time
import random
import os

# ===================== 配置区（按需修改） =====================

DB_PATH      = 'douyin_likes_v5.db'   # 采集脚本生成的数据库
USER_DATA    = os.path.join(os.path.expanduser("~"), "Desktop", "test", "user_data")
DONE_FILE    = 'done_ids.txt'         # 断点续传：已成功的ID存这里
FAILED_FILE  = 'failed_ids.txt'       # 彻底失败的ID存这里

COLLECT_API  = "https://www.douyin.com/aweme/v1/web/aweme/collect/"

DELAY_BASE   = 0.5    # 每条请求基础间隔（秒）
DELAY_JITTER = 0.35   # 随机抖动幅度（±秒），模拟人工节奏
BATCH_SIZE   = 50     # 每多少条小憩一次
BATCH_REST   = (8, 15)  # 小憩时间范围（秒）

# 触发频率限制时的错误码 → 自动延长等待
RATE_LIMIT_CODES = {2154, 4000, 2101}
RATE_LIMIT_REST  = 60  # 触发限流后等待（秒）

# =============================================================


def init_browser():
    co = ChromiumOptions()
    co.set_user_data_path(USER_DATA)
    page = ChromiumPage(co)
    page.get("https://www.douyin.com")
    return page


def load_video_ids(db_path):
    """从数据库读取所有视频ID，按发布时间正序（从最早的开始收藏）"""
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute("SELECT video_id, title FROM likes ORDER BY pub_time ASC")
    rows = cursor.fetchall()
    conn.close()
    return rows


def load_done_ids(done_file):
    """读取断点续传文件，返回已成功的ID集合"""
    if not os.path.exists(done_file):
        return set()
    with open(done_file, 'r', encoding='utf-8') as f:
        return set(line.strip() for line in f if line.strip())


def collect_video(page, video_id):
    """
    核心函数：在浏览器上下文执行 fetch，自动携带 Cookie 和签名。
    返回 (status_code, raw_result)
    """
    js = f"""
    (async function() {{
        let body = new URLSearchParams({{
            'action':     '1',
            'aweme_id':   '{video_id}',
            'aweme_type': '0'
        }});
        try {{
            let resp = await fetch('{COLLECT_API}', {{
                method:      'POST',
                credentials: 'include',
                headers:     {{'Content-Type': 'application/x-www-form-urlencoded'}},
                body:        body.toString()
            }});
            let data = await resp.json();
            return JSON.stringify(data);
        }} catch(e) {{
            return JSON.stringify({{'error': e.message, 'status_code': -999}});
        }}
    }})()
    """
    raw = page.run_js(js)
    try:
        result = json.loads(raw)
        return result.get('status_code', -1), result
    except Exception:
        return -1, {'error': f'JSON解析失败: {raw}'}


def main():
    print("\n" + "★" * 55)
    print("  🚀 抖音点赞 → 收藏 批量迁移工具 V1.0")
    print("★" * 55)

    # ----- 1. 初始化 -----
    page = init_browser()
    input("\n👉 请在浏览器中完成登录，进入主页后按【回车】开始...\n")

    # ----- 2. 读取数据 -----
    all_videos = load_video_ids(DB_PATH)
    done_ids   = load_done_ids(DONE_FILE)
    remaining  = [(vid, title) for vid, title in all_videos if vid not in done_ids]

    print(f"数据库总计: {len(all_videos)} 条")
    print(f"已完成(跳过): {len(done_ids)} 条")
    print(f"本次待处理: {len(remaining)} 条\n")

    if not remaining:
        print("✅ 没有需要处理的视频，已全部完成！")
        page.quit()
        return

    # ----- 3. 主循环 -----
    success_count = 0
    fail_count    = 0

    with open(DONE_FILE, 'a', encoding='utf-8') as done_f, \
         open(FAILED_FILE, 'a', encoding='utf-8') as fail_f:

        try:
            for i, (video_id, title) in enumerate(remaining):
                display_title = (title or '无标题')[:28]
                pos = f"[{i+1:>5}/{len(remaining)}]"

                code, result = collect_video(page, video_id)

                if code == 0:
                    # ✅ 成功
                    success_count += 1
                    done_f.write(video_id + '\n')
                    done_f.flush()
                    print(f"{pos} ✅ {display_title}")

                elif code in RATE_LIMIT_CODES:
                    # ⚠️ 触发限流
                    fail_count += 1
                    fail_f.write(video_id + '\n')
                    fail_f.flush()
                    print(f"{pos} ⚠️  限流 code={code}，暂停 {RATE_LIMIT_REST}s... | {display_title}")
                    time.sleep(RATE_LIMIT_REST)

                elif code == 3:
                    # ℹ️ 已经收藏过了（collects_flag 情况），视为成功
                    success_count += 1
                    done_f.write(video_id + '\n')
                    done_f.flush()
                    print(f"{pos} ℹ️  已存在(跳过) | {display_title}")

                else:
                    # ❌ 其他失败
                    fail_count += 1
                    fail_f.write(video_id + '\n')
                    fail_f.flush()
                    print(f"{pos} ❌ code={code} | {display_title}")
                    print(f"          响应: {result}")

                # 随机间隔，模拟人工节奏
                delay = max(0.2, DELAY_BASE + random.uniform(-0.15, DELAY_JITTER))
                time.sleep(delay)

                # 每 BATCH_SIZE 条小憩
                if (i + 1) % BATCH_SIZE == 0:
                    rest = random.randint(*BATCH_REST)
                    pct  = (i + 1) / len(remaining) * 100
                    print(f"\n📊 进度 {i+1}/{len(remaining)} ({pct:.1f}%) "
                          f"| ✅{success_count} ❌{fail_count} "
                          f"| 小憩 {rest}s...\n")
                    time.sleep(rest)

        except KeyboardInterrupt:
            print(f"\n[Ctrl+C] 安全退出，进度已保存至 {DONE_FILE}")

    # ----- 4. 收尾 -----
    page.quit()

    print("\n" + "=" * 55)
    print(f"  ✅ 成功: {success_count} 条")
    print(f"  ❌ 失败: {fail_count} 条（详见 {FAILED_FILE}）")
    print(f"  💾 断点: 已写入 {DONE_FILE}，下次运行自动跳过")
    print("=" * 55)

    if fail_count > 0:
        print(f"\n💡 提示: 失败的 {fail_count} 条可能是视频已删除或下架。")
        print(f"   重新运行脚本时会自动跳过已成功的，可直接再跑一次。")


if __name__ == "__main__":
    main()
