"""웹판 초대 링크 만들기·보기·끊기.

  python tools/invite.py create "Alex" --cap 30     # 새 링크 (하루 30번)
  python tools/invite.py list
  python tools/invite.py revoke <id>

링크 앞부분 주소는 HOLOPET_PUBLIC_URL (예: https://xxxx.trycloudflare.com). 없으면 http://127.0.0.1:8780
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from webapp.store import WebStore  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="HoloPet 웹 초대 링크")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("name", help="누구에게 주는 링크인지 (메모용)")
    c.add_argument("--cap", type=int, default=int(os.environ.get("HOLOPET_DEFAULT_INVITE_CAP", "30")),
                   help="하루 대화 횟수 한도")
    c.add_argument("--base", default=os.environ.get("HOLOPET_PUBLIC_URL", "http://127.0.0.1:8780"),
                   help="링크 앞 주소 (터널 주소)")
    sub.add_parser("list")
    r = sub.add_parser("revoke")
    r.add_argument("id")
    a = ap.parse_args()

    st = WebStore(Path(os.environ.get("HOLOPET_WEB_DATA", str(ROOT / "data" / "web"))))
    if a.cmd == "create":
        tok, inv = st.create_invite(a.name, a.cap)
        print(f"초대 링크 ({inv['name']}, 하루 {inv['daily_cap']}번, id {inv['id']}):")
        print(f"{a.base.rstrip('/')}/i/{tok}")
    elif a.cmd == "list":
        u = st.usage()
        for tok, inv in st.invites().items():
            used = u["per_invite"].get(inv["id"], 0)
            state = "끊김" if inv.get("revoked") else "사용 중"
            print(f"{inv['id']}  {inv['name']:<20} 오늘 {used}/{inv['daily_cap']}  {state}  {inv['created']}")
        print(f"오늘 전체 사용: {u['global']}")
    elif a.cmd == "revoke":
        print("끊었습니다" if st.revoke_invite(a.id) else "그런 링크가 없습니다")
    return 0


if __name__ == "__main__":
    sys.exit(main())
