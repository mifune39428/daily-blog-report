"""note.com のPV（ビュー）を取る。

note のダッシュボードが叩いている非公式APIをそのまま使う。
  GET https://note.com/api/v1/stats/pv?filter=daily&end_date=YYYY-MM-DD&page=N&sort=pv

分かったこと（2026-08-14 に実物で確認）:
  - filter は daily / weekly / monthly / all のみ。yesterday のような値は 400 になる。
  - **end_date は効くが start_date は効かない**。filter=daily に end_date を足すと
    「その日1日ぶん」の記事別ビューが返る。だから昨日の数字は end_date=昨日 で取れる。
  - 1ページ12件で、sort=pv なら多い順。0が出てきたらそれ以降も0なので打ち切ってよい
    （記事237本を全ページめくると無駄に叩くことになるため）。
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://note.com/api"
TIMEOUT = 25
MAX_PAGES = 40


class NoteStatsError(RuntimeError):
    pass


class NoteStats:
    def __init__(self, cookie_string: str):
        if not cookie_string:
            raise NoteStatsError("NOTE_COOKIE_STRING が空です。")
        self.headers = {
            "Cookie": cookie_string,
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
            "Accept": "application/json",
        }

    def _get(self, url: str) -> dict:
        req = urllib.request.Request(url, headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
                return json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:200]
            raise NoteStatsError(f"{exc.code} {url}\n{body}") from exc
        except Exception as exc:  # noqa: BLE001
            raise NoteStatsError(f"{url} に接続できませんでした: {exc}") from exc

    # ------------------------------------------------------------------
    def _pv_pages(self, params: dict) -> list[dict]:
        """0が出るまでページをめくって、記事ごとの{name,read_count,like_count,key}を集める。"""
        items: list[dict] = []
        for page in range(1, MAX_PAGES + 1):
            query = dict(params, page=page, sort="pv")
            data = self._get(f"{API}/v1/stats/pv?" + urllib.parse.urlencode(query)).get("data", {})
            rows = data.get("note_stats") or []
            items.extend(rows)
            if data.get("last_page") or not rows:
                break
            if rows[-1].get("read_count", 0) == 0:
                break
            time.sleep(0.4)  # note に連打しない
        return [row for row in items if (row.get("read_count") or 0) > 0]

    def _sum(self, params: dict) -> tuple[int, int, list[dict]]:
        """(期間のビュー合計, 期間のスキ合計, 上位5記事) を返す。

        read_count も like_count も **その期間ぶん** の数字（filter=daily と filter=all で
        同じ記事を比べて確認済み）。sort=pv を付けてもページ内は並んでいないので、
        上位5本は自分で並べ替えてから切り出す。
        """
        rows = self._pv_pages(params)
        total = sum(row.get("read_count") or 0 for row in rows)
        likes = sum(row.get("like_count") or 0 for row in rows)
        rows.sort(key=lambda row: row.get("read_count") or 0, reverse=True)
        top = [
            {
                "title": row.get("name") or "(無題)",
                "views": row.get("read_count") or 0,
                "likes": row.get("like_count") or 0,
                "url": f"https://note.com/{(row.get('user') or {}).get('urlname', '')}/n/{row.get('key', '')}",
            }
            for row in rows[:5]
        ]
        return total, likes, top

    def collect(self, target_date: str) -> dict:
        me = self._get(f"{API}/v2/current_user").get("data", {})

        day_total, day_likes, day_top = self._sum({"filter": "daily", "end_date": target_date})
        try:
            week_total, _, _ = self._sum({"filter": "weekly"})
        except NoteStatsError:
            week_total = None

        return {
            "ok": True,
            "date": target_date,
            "views": day_total,
            "likes": day_likes,
            "week_views": week_total,
            "top_posts": day_top,
            "followers": me.get("follower_count"),
            "posts": me.get("note_count"),
            "urlname": me.get("urlname"),
        }
