"""ブログ・note・Substack のPVと AdSense の収益を集めて、毎朝メールで届ける。

ニュース配信（unified_news_collector.py）と同じ土台にしてある:
  - launchd で毎朝6:00に起動
  - Gmail の SMTP + アプリパスワードで自分宛てに送る
  - fcntl の非ブロッキングロックで二重起動を防ぐ（重なったら黙って終わる）

集める先が1つ落ちても残りは届くように、取得はすべて個別に try で囲んである。
落ちた枠はメールの中に「取得できませんでした」と出る。

  使い方:
    python3 daily_report.py                # きのうのぶんを集めて送る
    python3 daily_report.py --date 2026-08-10   # 日付を指定
    python3 daily_report.py --dry-run      # 送らずに report_preview.html に書き出す
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import subprocess
import sys
import traceback

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

from credentials import (  # noqa: E402
    CredentialError,
    is_enabled,
    load_config,
    load_email_settings,
    require,
)
from report_mail import build_html, send_mail  # noqa: E402

LOCK_PATH = os.path.join(_HERE, "daily_report.lock")
HISTORY_PATH = os.path.join(_HERE, "history.json")
PREVIEW_PATH = os.path.join(_HERE, "report_preview.html")
HISTORY_KEEP_DAYS = 120


# コレクターのキーと config.json のセクション名は、ブログだけ食い違う。
CONFIG_SECTION = {"blog": "wordpress"}

LABELS = {
    "blog": "ブログ",
    "note": "note",
    "substack": "Substack",
    "adsense": "AdSense",
    "moshimo": "もしも",
}


def log(message: str) -> None:
    print(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {message}", flush=True)


def notify(title: str, message: str) -> None:
    """デスクトップ通知。メールを開く前に気づけるようにするだけなので、失敗は黙って捨てる。"""
    try:
        subprocess.run(
            [
                "osascript",
                "-e",
                f'display notification {json.dumps(message)} with title {json.dumps(title)}',
            ],
            capture_output=True,
            timeout=10,
        )
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
def collect_blog(config: dict, target_date: str) -> dict:
    from wp_stats import JetpackStats

    settings = require(config, "wordpress", ["site_url", "username", "app_password"])
    client = JetpackStats(
        settings["site_url"],
        settings["username"],
        settings["app_password"],
        site_id=settings.get("site_id") or None,
    )
    return client.collect(target_date, days_of_history=settings.get("history_days", 14))


def collect_note(config: dict, target_date: str) -> dict:
    from note_stats import NoteStats

    settings = require(config, "note", ["cookie_string"])
    return NoteStats(settings["cookie_string"]).collect(target_date)


def collect_substack(config: dict, target_date: str) -> dict:
    from substack_stats import SubstackStats

    settings = require(config, "substack", ["cookie_string", "publication_url"])
    return SubstackStats(
        settings["cookie_string"], settings["publication_url"]
    ).collect(target_date)


def collect_adsense(config: dict, _target_date: str) -> dict:
    import adsense_stats

    settings = require(config, "adsense", ["publisher_id"])
    return adsense_stats.collect(settings["publisher_id"])


def collect_moshimo(config: dict, target_date: str) -> dict:
    import moshimo_stats

    return moshimo_stats.collect(target_date)


# ---------------------------------------------------------------------------
def load_history() -> dict:
    if not os.path.exists(HISTORY_PATH):
        return {}
    try:
        with open(HISTORY_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def save_history(history: dict, target_date: str, snapshot: dict) -> None:
    history[target_date] = snapshot
    for key in sorted(history)[:-HISTORY_KEEP_DAYS]:
        del history[key]
    tmp = HISTORY_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=1)
    os.replace(tmp, HISTORY_PATH)


def make_snapshot(data: dict) -> dict:
    blog = data.get("blog") or {}
    note = data.get("note") or {}
    substack = data.get("substack") or {}
    adsense = data.get("adsense") or {}
    moshimo = data.get("moshimo") or {}
    moshimo_day = moshimo.get("day") or {}
    moshimo_month = moshimo.get("month") or {}
    total = sum(
        v for v in (blog.get("views"), note.get("views"), substack.get("views")) if isinstance(v, int)
    )
    return {
        "total_pv": total,
        "blog_views": blog.get("views"),
        "blog_visitors": blog.get("visitors"),
        "note_views": note.get("views"),
        "note_followers": note.get("followers"),
        "substack_cumulative_views": substack.get("cumulative_views"),
        "substack_subscribers": substack.get("subscribers"),
        "adsense_yesterday": adsense.get("yesterday"),
        "adsense_this_month": adsense.get("this_month"),
        "adsense_balance": adsense.get("balance"),
        "moshimo_results_yen": moshimo_day.get("results_yen"),
        "moshimo_reward_yen": moshimo_day.get("reward_yen"),
        "moshimo_clicks": moshimo_day.get("clicks"),
        "moshimo_month_results_yen": moshimo_month.get("results_yen"),
        "moshimo_total_approved_yen": moshimo.get("total_approved_yen"),
    }


# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="ブログ/note/Substackの日次レポートをメールで送る")
    parser.add_argument("--date", help="集計する日（既定: きのう）", default=None)
    parser.add_argument("--dry-run", action="store_true", help="送信せずHTMLだけ書き出す")
    parser.add_argument("--config", default=None, help="config.json のパス")
    args = parser.parse_args()

    lock_file = open(LOCK_PATH, "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("すでに実行中のため終了します。")
        return 0

    try:
        config = load_config(args.config)
        target_date = args.date or (dt.date.today() - dt.timedelta(days=1)).isoformat()
        log(f"{target_date} のレポートを作ります。")

        data: dict = {
            "date": target_date,
            "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "blog_label": (config.get("wordpress") or {}).get("label") or "ブログ",
        }
        collectors = [
            ("blog", "ブログ", collect_blog),
            ("note", "note", collect_note),
            ("substack", "Substack", collect_substack),
            ("adsense", "AdSense", collect_adsense),
            ("moshimo", "もしもアフィリエイト", collect_moshimo),
        ]
        for key, label, func in collectors:
            # 使わない媒体は取りに行かないし、メールにも枠を出さない。
            if not is_enabled(config, CONFIG_SECTION.get(key, key)):
                log(f"{label}: 使わない設定のため飛ばします。")
                data[key] = {"ok": False, "disabled": True}
                continue
            try:
                log(f"{label} の数字を取得中...")
                data[key] = func(config, target_date)
                log(f"  {label}: OK")
            except Exception as exc:  # noqa: BLE001
                log(f"  {label}: 失敗 - {exc}")
                data[key] = {"ok": False, "error": str(exc)}

        history = load_history()
        previous = {}
        for day in sorted(history):
            if day < target_date:
                previous = history[day]
        data["previous"] = dict(previous)

        # Substackは日別APIが開けないので、累計ビューの前日差を1日ぶんとして出す。
        substack = data.get("substack") or {}
        if substack.get("ok"):
            before = previous.get("substack_cumulative_views")
            if isinstance(before, int):
                substack["views"] = max(substack.get("cumulative_views", 0) - before, 0)

        html_body = build_html(data)
        snapshot = make_snapshot(data)

        if args.dry_run:
            with open(PREVIEW_PATH, "w", encoding="utf-8") as f:
                f.write(html_body)
            log(f"--dry-run のため送信しません。プレビュー: {PREVIEW_PATH}")
            print(json.dumps(snapshot, ensure_ascii=False, indent=1))
            return 0

        settings = load_email_settings(config)
        blog = data.get("blog") or {}
        adsense = data.get("adsense") or {}
        pv = snapshot["total_pv"]
        money = []
        if isinstance(adsense.get("yesterday"), int):
            money.append(f"AdSense ¥{adsense['yesterday']:,}")
        if isinstance(snapshot.get("moshimo_results_yen"), int):
            money.append(f"もしも ¥{snapshot['moshimo_results_yen']:,}")
        tail = "｜" + " ／ ".join(money) if money else ""
        # 落ちた枠があるときは、開かなくても分かるように件名の先頭で知らせる。
        # もしもやAdSenseのログインは黙って切れるので、本文の赤枠だけだと見落とす。
        failed = [
            key
            for key, _, _ in collectors
            if not (data.get(key) or {}).get("ok") and not (data.get(key) or {}).get("disabled")
        ]
        head = f"⚠️{len(failed)}件取得できず " if failed else ""
        subject = f"{head}📊 {target_date}｜PV {pv:,}（ブログ {blog.get('views') or 0}）{tail}"

        if send_mail(subject, html_body, settings):
            log(f"メールを送りました: {settings['receiver_email']}")
            if failed:
                notify(
                    "ブログ日次レポート",
                    "取得できなかった枠があります: "
                    + "、".join(LABELS.get(key, key) for key in failed),
                )
        else:
            log("メール送信に失敗しました。")
            return 1

        save_history(history, target_date, snapshot)
        log("完了しました。")
        return 0
    except CredentialError as exc:
        log(f"設定が足りません: {exc}")
        return 1
    except Exception:  # noqa: BLE001
        log("想定外のエラーで止まりました:\n" + traceback.format_exc())
        return 1
    finally:
        fcntl.flock(lock_file, fcntl.LOCK_UN)
        lock_file.close()


if __name__ == "__main__":
    sys.exit(main())
