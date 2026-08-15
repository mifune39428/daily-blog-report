"""Google AdSense の推定収益額を、ログイン済みChromeのホーム画面から読む。

【なぜ Chrome の AppleScript なのか】
AdSense には公式のレポートAPI（AdSense Management API v2）があるが、使うには
Google Cloud でプロジェクトを作り、OAuth 同意画面を通し、リフレッシュトークンを
保管する初期設定が要る。ここで欲しいのは「昨日いくらだったか」だけなので、
ふだん使っているChromeのログイン状態をそのまま借りる、もしもアフィリエイトの
かんたんリンク取得（wordpress_book_review/moshimo_link.py）と同じやり方にした。
ユーザー側の準備は「Apple Events からの JavaScript を許可」を一度オンにするだけ。

【画面の作り（2026-08 時点で確認）】
ホーム画面の「推定収益額」カードは innerText にすると

    推定収益額
    more_vert
    本日（現時点まで）
    ￥100
    ￥100
    昨日
    ￥120
    ￥120
    +￥20 ‎(+20%)‎
    ...
    過去 7 日間
    ￥700
    ...
    今月
    ￥1,500
    ...
    残高
    more_vert
    ¥3,000
    前回の支払い
    ¥8,000

という並びで出てくる（数字は説明用の例）。DOMのクラス名は難読化されていて当てにならないので、
**見出しの文字列を探して、その後ろに最初に現れる金額行を取る**という読み方にしている。
金額だけの行しか拾わないので「+￥20 ‎(+20%)‎」のような増減行とは取り違えない。
"""

from __future__ import annotations

import re
import time

from chrome_js import ChromeError, close_tab, exec_js, new_tab, read_long, require_macos

HOME_URL = "https://www.google.com/adsense/new/u/0/{publisher_id}/home"
LOAD_TIMEOUT_SEC = 90
POLL_SEC = 3

# 「￥100」「¥3,000」だけの行。全角￥と半角¥の両方が使われている。
_AMOUNT_ONLY = re.compile(r"^[¥￥]\s?([\d,]+)$")
_DELTA = re.compile(r"^\+?[-+]?[¥￥]?\s?[\d,]+\s*‎?\(([-+]\d+)%\)")

LABELS = {
    "today": "本日（現時点まで）",
    "yesterday": "昨日",
    "last_7_days": "過去 7 日間",
    "this_month": "今月",
    "balance": "残高",
    "last_payment": "前回の支払い",
}


class AdsenseError(RuntimeError):
    """AdSenseの画面を読めなかった。レポートは収益なしで続ける。"""


def _wait_for_page(tab: str) -> str:
    """描画が終わるまで待って innerText を返す。Reactの遅延描画があるので長さも見る。"""
    deadline = time.time() + LOAD_TIMEOUT_SEC
    last = ""
    while time.time() < deadline:
        time.sleep(POLL_SEC)
        try:
            state = exec_js(
                tab,
                "document.readyState + '|' + (document.body ? document.body.innerText.length : 0)"
                " + '|' + (document.body ? (document.body.innerText.indexOf('推定収益額') >= 0) : false)",
            )
        except ChromeError as exc:
            raise AdsenseError(str(exc)) from exc
        last = state
        parts = state.split("|")
        if len(parts) == 3 and parts[0] == "complete" and parts[2] == "true":
            return read_long(tab, "document.body.innerText")
    raise AdsenseError(
        "AdSenseのホーム画面を読み込めませんでした（ログアウトしている可能性があります）。"
        f" 最後の状態: {last}"
    )


def _amount_after(lines: list[str], label: str) -> tuple[int | None, int | None]:
    """label の行を見つけ、その後ろに最初に出てくる「金額だけの行」を返す。

    戻り値は (金額, 前週同曜日比などの増減率%)。増減率は見つからなければ None。
    """
    for i, line in enumerate(lines):
        if line != label:
            continue
        amount = None
        percent = None
        for follow in lines[i + 1 : i + 8]:
            m = _AMOUNT_ONLY.match(follow)
            if m and amount is None:
                amount = int(m.group(1).replace(",", ""))
                continue
            if amount is not None:
                d = _DELTA.match(follow)
                if d:
                    percent = int(d.group(1))
                    break
                if follow in LABELS.values():
                    break
        if amount is not None:
            return amount, percent
    return None, None


def collect(publisher_id: str) -> dict:
    """AdSenseホームの推定収益額を辞書で返す。失敗したら AdsenseError。"""
    require_macos()
    url = HOME_URL.format(publisher_id=publisher_id)
    try:
        tab = new_tab(url)
    except ChromeError as exc:
        raise AdsenseError(str(exc)) from exc

    try:
        text = _wait_for_page(tab)
    finally:
        close_tab(tab)

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    result: dict = {"ok": True, "currency": "円"}
    for key, label in LABELS.items():
        amount, percent = _amount_after(lines, label)
        result[key] = amount
        if percent is not None:
            result[key + "_percent"] = percent

    if result.get("yesterday") is None and result.get("today") is None:
        raise AdsenseError("推定収益額の金額を画面から読み取れませんでした（画面構成が変わった可能性があります）。")
    return result
