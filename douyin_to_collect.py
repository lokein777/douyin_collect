# =================================================================
# 脚本名称: 抖音点赞列表 → 默认收藏夹 批量迁移工具
# 版本: V1.0
# 依赖: pip install DrissionPage
# 用法: python douyin_to_collect.py
# =================================================================

import sqlite3
import json
import time
import random
import os
import re
import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

# ===================== 配置区（按需修改） =====================

DB_PATH      = 'douyin_likes_v5.db'   # 采集脚本生成的数据库
USER_DATA    = os.path.join(os.path.expanduser("~"), "Desktop", "test", "user_data")
DONE_FILE    = 'done_ids.txt'         # 断点续传：已成功的ID存这里
FAILED_FILE  = 'failed_ids.txt'       # 彻底失败的ID存这里

COLLECT_API  = "https://www.douyin.com/aweme/v1/web/aweme/collect/"

DELAY_BASE   = 0.5    # 每条请求基础间隔（秒）
DELAY_JITTER = 0.3    # 均匀随机抖动幅度（秒）
POISSON_MEAN = 0.26   # 指数分布额外等待均值（秒），形成“泊松雨滴”节奏
BATCH_SIZE   = 50     # 每多少条小憩一次
BATCH_REST   = (8, 15)  # 小憩时间范围（秒）

# 触发频率限制时的错误码 → 自动延长等待
RATE_LIMIT_CODES = {2154, 4000, 2101}
RATE_LIMIT_REST  = 60  # 触发限流后等待（秒）

BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 8765
BRIDGE_QUEUE_FILE = "bridge_queue.jsonl"
BRIDGE_RESULT_FILE = "bridge_results.jsonl"
VIDEO_ID_RE = re.compile(r"^\d{8,32}$")

# =============================================================



def next_delay_seconds():
    """生成单次收藏后的等待时间：基础等待 + 均匀抖动 + 指数分布额外等待。"""
    return DELAY_BASE + random.uniform(0, DELAY_JITTER) + random.expovariate(1 / POISSON_MEAN)


def normalize_video_ids(video_ids):
    """校验、去重并保持前端勾选顺序，只接受纯数字 aweme/video id。"""
    seen = set()
    normalized = []
    for raw in video_ids or []:
        vid = str(raw).strip()
        if not VIDEO_ID_RE.fullmatch(vid) or vid in seen:
            continue
        seen.add(vid)
        normalized.append(vid)
    return normalized


def append_jsonl(path, payload):
    record = dict(payload)
    record.setdefault('ts', datetime.now(timezone.utc).isoformat())
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(record, ensure_ascii=False) + '\n')


def build_bridge_plan(video_ids):
    """
    本地全栈桥接层的调度核心：
    - Python 负责校验、去重、过滤 done_ids、生成随机节奏和落盘；
    - 浏览器 userscript 负责在抖音页面上下文执行 fetch，保留 Cookie/签名能力。
    """
    done_ids = load_done_ids(DONE_FILE)
    accepted = [vid for vid in normalize_video_ids(video_ids) if vid not in done_ids]
    delays = [round(next_delay_seconds() * 1000) for _ in accepted]
    batch_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    append_jsonl(BRIDGE_QUEUE_FILE, {
        'event': 'batch_created',
        'batch_id': batch_id,
        'count': len(accepted),
        'video_ids': accepted,
        'delays_ms': delays,
    })
    return {'batch_id': batch_id, 'video_ids': accepted, 'delays_ms': delays, 'skipped_done': len(normalize_video_ids(video_ids)) - len(accepted)}


def record_bridge_result(payload):
    """接收前端实际收藏结果，写入 done/failed，与 Python 主脚本共享断点文件。"""
    video_id = str(payload.get('video_id', '')).strip()
    if not VIDEO_ID_RE.fullmatch(video_id):
        raise ValueError('invalid video_id')

    status = payload.get('status')
    code = payload.get('status_code')
    ok = status == 'success' or code in (0, 3, '0', '3')

    append_jsonl(BRIDGE_RESULT_FILE, payload)
    target_file = DONE_FILE if ok else FAILED_FILE
    with open(target_file, 'a', encoding='utf-8') as f:
        f.write(video_id + '\n')
    return {'ok': True, 'saved_to': target_file}


class CollectBridgeHandler(BaseHTTPRequestHandler):
    server_version = 'DouyinCollectBridge/1.0'

    def log_message(self, fmt, *args):
        print(f"[bridge] {self.address_string()} - " + fmt % args)

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Access-Control-Allow-Origin', 'https://www.douyin.com')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Vary', 'Origin')
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._send_json(204, {})

    def do_GET(self):
        path = urlparse(self.path).path
        if path == '/health':
            self._send_json(200, {'ok': True, 'service': 'douyin_collect_bridge'})
        else:
            self._send_json(404, {'ok': False, 'error': 'not found'})

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get('Content-Length', '0') or 0)
        try:
            payload = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
            if path == '/api/batch':
                self._send_json(200, {'ok': True, **build_bridge_plan(payload.get('video_ids', []))})
            elif path == '/api/result':
                self._send_json(200, record_bridge_result(payload))
            else:
                self._send_json(404, {'ok': False, 'error': 'not found'})
        except Exception as exc:
            self._send_json(400, {'ok': False, 'error': str(exc)})


def run_bridge_server(host=BRIDGE_HOST, port=BRIDGE_PORT):
    """启动给 douyin_batch_v0.5.js 调用的本地 Python 后端。"""
    server = ThreadingHTTPServer((host, port), CollectBridgeHandler)
    print("\n" + "★" * 55)
    print(f"  🌉 Douyin Collect Bridge 已启动: http://{host}:{port}")
    print("  前端 userscript 会把勾选 ID 发到这里，Python 负责队列/节奏/结果落盘。")
    print("  收藏请求仍由抖音页面内 fetch 执行，以保留 Cookie 和签名上下文。")
    print("★" * 55 + "\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[Ctrl+C] Bridge 已停止")
    finally:
        server.server_close()

def init_browser():
    from DrissionPage import ChromiumPage, ChromiumOptions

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

                # 随机间隔：基础等待 + 均匀抖动 + 指数分布额外等待
                # 指数分布对应泊松过程的到达间隔，比固定 sleep 更接近自然操作节奏。
                delay = next_delay_seconds()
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
    parser = argparse.ArgumentParser(description='抖音批量收藏：CLI 迁移工具 / 本地全栈 Bridge 后端')
    parser.add_argument('--server', action='store_true', help='启动给 douyin_batch_v0.5.js 调用的本地 HTTP 后端')
    parser.add_argument('--host', default=BRIDGE_HOST, help='Bridge 监听地址，默认 127.0.0.1')
    parser.add_argument('--port', type=int, default=BRIDGE_PORT, help='Bridge 监听端口，默认 8765')
    args = parser.parse_args()

    if args.server:
        run_bridge_server(args.host, args.port)
    else:
        main()
