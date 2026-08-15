"""毎朝のレポートを、自分のMacで動かすための初期設定。

聞いた内容は、このフォルダの config.json と、自分のMacの launchd 設定にだけ書く。
外には何も送らない。あとから設定を変えたいときは、もう一度これを実行すればよい。
"""

from __future__ import annotations

import getpass
import json
import os
import plistlib
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
TEMPLATE_PATH = os.path.join(HERE, "config_template.json")
LABEL = "com.blogreport.daily"
PLIST_PATH = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")


def rule(title: str = "") -> None:
    print("\n" + "=" * 54)
    if title:
        print(title)
        print("=" * 54)


def ask(prompt: str, default: str = "") -> str:
    suffix = f"（未入力なら {default}）" if default else ""
    value = input(f"{prompt}{suffix}: ").strip()
    return value or default


def ask_secret(prompt: str) -> str:
    """パスワードは画面に出さない。"""
    return getpass.getpass(f"{prompt}: ").strip()


def ask_yes(prompt: str, default: bool = False) -> bool:
    mark = "Y/n" if default else "y/N"
    answer = input(f"{prompt} [{mark}]: ").strip().lower()
    if not answer:
        return default
    return answer in ("y", "yes", "はい")


def load_base() -> dict:
    """すでに config.json があればそれを土台にする（設定の変更に使えるように）。"""
    for path in (CONFIG_PATH, TEMPLATE_PATH):
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    raise SystemExit("config_template.json が見つかりません。フォルダごと置いてください。")


# ---------------------------------------------------------------------------
def setup_email(config: dict) -> None:
    rule("① レポートの送り先（必須）")
    print("Gmailから自分宛てに送ります。ふだんのログインパスワードではなく、")
    print("Googleアカウントの「アプリパスワード」（16桁）を使ってください。")
    print("  → https://myaccount.google.com/apppasswords")
    email = config.get("email") or {}
    sender = ask("送信元のGmailアドレス", email.get("sender_email", ""))
    password = ask_secret("アプリパスワード（画面には出ません）") or email.get(
        "sender_password", ""
    )
    receiver = ask("受け取るメールアドレス", email.get("receiver_email") or sender)
    config["email"] = {
        "sender_email": sender,
        "sender_password": password,
        "receiver_email": receiver,
    }


def setup_wordpress(config: dict) -> None:
    rule("② ブログ（WordPress + Jetpack）")
    print("Jetpackが入っているWordPressなら、WPの「アプリケーションパスワード」だけで")
    print("PV・訪問者・人気記事・流入元が読めます。Googleアナリティクスは要りません。")
    section = config.get("wordpress") or {}
    if not ask_yes("ブログの数字を入れますか", bool(section.get("enabled"))):
        section["enabled"] = False
        config["wordpress"] = section
        return
    print("\nアプリケーションパスワードは WP管理画面 → ユーザー → プロフィール の下の方で作れます。")
    section["enabled"] = True
    section["site_url"] = ask("ブログのURL（例 https://example.com）", section.get("site_url", ""))
    section["label"] = ask("メールの見出しに出すブログ名（任意）", section.get("label", ""))
    section["username"] = ask("WPのユーザー名", section.get("username", ""))
    entered = ask_secret("アプリケーションパスワード（空白ありのまま貼ってOK）")
    section["app_password"] = entered or section.get("app_password", "")
    section.setdefault("site_id", "")
    section.setdefault("history_days", 14)
    config["wordpress"] = section


def setup_cookie_source(config: dict, key: str, title: str, guide: list[str], extra: dict) -> None:
    rule(title)
    for line in guide:
        print(line)
    section = config.get(key) or {}
    if not ask_yes(f"{key} の数字を入れますか", bool(section.get("enabled"))):
        section["enabled"] = False
        config[key] = section
        return
    section["enabled"] = True
    entered = ask_secret("Cookie文字列（画面には出ません）")
    section["cookie_string"] = entered or section.get("cookie_string", "")
    for field, prompt in extra.items():
        section[field] = ask(prompt, section.get(field, ""))
    config[key] = section


def setup_adsense(config: dict) -> None:
    rule("⑤ Google AdSense（任意）")
    print("ログイン済みのChromeの画面から、推定収益額を読みます。")
    print("Google Cloud も OAuth も要りません。")
    print("Chromeの設定で「Apple Events からの JavaScript」を一度許可する必要があります。")
    section = config.get("adsense") or {}
    if not ask_yes("AdSenseの収益を入れますか", bool(section.get("enabled"))):
        section["enabled"] = False
        config["adsense"] = section
        return
    print("\nパブリッシャーID は記事ページのソースの ca-pub-... で分かります。")
    section["enabled"] = True
    section["publisher_id"] = ask(
        "パブリッシャーID（pub-で始まる）", section.get("publisher_id", "")
    )
    config["adsense"] = section


def setup_moshimo(config: dict) -> None:
    rule("⑥ もしもアフィリエイト（任意）")
    print("こちらもログイン済みChromeの管理画面から読みます。パスワードは扱いません。")
    section = config.get("moshimo") or {}
    section["enabled"] = ask_yes("もしもの成果を入れますか", bool(section.get("enabled")))
    config["moshimo"] = section


# ---------------------------------------------------------------------------
def install_launchd(hour: int, minute: int) -> None:
    """毎朝この時刻に動くよう、自分のMacのlaunchdに登録する。"""
    plist = {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, os.path.join(HERE, "daily_report.py")],
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": os.path.join(HERE, "launchd_stdout.log"),
        "StandardErrorPath": os.path.join(HERE, "launchd_stderr.log"),
        "WorkingDirectory": HERE,
        "EnvironmentVariables": {
            "PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin"
        },
    }
    os.makedirs(os.path.dirname(PLIST_PATH), exist_ok=True)
    with open(PLIST_PATH, "wb") as f:
        plistlib.dump(plist, f)
    subprocess.run(["launchctl", "unload", PLIST_PATH], capture_output=True)
    result = subprocess.run(["launchctl", "load", PLIST_PATH], capture_output=True, text=True)
    if result.returncode == 0:
        print(f"\n✅ 毎朝 {hour:02d}:{minute:02d} に自動で動くようにしました。")
        print(f"   （やめたいとき: launchctl unload {PLIST_PATH}）")
    else:
        print(f"\n⚠️ 自動起動の登録に失敗しました: {result.stderr.strip()}")
        print(f"   手動で: launchctl load {PLIST_PATH}")


def main() -> int:
    rule("📊 毎朝6時の日次レポート — 初期設定")
    print("ブログ・note・Substack のPVと、AdSense・もしもの収益を")
    print("毎朝ひとつのメールにまとめて、自分宛てに送ります。")
    print("\n使う媒体だけ「y」と答えてください。使わないものはメールにも出ません。")
    print("入力した内容は、このフォルダの config.json に保存されるだけです。")

    config = load_base()
    setup_email(config)
    setup_wordpress(config)
    setup_cookie_source(
        config,
        "note",
        "③ note（任意）",
        [
            "note のビュー・スキ・フォロワーを読みます。",
            "Chromeで note.com にログインした状態で開発者ツール（⌥⌘I）→ Network →",
            "どれかのリクエストの Request Headers にある cookie の中身を丸ごとコピーしてください。",
        ],
        {},
    )
    setup_cookie_source(
        config,
        "substack",
        "④ Substack（任意）",
        [
            "Substack の累計ビュー・購読者数・公開記事を読みます。",
            "note と同じ手順で、substack.com の cookie をコピーしてください。",
        ],
        {"publication_url": "SubstackのURL（例 https://yourname.substack.com）"},
    )
    setup_adsense(config)
    setup_moshimo(config)

    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
    os.chmod(CONFIG_PATH, 0o600)  # パスワードが入るので自分だけが読める権限にする
    print(f"\n💾 設定を保存しました: {CONFIG_PATH}")

    rule("⑦ 届く時刻")
    when = ask("何時何分に受け取りますか（HH:MM）", "06:00")
    try:
        hour, minute = (int(x) for x in when.split(":"))
    except ValueError:
        print("読めなかったので 06:00 にします。")
        hour, minute = 6, 0
    install_launchd(hour, minute)

    rule("⑧ 動作確認")
    if ask_yes("いま1回試しに動かしますか（送信はしません）", True):
        print("\nきのうの数字を集めています...\n")
        subprocess.run([sys.executable, os.path.join(HERE, "daily_report.py"), "--dry-run"])
        preview = os.path.join(HERE, "report_preview.html")
        if os.path.exists(preview):
            print(f"\n👀 プレビューを書き出しました: {preview}")
            if ask_yes("ブラウザで開きますか", True):
                subprocess.run(["open", preview])

    rule("完了")
    print("明日の朝から、メールが届きます。")
    print("設定を変えたいときは、もう一度このウィザードを実行してください。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n\n中断しました。設定は保存されていません。")
        sys.exit(1)
