"""命令行上大教务同步，直接运行 python -m assistant.shu_cli。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from getpass import getpass

from assistant.paths import ROOT
from assistant.shu import ScheduleError, make_schedule
from assistant.shu_auth import LoginRequired, ShuSession
from assistant.shu_client import ShuClient
from assistant.store import Store


def main(argv=None):
    parser = argparse.ArgumentParser(description="上大教务只读同步。校外请先连接学校 aTrust VPN，校内网可直连。")
    commands = parser.add_subparsers(dest="action", required=True)
    sync = commands.add_parser("sync", help="同步课表和考试")
    sync.add_argument("--year", default="", help="学年起始年份")
    sync.add_argument("--term", default="", help="教务页面学期代码")
    sync.add_argument("--exams-only", action="store_true", help="只更新考试")
    sync.add_argument("--first", help="确认课表首周周一 YYYY-MM-DD")
    sync.add_argument("--weeks", type=int, help="确认课表学期周数")
    sync.add_argument("--no-login", action="store_true", help="只复用会话，过期时直接返回")
    sync.add_argument("--remember", action="store_true", help="确认使用 Windows DPAPI 保存新会话")
    commands.add_parser("clear", help="清除已保存的教务会话")
    args = parser.parse_args(argv)
    if args.action == "sync" and ((args.first is None) != (args.weeks is None) or
                                  (args.exams_only and args.first is not None)):
        parser.error("--first 和 --weeks 必须一起提供，且仅用于同步课表。")
    session = ShuSession(ROOT / "shu_session.json")
    client = ShuClient(session)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            def run(fn, *args, **kwargs):
                return pool.submit(fn, *args, **kwargs).result()

            if args.action == "clear":
                run(session.clear)
                print("已清除教务会话。")
                return 0
            def fetch():
                return run(client.sync, args.year, args.term, exams_only=args.exams_only)

            for remaining in (2, 1, 0):
                try:
                    result = fetch()
                except LoginRequired:
                    if args.no_login or not remaining or not session.can_login:
                        raise
                    challenge = run(session.login, getpass("上大学号 / 工号（不回显）："),
                                    getpass("统一认证密码："), remember=args.remember)
                    if challenge:
                        labels = {"wecom": "企业微信", "sms": "短信"}
                        print("可用验证方式：" + " / ".join(f"{k}（{labels[k]}）" for k in challenge.methods))
                        method = input("请输入要发送的方式：").strip().lower()
                        run(session.send_code, method)
                        run(session.verify_code, getpass("验证码："))
                else:
                    break
            schedule = make_schedule(result.lessons, args.first, args.weeks) if result.lessons and args.first else None
            if result.exams is not None or schedule is not None:
                store = Store(str(ROOT / "store.json"))
                if result.exams is not None:
                    store.set_shu_exams(result.exam_term or result.term, result.exams)
                    print(f"考试已更新 · {len(result.exams)} 场")
                if schedule is not None:
                    store.update_shu_term(args.first, schedule)
                    print("教务课表已保存。")
            if result.lessons == []:
                print("所查学期暂无课表，可手动换个学期。")
            elif result.lessons and schedule is None:
                print(f"读取到 {len(result.lessons)} 个上课时段。核对校历后提供 --first 和 --weeks 即可保存。")
            for warning in result.warnings:
                print(warning)
            return int(bool(result.warnings))
    except ScheduleError as exc:
        print(str(exc))
    except (KeyboardInterrupt, EOFError):
        print("已取消教务同步。")
    except (OSError, RuntimeError):
        print("读写失败，请检查数据目录和 Windows 加密设置。")
    except Exception:
        print("教务同步未完成，请稍后再试。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
