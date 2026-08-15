"""もしもアフィリエイトの成果を、ログイン済みChromeの管理画面から読む。

もしもには公開APIが無いので、AdSenseと同じく画面を読む
（かんたんリンク取得 wordpress_book_review/moshimo_link.py と同じ土台）。

【どのページを見るか（2026-08 時点で確認）】
`https://af.moshimo.com/af/shop/report/payment/daily`（レポート > 報酬 > 日次）が
**1画面で今月ぶん全部**をくれるので、基本これだけ読む。table は1枚で、

  ['期間','インプレッション数','クリック数 クリック報酬額','成果数 成果金額',
   '承認済成果数 承認済成果金額','報酬額']
  ['合計',        '1,000','100 件 0 円','5 件 500 円','4 件 400 円','400 円']  ← 今月の合計
  ['2026年08月13日','200',  ' 20 件 0 円','1 件 100 円','1 件 100 円','100 円']  ← 日ごと

という並び。1セルに2つの数字が入るので「N 件 M 円」で切り分ける。

【注意】
- **このページは from_date / to_date のGETパラメータを無視する**（本文のフォームがPOSTのため）。
  なので毎月1日の朝など、前日が先月にあたるときは
  `report/kpi/site?from_date=&to_date=`（こちらはGETが効く）に切り替えて1日ぶんだけ取る。
  ただしそちらには承認済の列が無いので、確定ぶんは None になる。
- 累計承認額と振込予定金額はトップページ（/af/shop/）の「クイックレポート」にしか無いので、
  そこだけもう1枚読む。
- ログインが切れていると /af/shop/login に飛ばされる。その場合はその旨のエラーにする
  （パスワードは扱わない。人がChromeでログインし直す）。
"""

from __future__ import annotations

import json
import re
import time

from chrome_js import ChromeError, close_tab, exec_js, new_tab, read_long, require_macos

DAILY_URL = "https://af.moshimo.com/af/shop/report/payment/daily"
SITE_URL = "https://af.moshimo.com/af/shop/report/kpi/site?from_date={d}&to_date={d}&terminal_type=0&order=result_price_d"
TOP_URL = "https://af.moshimo.com/af/shop/"

LOAD_TIMEOUT_SEC = 90
POLL_SEC = 3

_COUNT_YEN = re.compile(r"([\d,]+)\s*件\s*([\d,]+)\s*円")
_YEN = re.compile(r"([\d,]+)\s*円")
_DATE_ROW = re.compile(r"(\d{4})年(\d{2})月(\d{2})日")

# テーブルを行の配列（1セル1文字列）で取り出すJS。改行は空白に潰す。
_JS_TABLE = r"""
(function(){
  var t = document.querySelector('table');
  if (!t) return '[]';
  var rows = [];
  t.querySelectorAll('tr').forEach(function(tr){
    var cells = [];
    tr.querySelectorAll('th,td').forEach(function(c){
      cells.push((c.innerText || '').trim().replace(/\s+/g, ' '));
    });
    if (cells.filter(function(x){ return x; }).length) rows.push(cells);
  });
  return JSON.stringify(rows);
})()
"""


class MoshimoError(RuntimeError):
    """もしもの画面を読めなかった。レポートはその枠だけ空にして続ける。"""


def _to_int(text: str) -> int:
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else 0


def _open(url: str, needle: str) -> tuple[str, str]:
    """タブを開いて描画を待つ。(タブID, 現在のURL) を返す。"""
    try:
        tab = new_tab(url)
    except ChromeError as exc:
        raise MoshimoError(str(exc)) from exc

    deadline = time.time() + LOAD_TIMEOUT_SEC
    while time.time() < deadline:
        time.sleep(POLL_SEC)
        try:
            state = exec_js(
                tab,
                "document.readyState + '|' + (document.body ? document.body.innerText.length : 0)"
                f" + '|' + location.href + '|' + (document.body ? (document.body.innerText.indexOf({json.dumps(needle)}) >= 0) : false)",
            )
        except ChromeError as exc:
            close_tab(tab)
            raise MoshimoError(str(exc)) from exc
        parts = state.split("|")
        href = parts[2] if len(parts) > 3 else ""
        if "/login" in href:
            close_tab(tab)
            raise MoshimoError(
                "もしもアフィリエイトのログインが切れています。"
                "Chromeで https://af.moshimo.com/ にログインし直してください。"
            )
        if parts[0] == "complete" and parts[-1] == "true":
            return tab, href
    close_tab(tab)
    raise MoshimoError(f"画面を読み込めませんでした: {url}")


def _table(tab: str) -> list[list[str]]:
    try:
        return json.loads(read_long(tab, _JS_TABLE))
    except (ChromeError, json.JSONDecodeError) as exc:
        raise MoshimoError(f"レポートの表を読み取れませんでした: {exc}") from exc


def _parse_daily_row(cells: list[str]) -> dict:
    """['2026年08月13日','283','13 件 0 円','0 件 0 円','1 件 69 円','69 円'] を読む。"""
    clicks = _COUNT_YEN.search(cells[2]) if len(cells) > 2 else None
    results = _COUNT_YEN.search(cells[3]) if len(cells) > 3 else None
    approved = _COUNT_YEN.search(cells[4]) if len(cells) > 4 else None
    reward = _YEN.search(cells[5]) if len(cells) > 5 else None
    return {
        "impressions": _to_int(cells[1]) if len(cells) > 1 else 0,
        "clicks": _to_int(clicks.group(1)) if clicks else 0,
        "click_yen": _to_int(clicks.group(2)) if clicks else 0,
        "results": _to_int(results.group(1)) if results else 0,
        "results_yen": _to_int(results.group(2)) if results else 0,
        "approved": _to_int(approved.group(1)) if approved else 0,
        "approved_yen": _to_int(approved.group(2)) if approved else 0,
        "reward_yen": _to_int(reward.group(1)) if reward else 0,
    }


def _row_date(cells: list[str]) -> str | None:
    m = _DATE_ROW.search(cells[0] if cells else "")
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


# ---------------------------------------------------------------------------
def _single_day_fallback(target_date: str) -> dict:
    """前日が先月にあたるとき用。kpi/site はGETの日付指定が効く（承認列は無い）。"""
    slashed = target_date.replace("-", "%2F")
    tab, _ = _open(SITE_URL.format(d=slashed), "レポート")
    try:
        rows = _table(tab)
    finally:
        close_tab(tab)
    for cells in rows:
        if cells and cells[0].startswith("合計"):
            parsed = _parse_daily_row(cells)
            parsed["approved"] = None
            parsed["approved_yen"] = None
            parsed["reward_yen"] = None
            return parsed
    raise MoshimoError(f"{target_date} の行が見つかりませんでした。")


def _quick_report() -> dict:
    """トップページのクイックレポートから累計承認額と振込予定金額だけ拾う。"""
    tab, _ = _open(TOP_URL, "クイックレポート")
    try:
        text = read_long(tab, "document.body.innerText")
    except ChromeError as exc:
        raise MoshimoError(str(exc)) from exc
    finally:
        close_tab(tab)

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    out: dict = {}
    # 「累計承認額」の次の行に「￥12,345」だけが来る。金額だけの行を拾う
    # （「￥1,000/￥800」のような複合行と取り違えないため fullmatch にしている）。
    amount_only = re.compile(r"[¥￥]([\d,]+)")
    for key, label in (("total_approved_yen", "累計承認額"), ("pending_transfer_yen", "振込予定金額")):
        for i, line in enumerate(lines):
            if line != label:
                continue
            for follow in lines[i + 1 : i + 4]:
                m = amount_only.fullmatch(follow)
                if m:
                    out[key] = _to_int(m.group(1))
                    break
            break
    return out


def collect(target_date: str) -> dict:
    """もしもの「昨日」「今月」をまとめて返す。"""
    require_macos()

    tab, _ = _open(DAILY_URL, "期間")
    try:
        rows = _table(tab)
    finally:
        close_tab(tab)

    month_total = {}
    day = None
    series = []
    for cells in rows:
        if not cells:
            continue
        if cells[0].startswith("合計"):
            month_total = _parse_daily_row(cells)
            continue
        date = _row_date(cells)
        if not date:
            continue
        parsed = _parse_daily_row(cells)
        parsed["date"] = date
        series.append(parsed)
        if date == target_date:
            day = parsed

    if day is None:
        # 月初は前日が先月なので、日付指定が効くほうの画面に切り替える。
        day = _single_day_fallback(target_date)
        day["date"] = target_date

    result = {
        "ok": True,
        "date": target_date,
        "day": day,
        "month": month_total,
        "series": series,
    }
    try:
        result.update(_quick_report())
    except MoshimoError:
        pass  # 累計と振込予定は無くてもレポートは成立する
    return result
