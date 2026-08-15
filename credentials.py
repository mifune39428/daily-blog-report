"""config.json をひとつ読むだけの、小さなローダー。

このレポートは「見に行くのをやめて、数字のほうから来る」状態を作るためのもので、
集めるのは自分のブログ・note・Substack・広告の数字だけ。だから鍵の置き場所も
**このフォルダの config.json 1枚**に閉じてある（余計な場所を増やさない）。

config.json はセットアップウィザードが作る。手で直しても構わない。
使わない媒体は "enabled": false にしておけば、その枠は毎朝のメールに出てこない。
"""

from __future__ import annotations

import json
import os

_HERE = os.path.dirname(os.path.abspath(__file__))

CONFIG_PATH = os.path.join(_HERE, "config.json")


class CredentialError(RuntimeError):
    """必要な設定が足りなかった。呼び出し側はその媒体だけを諦める。"""


def load_config(path: str | None = None) -> dict:
    path = path or CONFIG_PATH
    if not os.path.exists(path):
        raise CredentialError(
            f"config.json が見つかりません: {path}\n"
            "  → setup_wizard.command をダブルクリックして、先に初期設定をしてください。"
        )
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def is_enabled(config: dict, section: str) -> bool:
    """使う媒体かどうか。既定は「使わない」——設定した人のぶんだけ動く。"""
    return bool((config.get(section) or {}).get("enabled"))


def require(config: dict, section: str, keys: list[str]) -> dict:
    """section から keys が全部そろって取れたら返す。1つでも空ならエラーにする。"""
    settings = config.get(section) or {}
    missing = [key for key in keys if not str(settings.get(key) or "").strip()]
    if missing:
        raise CredentialError(
            f"config.json の {section} に足りない項目があります: {', '.join(missing)}"
        )
    return settings


def load_email_settings(config: dict) -> dict:
    """送信用のGmail設定。アプリパスワードは config.json の中にだけ置く。"""
    return require(
        config, "email", ["sender_email", "sender_password", "receiver_email"]
    )
