# -*- coding: utf-8 -*-
"""巡检 CLI：python -m assistant.watch [--once] [--full] [--interval N] [--quiet]

headless 模式：不依赖 GUI，打印每轮事件，供测试与手动触发。
"""
import argparse
import logging
import sys
import time
from xuexitong_mcp.storage import read_private
from xuexitong_mcp.tasks import issue

# 兼容从仓库根直接运行（python -m assistant.watch）
from assistant.paths import ROOT  # noqa: E402

from assistant.notify import Notifier          # noqa: E402
from assistant.snapshot import task_view
from assistant.store import Store              # noqa: E402
from assistant.watcher import Watcher          # noqa: E402
from xuexitong_mcp.client import ChaoxingClient  # noqa: E402


def load_settings() -> dict:
    return read_private(ROOT / "settings.json")


def fmt_evt(e: dict) -> str:
    star = {"high": "‼", "medium": "·", "low": " "}[e.get("priority", "low")]
    return f"{star} [{e.get('tag')}] {e.get('course')} | {e.get('title')}"


def main() -> int:
    ap = argparse.ArgumentParser(description="学习通巡检（headless）")
    ap.add_argument("--once", action="store_true", help="只跑一轮")
    ap.add_argument("--full", action="store_true", help="全量基线扫")
    ap.add_argument("--interval", type=int, default=30, help="循环间隔分钟")
    ap.add_argument("--quiet", action="store_true", help="不弹 Toast")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")

    settings = load_settings()
    if args.quiet:
        settings["toast_enabled"] = False
    client = ChaoxingClient()
    # 凭据缺失先说人话：登录页 HTML 撞 JSON 解析的报错没人看得懂
    try:
        phone, pwd = client._load_credentials()
    except Exception:
        phone = pwd = None
    if not phone or not pwd:
        print("尚未配置学习通账号。请在 Windows 终端运行 xxt configure，"
              "或设置 CHAOXING_PHONE 和 CHAOXING_PASSWORD 环境变量。")
        return 2
    store = Store(str(ROOT / "store.json"))
    notifier = Notifier(settings)
    w = Watcher(client, store)

    def on_events(events):
        if not args.quiet:
            notifier.notify_events(events)
        for e in events:
            print(fmt_evt(e), flush=True)

    w.on_events = on_events

    while True:
        print(f"— 巡检开始（{'全量' if args.full else '常规'}）", flush=True)
        try:
            events = w.scan_once(full=args.full)
        except Exception:
            store.set_deadlines([], [issue("同步")])
            print("— 巡检失败，已保留上次的待办，请稍后重试。", file=sys.stderr)
            events = []
        print(f"— 本轮事件 {len(events)} 条；last_scan={store.last_scan}", flush=True)
        board = task_view(store)
        print(f"— 已读取待办 {board['total']} 项，24 小时内 {board['urgent']} 项")
        if board["warning"]:
            print(board["warning"], file=sys.stderr)
        store.save()
        if args.once:
            return 0 if board["complete"] else 4
        time.sleep(max(5, args.interval) * 60)


if __name__ == "__main__":
    raise SystemExit(main())
