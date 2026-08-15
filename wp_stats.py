"""ブログ（WordPress + Jetpack）のPVを取る。

Jetpack が入っている WordPress なら、WordPress.com 側の統計を
サイト自身の REST（/wp-json/jetpack/v4/stats-app/...）が中継してくれる。
つまり **すでに持っている WP のアプリパスワードだけ** で統計が読める。
Google Analytics のサービスアカウントも Jetpack の OAuth も要らない。

サイトID（stats-app/sites/<id>）はルート一覧に埋まっているので自動で拾う。
"""

from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT = 30


class WpStatsError(RuntimeError):
    pass


class JetpackStats:
    def __init__(self, site_url: str, username: str, app_password: str, site_id: str | None = None):
        self.base = site_url.rstrip("/")
        token = base64.b64encode(f"{username}:{app_password}".encode()).decode()
        self.headers = {
            "Authorization": f"Basic {token}",
            "User-Agent": "blog-report-delivery/1.0",
            "Accept": "application/json",
        }
        self.site_id = site_id or self._discover_site_id()

    # ------------------------------------------------------------------
    def _get(self, url: str) -> dict:
        req = urllib.request.Request(url, headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
                return json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:200]
            raise WpStatsError(f"{exc.code} {url}\n{body}") from exc
        except Exception as exc:  # noqa: BLE001
            raise WpStatsError(f"{url} に接続できませんでした: {exc}") from exc

    def _discover_site_id(self) -> str:
        index = self._get(f"{self.base}/wp-json/jetpack/v4/stats-app")
        for route in index.get("routes", {}):
            m = re.search(r"/stats-app/sites/(\d+)/", route)
            if m:
                return m.group(1)
        raise WpStatsError(
            "JetpackのサイトIDが見つかりません。Jetpackの接続が切れていないか確認してください。"
        )

    def _stats(self, path: str, **params) -> dict:
        url = f"{self.base}/wp-json/jetpack/v4/stats-app/sites/{self.site_id}/stats{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        return self._get(url)

    # ------------------------------------------------------------------
    def collect(self, target_date: str, days_of_history: int = 14) -> dict:
        """target_date（=昨日）を主役に、ブログ側の数字をまとめて返す。"""
        summary = self._stats("")
        stats = summary.get("stats", {})

        visits = self._stats("/visits", unit="day", quantity=days_of_history, stat_fields="views,visitors")
        series = [
            {"date": row[0], "views": row[1], "visitors": row[2]}
            for row in visits.get("data", [])
        ]
        by_date = {row["date"]: row for row in series}
        target = by_date.get(target_date, {})

        try:
            top = self._stats("/top-posts", date=target_date, days=1, max=5)
            top_posts = _flatten_top_posts(top, target_date)
        except WpStatsError:
            top_posts = []

        try:
            ref = self._stats("/referrers", date=target_date, days=1, max=5)
            referrers = _flatten_referrers(ref, target_date)
        except WpStatsError:
            referrers = []

        return {
            "ok": True,
            "date": target_date,
            "views": target.get("views"),
            "visitors": target.get("visitors"),
            "series": series,
            "total_views": stats.get("views"),
            "total_visitors": stats.get("visitors"),
            "posts": stats.get("posts"),
            "views_today": stats.get("views_today"),
            "visitors_today": stats.get("visitors_today"),
            "best_day": stats.get("views_best_day"),
            "best_day_views": stats.get("views_best_day_total"),
            "top_posts": top_posts,
            "referrers": referrers,
        }


def _pick_day(payload: dict, target_date: str) -> dict:
    """WP.com統計は {"days": {"2026-08-13": {...}}} の形で返ってくる。"""
    days = payload.get("days") or {}
    if target_date in days:
        return days[target_date]
    return next(iter(days.values()), {})


def _flatten_top_posts(payload: dict, target_date: str) -> list[dict]:
    day = _pick_day(payload, target_date)
    out = []
    for post in (day.get("postviews") or [])[:5]:
        out.append(
            {
                "title": post.get("title") or "(無題)",
                "views": post.get("views") or 0,
                "url": post.get("href") or "",
            }
        )
    return out


def _flatten_referrers(payload: dict, target_date: str) -> list[dict]:
    day = _pick_day(payload, target_date)
    out = []
    for group in (day.get("groups") or [])[:5]:
        out.append(
            {
                "name": group.get("name") or group.get("group") or "(不明)",
                "views": group.get("total") or group.get("results") or 0,
            }
        )
    return out
