"""Substack の数字を取る。

使えるのは記事管理API（ダッシュボードが叩いているもの）:
  GET https://<pub>.substack.com/api/v1/post_management/published
      ?offset=0&limit=50&order_by=post_date&order_direction=desc
記事1本ごとに stats（views / opens / clicks / sent ...）が付いてくる。

**日別のビューを返すAPIは、この Cookie では開けなかった**
（/api/v1/publication/subscriber_count などは 403 Not authorized、
  order_by を省くと 400 になるので endpoint 自体は存在する）。
そこで「累計ビュー」を毎日スナップショットに残し、前日との差を1日ぶんとして出す。
初回だけ差分が出せないので、その旨をレポート側で断る。
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT = 30
PAGE = 50
MAX_POSTS = 300


class SubstackStatsError(RuntimeError):
    pass


class SubstackStats:
    def __init__(self, cookies_string: str, publication_url: str):
        if not cookies_string or not publication_url:
            raise SubstackStatsError("SUBSTACK_COOKIES_STRING / SUBSTACK_PUBLICATION_URL が空です。")
        self.base = publication_url.rstrip("/")
        self.headers = {
            "Cookie": cookies_string,
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
            "Accept": "application/json",
            "Referer": self.base + "/publish/posts",
        }

    def _get(self, url: str, as_json: bool = True):
        req = urllib.request.Request(url, headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
                raw = res.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:200]
            raise SubstackStatsError(f"{exc.code} {url}\n{body}") from exc
        except Exception as exc:  # noqa: BLE001
            raise SubstackStatsError(f"{url} に接続できませんでした: {exc}") from exc
        return json.loads(raw) if as_json else raw

    # ------------------------------------------------------------------
    def _published(self) -> tuple[int, list[dict]]:
        posts: list[dict] = []
        total = 0
        for offset in range(0, MAX_POSTS, PAGE):
            query = urllib.parse.urlencode(
                {
                    "offset": offset,
                    "limit": PAGE,
                    "order_by": "post_date",
                    "order_direction": "desc",
                }
            )
            data = self._get(f"{self.base}/api/v1/post_management/published?{query}")
            total = data.get("total") or total
            chunk = data.get("posts") or []
            posts.extend(chunk)
            if len(chunk) < PAGE or len(posts) >= total:
                break
        return total, posts

    def _free_subscribers(self) -> int | None:
        """購読者数はダッシュボードのHTMLに埋まっている値を拾うだけの best-effort。"""
        try:
            html = self._get(self.base + "/publish/stats", as_json=False)
        except SubstackStatsError:
            return None
        m = re.search(r'\\"freeSubscriberCount\\":(\d+)', html)
        if m:
            return int(m.group(1))
        if re.search(r'\\"has_subscribers\\":false', html):
            return 0
        return None

    # ------------------------------------------------------------------
    def collect(self, target_date: str) -> dict:
        total, posts = self._published()

        cumulative_views = 0
        recent = []
        published_on_target = []
        for post in posts:
            stats = post.get("stats") or {}
            views = stats.get("views") or 0
            cumulative_views += views
            entry = {
                "title": post.get("title") or "(無題)",
                "views": views,
                "date": (post.get("post_date") or "")[:10],
                "url": f"{self.base}/p/{post.get('slug', '')}",
            }
            if len(recent) < 5:
                recent.append(entry)
            if entry["date"] == target_date:
                published_on_target.append(entry)

        return {
            "ok": True,
            "date": target_date,
            "posts": total,
            "cumulative_views": cumulative_views,
            "recent_posts": recent,
            "published_on_target": published_on_target,
            "subscribers": self._free_subscribers(),
        }
