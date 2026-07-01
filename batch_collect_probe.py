# =================================================================
# 脚本名称: 抖音收藏接口 批量参数 探测脚本
# 用途: 测试 aweme/collect/ 是否像 collects/video/move/ 一样支持
#       一次传多个 video_id（item_ids / aweme_ids 等命名猜测）
#
# 设计原则:
#   1. 这是诊断工具，不是生产迁移脚本（生产脚本见 douyin_to_collect.py）
#   2. 每个候选格式只消耗 3 个全新的、互不重复的 video_id
#   3. 不只看 status_code，而是反查 collects/list 确认真实落库情况
#   4. 成功命中的ID会写入 done_ids.txt，避免主脚本重复处理
# =================================================================

from DrissionPage import ChromiumPage, ChromiumOptions
import sqlite3
import json
import time
import random
import os

# ===================== 配置区 =====================

DB_PATH    = 'douyin_likes_v5.db'
DONE_FILE  = 'done_ids.txt'              # 与主脚本共用，避免重复处理
PROBE_LOG  = 'batch_probe_results.json'  # 本次探测的完整原始记录
USER_DATA  = os.path.join(os.path.expanduser("~"), "Desktop", "test", "user_data")

COLLECT_API = "https://www.douyin.com/aweme/v1/web/aweme/collect/"
LIST_API    = "https://www.douyin.com/aweme/v1/web/collects/list/"

N_PER_TEST  = 3   # 每个候选格式测试几个全新ID

PROBE_ENABLED = False  # 默认屏蔽：诊断脚本会真实消耗收藏动作，需要人工改 True 才能运行。

# ===================================================


def init_browser():
    co = ChromiumOptions()
    co.set_user_data_path(USER_DATA)
    page = ChromiumPage(co)
    page.get("https://www.douyin.com")
    return page


def load_fresh_pool(n_needed):
    """读取尚未处理过的video_id（排除已在 done_ids.txt 里的）"""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT video_id FROM likes ORDER BY pub_time ASC")
    all_ids = [r[0] for r in cursor.fetchall()]
    conn.close()

    done = set()
    if os.path.exists(DONE_FILE):
        with open(DONE_FILE, encoding='utf-8') as f:
            done = set(line.strip() for line in f if line.strip())

    pool = [v for v in all_ids if v not in done]
    if len(pool) < n_needed:
        raise RuntimeError(
            f"剩余可用ID只有 {len(pool)} 个，不够测试所需的 {n_needed} 个。"
            f"请先确认 {DB_PATH} 里有足够未处理的点赞记录。"
        )
    return pool[:n_needed]


def _build_js(body_js_expr, content_type='application/x-www-form-urlencoded'):
    """
    用纯字符串拼接生成JS代码，避免f-string里大量花括号转义出错。
    body_js_expr 必须是一段合法的JS表达式（例如一个JS字符串字面量）。
    """
    return (
        "(async function() {\n"
        "    let resp = await fetch('" + COLLECT_API + "', {\n"
        "        method: 'POST', credentials: 'include',\n"
        "        headers: {'Content-Type':'" + content_type + "'},\n"
        "        body: " + body_js_expr + "\n"
        "    });\n"
        "    let txt = await resp.text();\n"
        "    return JSON.stringify({httpStatus: resp.status, raw: txt});\n"
        "})()\n"
    )


# ============ 候选请求格式（每个返回: 描述, JS代码） ============

def candidate_repeated_aweme_id(ids):
    body = "action=1&aweme_type=0&" + "&".join(f"aweme_id={v}" for v in ids)
    desc = "重复字段：aweme_id=A&aweme_id=B&aweme_id=C"
    return desc, _build_js("'" + body + "'")


def candidate_aweme_ids_csv(ids):
    body = "action=1&aweme_type=0&aweme_ids=" + ",".join(ids)
    desc = "复数字段：aweme_ids=A,B,C（逗号分隔）"
    return desc, _build_js("'" + body + "'")


def candidate_aweme_ids_repeated(ids):
    body = "action=1&aweme_type=0&" + "&".join(f"aweme_ids={v}" for v in ids)
    desc = "复数字段重复：aweme_ids=A&aweme_ids=B&aweme_ids=C"
    return desc, _build_js("'" + body + "'")


def candidate_item_ids_like_move(ids):
    """模仿 collects/video/move/ 的命名习惯：item_ids + item_type"""
    body = "action=1&item_type=0&" + "&".join(f"item_ids={v}" for v in ids)
    desc = "模仿move命名：item_ids=A&item_ids=B（重复，照搬move接口字段名）"
    return desc, _build_js("'" + body + "'")


def candidate_json_array(ids):
    """少数接口走 JSON 而非表单编码，这里测一下aweme_id作为数组"""
    ids_json = json.dumps(ids)  # -> '["123", "456", "789"]'
    body_js = '`{"action":1,"aweme_type":0,"aweme_id":' + ids_json + '}`'
    desc = "JSON数组：Content-Type=application/json，aweme_id为数组"
    return desc, _build_js(body_js, content_type='application/json')


CANDIDATES = [
    candidate_repeated_aweme_id,
    candidate_aweme_ids_csv,
    candidate_aweme_ids_repeated,
    candidate_item_ids_like_move,
    candidate_json_array,
]


# ============ 验证：反查收藏列表，确认ID是否真的进去了 ============

def verify_in_collect_list(page, target_ids, count=50):
    """
    拉取收藏列表前N条原始文本，用字符串包含检查target_ids是否出现。
    用字符串搜索而非解析具体字段，规避未知的响应schema。
    假设：刚收藏的视频会出现在列表靠前位置（按收藏时间倒序是常见默认排序）。
    """
    js = (
        "(async function() {\n"
        "    let url = '" + LIST_API +
        "?device_platform=webapp&aid=6383&cursor=0&count=" + str(count) + "';\n"
        "    let resp = await fetch(url, {credentials:'include'});\n"
        "    let txt = await resp.text();\n"
        "    return txt;\n"
        "})()\n"
    )
    raw_text = page.run_js(js)
    return {vid: (vid in raw_text) for vid in target_ids}


# ============ 主流程 ============

def main():
    if not PROBE_ENABLED:
        raise SystemExit('Batch collect probe · PY 已默认屏蔽；如确需诊断，请人工将 PROBE_ENABLED 改为 True。')

    print("=" * 60)
    print("  🔬 抖音收藏接口 批量参数 探测脚本")
    print("  目的：测试 aweme/collect/ 是否支持一次性传多个ID")
    print(f"  每个候选格式消耗 {N_PER_TEST} 个全新ID，互不重复")
    print("=" * 60)

    page = init_browser()
    input("\n登录完成、进入抖音主页后按回车开始探测...\n")

    needed = N_PER_TEST * len(CANDIDATES)
    pool = load_fresh_pool(needed)
    print(f"已抽取 {len(pool)} 个全新ID用于本次探测\n")

    all_results = []

    for i, builder in enumerate(CANDIDATES):
        batch_ids = pool[i * N_PER_TEST: (i + 1) * N_PER_TEST]
        desc, js_code = builder(batch_ids)

        print(f"\n--- 候选 {i+1}/{len(CANDIDATES)}: {desc} ---")
        print(f"测试ID: {batch_ids}")

        raw = page.run_js(js_code)
        try:
            parsed = json.loads(raw)
            print(f"HTTP状态: {parsed.get('httpStatus')}")
            print(f"原始响应: {parsed.get('raw')}")
        except Exception as e:
            print(f"⚠️ 解析异常: {e} | 原始返回: {raw}")
            parsed = {'raw': raw}

        time.sleep(2)  # 给服务器一点处理时间再去验证

        verify = verify_in_collect_list(page, batch_ids)
        hit_count = sum(verify.values())
        print(f"验证结果: {verify}")
        print(f"命中 {hit_count}/{len(batch_ids)} 个ID进入了收藏列表")

        if hit_count == len(batch_ids):
            print("✅✅✅ 这个格式真的支持批量！全部命中！")
        elif hit_count == 1:
            print("⚠️ 只命中1个，大概率服务器只认识其中一个参数，不支持批量")
        elif hit_count == 0:
            print("❌ 全部未命中，这个格式被服务器拒绝或忽略")
        else:
            print(f"⚠️ 部分命中 {hit_count}/{len(batch_ids)}，行为不确定，需人工复核")

        # 把已确认成功的ID写入done_ids.txt，避免主脚本重复处理
        if hit_count > 0:
            with open(DONE_FILE, 'a', encoding='utf-8') as done_f:
                for vid, ok in verify.items():
                    if ok:
                        done_f.write(vid + '\n')

        all_results.append({
            'candidate': desc,
            'test_ids': batch_ids,
            'response': parsed,
            'verify': verify,
            'hit_count': hit_count
        })

        time.sleep(3 + random.uniform(0, 2))  # 候选之间也要有间隔

    with open(PROBE_LOG, 'w', encoding='utf-8') as f:
        json.dump(all_results, f, ensure_ascii=False, indent=2)

    print("\n" + "=" * 60)
    print("  探测完成，汇总：")
    for r in all_results:
        if r['hit_count'] == len(r['test_ids']):
            status = "✅ 支持批量"
        elif r['hit_count'] == 0:
            status = "❌ 不支持"
        else:
            status = f"⚠️ 部分命中({r['hit_count']})"
        print(f"  {status} | {r['candidate']}")
    print(f"\n  完整日志已保存到 {PROBE_LOG}")
    print("=" * 60)

    page.quit()


if __name__ == "__main__":
    main()
