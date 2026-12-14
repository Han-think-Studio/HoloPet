"""웹판 저장소: 초대 링크, 하루 사용 한도, 기기별 익명 데이터.

전부 data/web/ 아래 JSON/JSONL 파일 (git에 안 올라감). 데이터베이스 없이 시작해서
나중에 사람이 늘면 이 파일 하나만 DB로 바꾸면 되도록 함수 경계를 좁게 둔다.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())  # 하루 기준: UTC 자정


def _write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)  # 중간에 꺼져도 파일이 반쯤 쓰이지 않게


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


class WebStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # ---------- 초대 링크 ----------
    @property
    def _inv_path(self) -> Path:
        return self.root / "invites.json"

    def invites(self) -> dict:
        return _read_json(self._inv_path, {})

    def create_invite(self, name: str, daily_cap: int) -> tuple[str, dict]:
        token = secrets.token_urlsafe(18)
        inv = {"id": hashlib.sha256(token.encode()).hexdigest()[:12], "name": name[:60],
               "daily_cap": int(daily_cap), "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "revoked": False}
        with self._lock:
            d = self.invites()
            d[token] = inv
            _write_json(self._inv_path, d)
        return token, inv

    def revoke_invite(self, id_or_token: str) -> bool:
        with self._lock:
            d = self.invites()
            hit = False
            for tok, inv in d.items():
                if tok == id_or_token or inv["id"] == id_or_token:
                    inv["revoked"] = True
                    hit = True
            if hit:
                _write_json(self._inv_path, d)
        return hit

    def check_invite(self, token: str | None) -> dict | None:
        if not token or len(token) > 64:
            return None
        inv = self.invites().get(token)
        return inv if inv and not inv.get("revoked") else None

    # ---------- 하루 한도 ----------
    @property
    def _usage_path(self) -> Path:
        return self.root / "usage.json"

    def usage(self) -> dict:
        u = _read_json(self._usage_path, {})
        if u.get("date") != _today():
            u = {"date": _today(), "global": 0, "per_invite": {}}
        return u

    def try_spend(self, inv_id: str, inv_cap: int, global_cap: int, n: int = 1) -> tuple[bool, str, int]:
        """한도 안이면 n만큼 쓰고 (True, '', 남은 횟수). 넘으면 (False, 이유, 0)."""
        with self._lock:
            u = self.usage()
            used = u["per_invite"].get(inv_id, 0)
            if u["global"] + n > global_cap:
                return False, "global", 0
            if used + n > inv_cap:
                return False, "invite", 0
            u["global"] += n
            u["per_invite"][inv_id] = used + n
            _write_json(self._usage_path, u)
            return True, "", inv_cap - used - n

    def refund(self, inv_id: str, n: int = 1):
        """모델 호출이 실패했을 때 쓴 횟수를 돌려준다."""
        with self._lock:
            u = self.usage()
            u["global"] = max(0, u["global"] - n)
            u["per_invite"][inv_id] = max(0, u["per_invite"].get(inv_id, 0) - n)
            _write_json(self._usage_path, u)

    def remaining(self, inv_id: str, inv_cap: int) -> int:
        return max(0, inv_cap - self.usage()["per_invite"].get(inv_id, 0))

    # ---------- 기기별 데이터 ----------
    def device_dir(self, inv_id: str, dev_id: str) -> Path:
        if not (_ID_RE.match(inv_id) and _ID_RE.match(dev_id)):
            raise ValueError("bad id")
        return self.root / "devices" / inv_id / dev_id

    def device_meta(self, inv_id: str, dev_id: str) -> dict:
        return _read_json(self.device_dir(inv_id, dev_id) / "meta.json", {})

    def set_device_meta(self, inv_id: str, dev_id: str, **kw) -> dict:
        p = self.device_dir(inv_id, dev_id) / "meta.json"
        with self._lock:
            m = _read_json(p, {})
            m.update(kw)
            _write_json(p, m)
        return m

    def wipe_device(self, inv_id: str, dev_id: str, keep_meta: bool = True):
        """이 기기의 대화·기억을 모두 지운다 (나이 확인 결과만 남김)."""
        d = self.device_dir(inv_id, dev_id)
        meta = self.device_meta(inv_id, dev_id) if keep_meta else {}
        with self._lock:
            if d.exists():
                shutil.rmtree(d)
            if keep_meta and meta:
                keep = {k: meta[k] for k in ("age_ok", "blocked") if k in meta}
                if keep:
                    _write_json(d / "meta.json", keep)
