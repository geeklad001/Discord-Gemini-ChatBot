"""Offline CLI to inspect, export, and mark applied_externally for Wiki pending submissions."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config import init_runtime_env  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="匯出與管理 DiscordGeminiBot Wiki 待審提案清單")
    parser.add_argument("--profile", default="", help="實例設定檔（如 community 對應 .env.community）")
    parser.add_argument("--env", default="", help="指定 .env 檔案路徑")
    parser.add_argument(
        "--status",
        default="pending",
        choices=("pending", "approved", "rejected", "applied_externally", "all"),
        help="篩選提案狀態（預設：pending）",
    )
    parser.add_argument("--limit", type=int, default=100, help="最多匯出筆數（預設：100）")
    parser.add_argument("--out", default="", help="寫入指定 Markdown 檔案路徑（省略則輸出至標準輸出）")
    parser.add_argument(
        "--mark-applied",
        type=int,
        default=0,
        metavar="ID",
        help="將指定提案編號標記為 applied_externally（已離線合併至基礎庫）",
    )
    parser.add_argument("--note", default="", help="搭配 --mark-applied 使用的處理備註")
    args = parser.parse_args()

    init_args: list[str] = []
    if args.profile:
        init_args.append(f"--profile={args.profile}")
    if args.env:
        init_args.append(f"--env={args.env}")
    init_runtime_env(argv=init_args)

    from engines import game_wiki_engine

    if args.mark_applied:
        updated = game_wiki_engine.update_wiki_pending_status(
            args.mark_applied,
            "applied_externally",
            reviewer_name="CLI",
            review_note=args.note,
        )
        if updated is None:
            print(f"❌ 找不到待審提案 #{args.mark_applied}", file=sys.stderr)
            return 1
        print(f"📦 已將提案 #{updated['id']} 標記為 applied_externally。")
        if not args.out:
            return 0

    subs = game_wiki_engine.list_wiki_pending_submissions(status=args.status, limit=args.limit)
    md = game_wiki_engine.format_wiki_pending_markdown(
        subs,
        title=f"DiscordGeminiBot Wiki 待審提案清單（status={args.status}）",
    )

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md, encoding="utf-8")
        print(f"已匯出 {len(subs)} 筆 Wiki 提案至 {out_path}")
    else:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
