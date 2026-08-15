"""集めた数字を1通のHTMLメールに組み立てて、Gmailから自分宛てに送る。

送信まわりはニュース配信（unified_news_collector.py）と同じ作りにしてある。
  - Gmail の SMTP + アプリパスワード（config_unified.json の email_settings を共用）
  - 3回までリトライ

HTMLはGmailのアプリで崩れないよう、table と inline style だけで作る。
flex も grid も使わない（Gmailは対応していない）。
"""

from __future__ import annotations

import html
import smtplib
import time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

BG = "#f4f6f8"
CARD = "#ffffff"
INK = "#1f2933"
MUTED = "#6b7280"
LINE = "#e5e7eb"
ACCENT = "#2563eb"
UP = "#059669"
DOWN = "#dc2626"


# 枠が落ちたときに「で、何をすればいいのか」を1行で出すための対応表。
# Cookieやログインは時間が経てば必ず切れるので、原因ではなく**次の一手**を書く。
FIX_HINTS = {
    "blog": "WordPressのアプリパスワードを作り直すか、Jetpackの接続を確認してください。",
    "note": "dual_draft_poster/.env の NOTE_COOKIE_STRING をブラウザから取り直してください。",
    "substack": "dual_draft_poster/.env の SUBSTACK_COOKIES_STRING をブラウザから取り直してください。",
    "adsense": "Chromeで https://adsense.google.com/ にログインし直してください。",
    "moshimo": "Chromeで https://af.moshimo.com/ にログインし直してください。",
}

SOURCE_LABELS = {
    "blog": "ブログ",
    "note": "note",
    "substack": "Substack",
    "adsense": "AdSense",
    "moshimo": "もしもアフィリエイト",
}


def _esc(text) -> str:
    return html.escape(str(text if text is not None else ""))


def _num(value, suffix: str = "") -> str:
    if value is None:
        return "—"
    if isinstance(value, (int, float)):
        return f"{value:,.0f}{suffix}"
    return f"{value}{suffix}"


def _delta(current, previous) -> str:
    """前日比を「+12 (+4%)」の形にする。比較できなければ空文字。"""
    if current is None or previous is None:
        return ""
    diff = current - previous
    if diff == 0:
        return f'<span style="color:{MUTED};font-size:13px;">±0</span>'
    rate = f" ({diff / abs(previous) * 100:+.0f}%)" if previous else ""
    color = UP if diff > 0 else DOWN
    return (
        f'<span style="color:{color};font-size:13px;font-weight:600;">{diff:+,}{rate}</span>'
    )


# ---------------------------------------------------------------------------
def _section(title: str, body: str, note: str = "") -> str:
    sub = f'<div style="color:{MUTED};font-size:12px;margin-top:2px;">{note}</div>' if note else ""
    return f"""
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
           style="background:{CARD};border:1px solid {LINE};border-radius:12px;margin:0 0 16px 0;">
      <tr><td style="padding:18px 18px 8px 18px;">
        <div style="font-size:16px;font-weight:700;color:{INK};">{title}</div>{sub}
      </td></tr>
      <tr><td style="padding:0 18px 18px 18px;">{body}</td></tr>
    </table>"""


def _kpi_row(items: list[tuple[str, str, str]]) -> str:
    """[(見出し, 数字, 補足)] を横並びのKPIにする。"""
    cells = []
    width = 100 // max(len(items), 1)
    for label, value, extra in items:
        cells.append(
            f'<td width="{width}%" valign="top" style="padding:6px 8px;">'
            f'<div style="color:{MUTED};font-size:12px;">{label}</div>'
            f'<div style="color:{INK};font-size:24px;font-weight:700;line-height:1.25;">{value}</div>'
            f'<div style="margin-top:2px;">{extra}</div></td>'
        )
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>{"".join(cells)}</tr></table>'


def _ranking(rows: list[dict], value_key: str = "views", unit: str = "PV") -> str:
    if not rows:
        return f'<div style="color:{MUTED};font-size:13px;padding:4px 8px;">この日の記事別データはありません。</div>'
    out = []
    for i, row in enumerate(rows, 1):
        title = _esc(row.get("title", ""))
        if len(title) > 46:
            title = title[:46] + "…"
        url = row.get("url") or ""
        link = f'<a href="{_esc(url)}" style="color:{INK};text-decoration:none;">{title}</a>' if url else title
        likes = row.get("likes")
        extra = f'<span style="color:{MUTED};font-size:12px;">　♡{likes}</span>' if likes else ""
        out.append(
            f'<tr><td style="padding:6px 8px;border-top:1px solid {LINE};font-size:13px;color:{INK};">'
            f'<span style="color:{MUTED};">{i}.</span> {link}{extra}</td>'
            f'<td align="right" style="padding:6px 8px;border-top:1px solid {LINE};font-size:13px;'
            f'font-weight:700;color:{INK};white-space:nowrap;">{_num(row.get(value_key))} {unit}</td></tr>'
        )
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{"".join(out)}</table>'


def _spark(series: list[dict], target_date: str) -> str:
    """直近の日別PVを、幅を変えた棒（td の background）で並べる。画像を使わない。"""
    # 当日ぶんはまだ集計途中で、必ず低く出て「急落した」ように見えるので落とす。
    series = [row for row in series if row.get("date", "") <= target_date]
    if not series:
        return ""
    tail = series[-14:]
    top = max((row.get("views") or 0) for row in tail) or 1
    out = []
    for row in tail:
        views = row.get("views") or 0
        width = max(int(views / top * 100), 2)
        is_target = row["date"] == target_date
        color = ACCENT if is_target else "#c7d2fe"
        label_color = INK if is_target else MUTED
        out.append(
            f'<tr><td width="78" style="font-size:11px;color:{label_color};padding:2px 6px 2px 8px;white-space:nowrap;">'
            f'{row["date"][5:]}</td>'
            f'<td style="padding:2px 8px 2px 0;">'
            f'<table role="presentation" width="{width}%" cellpadding="0" cellspacing="0"><tr>'
            f'<td style="background:{color};height:10px;border-radius:5px;font-size:0;line-height:0;">&nbsp;</td>'
            f"</tr></table></td>"
            f'<td align="right" width="52" style="font-size:11px;color:{label_color};padding:2px 8px;white-space:nowrap;">'
            f"{views:,}</td></tr>"
        )
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{"".join(out)}</table>'


def _error_box(message: str, source: str = "") -> str:
    hint = FIX_HINTS.get(source)
    hint_html = (
        f'<div style="margin-top:6px;color:{INK};font-size:13px;font-weight:600;">→ {_esc(hint)}</div>'
        if hint
        else ""
    )
    return (
        f'<div style="background:#fef2f2;border:1px solid #fecaca;border-radius:8px;'
        f'padding:10px 12px;color:{DOWN};font-size:13px;">取得できませんでした: {_esc(message)}'
        f"{hint_html}</div>"
    )


def _alert_banner(failed: list[str]) -> str:
    """落ちた枠があることを、メールを開いた瞬間に分かる位置で知らせる。

    もしもやAdSenseのログインは黙って切れるので、下のほうの小さな赤枠だけだと見落とす。
    """
    if not failed:
        return ""
    rows = "".join(
        f'<div style="margin-top:6px;font-size:13px;color:#7c2d12;">'
        f'<strong>{_esc(SOURCE_LABELS.get(key, key))}</strong> … {_esc(FIX_HINTS.get(key, ""))}</div>'
        for key in failed
    )
    return f"""
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
           style="background:#fffbeb;border:1px solid #fcd34d;border-radius:12px;margin:0 0 16px 0;">
      <tr><td style="padding:14px 18px;">
        <div style="font-size:15px;font-weight:700;color:#92400e;">
          ⚠️ {len(failed)}件の数字が取れませんでした</div>
        {rows}
      </td></tr>
    </table>"""


# ---------------------------------------------------------------------------
def build_html(data: dict) -> str:
    target = data["date"]
    blog = data.get("blog") or {}
    note = data.get("note") or {}
    substack = data.get("substack") or {}
    adsense = data.get("adsense") or {}
    moshimo = data.get("moshimo") or {}
    moshimo_day = moshimo.get("day") or {}
    moshimo_month = moshimo.get("month") or {}
    prev = data.get("previous") or {}
    # 見出しに出すブログ名は config.json の wordpress.label から来る（未設定なら「ブログ」だけ）。
    blog_title = data.get("blog_label") or "ブログ"
    # 見出しも上部タイルも、設定した媒体のぶんだけ出す。
    pv_names = [
        name
        for name, src in ((blog_title, blog), ("note", note), ("Substack", substack))
        if not src.get("disabled")
    ]

    total_pv = sum(
        v for v in (blog.get("views"), note.get("views"), substack.get("views")) if isinstance(v, int)
    )
    prev_total = prev.get("total_pv")
    earnings = adsense.get("yesterday")
    moshimo_yen = moshimo_day.get("results_yen") if moshimo.get("ok") else None

    parts = [
        f"""
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
           style="background:{ACCENT};border-radius:12px;margin:0 0 16px 0;">
      <tr><td style="padding:20px 18px;">
        <div style="color:#dbeafe;font-size:12px;letter-spacing:.04em;">{_esc(target)} の実績</div>
        <div style="color:#ffffff;font-size:15px;font-weight:700;margin-top:2px;">{_esc("・".join(pv_names))} 日次レポート</div>
      </td></tr>
    </table>""",
        _alert_banner(
            [key for key in ("blog", "note", "substack", "adsense", "moshimo")
             if not (data.get(key) or {}).get("ok")
             and not (data.get(key) or {}).get("disabled")]
        ),
        _section(
            "きのうの合計",
            _kpi_row(
                [
                    tile
                    for tile, disabled in (
                        (
                            (
                                f"合計PV（{len(pv_names)}媒体）" if len(pv_names) > 1 else "PV",
                                _num(total_pv),
                                _delta(total_pv, prev_total),
                            ),
                            not pv_names,
                        ),
                        (
                            (
                                "AdSense",
                                ("¥" + _num(earnings)) if earnings is not None else "—",
                                _delta(earnings, prev.get("adsense_yesterday")),
                            ),
                            adsense.get("disabled"),
                        ),
                        (
                            (
                                "もしも（発生）",
                                ("¥" + _num(moshimo_yen)) if moshimo_yen is not None else "—",
                                _delta(moshimo_yen, prev.get("moshimo_results_yen")),
                            ),
                            moshimo.get("disabled"),
                        ),
                    )
                    if not disabled
                ]
            ),
            "前日比は、このレポートが前日に記録した数字との差です。",
        ),
    ]

    # --- ブログ -------------------------------------------------------
    if blog.get("ok"):
        body = _kpi_row(
            [
                ("PV", _num(blog.get("views")), _delta(blog.get("views"), prev.get("blog_views"))),
                ("訪問者", _num(blog.get("visitors")), ""),
                ("累計PV", _num(blog.get("total_views")), ""),
            ]
        )
        body += f'<div style="margin-top:14px;color:{MUTED};font-size:12px;padding:0 8px 6px 8px;">直近14日のPV</div>'
        body += _spark(blog.get("series") or [], target)
        body += f'<div style="margin-top:14px;color:{MUTED};font-size:12px;padding:0 8px;">よく読まれた記事</div>'
        body += _ranking(blog.get("top_posts") or [])
        refs = blog.get("referrers") or []
        if refs:
            body += f'<div style="margin-top:14px;color:{MUTED};font-size:12px;padding:0 8px;">流入元</div>'
            body += _ranking(
                [{"title": r["name"][:40], "views": r["views"]} for r in refs], unit="件"
            )
        parts.append(_section(blog_title, body, "Jetpack統計より"))
    elif not blog.get("disabled"):
        parts.append(_section(blog_title, _error_box(blog.get("error", "不明なエラー"), "blog")))

    # --- note ---------------------------------------------------------
    if note.get("ok"):
        body = _kpi_row(
            [
                ("ビュー", _num(note.get("views")), _delta(note.get("views"), prev.get("note_views"))),
                ("スキ", _num(note.get("likes")), ""),
                ("フォロワー", _num(note.get("followers")), _delta(note.get("followers"), prev.get("note_followers"))),
            ]
        )
        if note.get("week_views") is not None:
            body += (
                f'<div style="margin-top:10px;padding:0 8px;color:{MUTED};font-size:12px;">'
                f'直近7日のビュー {_num(note["week_views"])} ／ 公開記事 {_num(note.get("posts"))} 本</div>'
            )
        body += f'<div style="margin-top:14px;color:{MUTED};font-size:12px;padding:0 8px;">よく読まれた記事</div>'
        body += _ranking(note.get("top_posts") or [])
        parts.append(_section("note", body))
    elif not note.get("disabled"):
        parts.append(_section("note", _error_box(note.get("error", "不明なエラー"), "note")))

    # --- Substack -----------------------------------------------------
    if substack.get("ok"):
        views = substack.get("views")
        body = _kpi_row(
            [
                (
                    "ビュー",
                    _num(views) if views is not None else "—",
                    "" if views is not None else f'<span style="color:{MUTED};font-size:12px;">明日から差分が出ます</span>',
                ),
                ("累計ビュー", _num(substack.get("cumulative_views")), ""),
                ("購読者", _num(substack.get("subscribers")), ""),
            ]
        )
        published = substack.get("published_on_target") or []
        if published:
            body += (
                f'<div style="margin-top:12px;padding:0 8px;color:{MUTED};font-size:12px;">'
                f"この日に公開した記事 {len(published)} 本</div>"
            )
            body += _ranking(published)
        body += (
            f'<div style="margin-top:10px;padding:0 8px;color:{MUTED};font-size:12px;">'
            f'公開記事 {_num(substack.get("posts"))} 本</div>'
        )
        parts.append(_section("Substack", body, "日別APIが開けないため、累計ビューの前日差を1日ぶんとして出しています"))
    elif not substack.get("disabled"):
        parts.append(_section("Substack", _error_box(substack.get("error", "不明なエラー"), "substack")))

    # --- 収益 ---------------------------------------------------------
    if adsense.get("ok"):
        body = _kpi_row(
            [
                ("昨日", "¥" + _num(adsense.get("yesterday")), _delta(adsense.get("yesterday"), prev.get("adsense_yesterday"))),
                ("今月", "¥" + _num(adsense.get("this_month")), ""),
                (
                    "残高",
                    "¥" + _num(adsense.get("balance")),
                    _delta(adsense.get("balance"), prev.get("adsense_balance")),
                ),
            ]
        )
        body += (
            f'<div style="margin-top:12px;padding:8px;border-top:1px solid {LINE};color:{MUTED};font-size:12px;">'
            f'本日ここまで ¥{_num(adsense.get("today"))}　／　過去7日 ¥{_num(adsense.get("last_7_days"))}'
            f'　／　前回の支払い ¥{_num(adsense.get("last_payment"))}</div>'
        )
        parts.append(_section("収益（Google AdSense）", body, "AdSenseホームの推定収益額"))
    elif not adsense.get("disabled"):
        parts.append(_section("収益（Google AdSense）", _error_box(adsense.get("error", "不明なエラー"), "adsense")))

    # --- もしもアフィリエイト ---------------------------------------
    if moshimo.get("ok"):
        body = _kpi_row(
            [
                (
                    "発生報酬",
                    "¥" + _num(moshimo_day.get("results_yen")),
                    f'<span style="color:{MUTED};font-size:12px;">{_num(moshimo_day.get("results"))} 件</span>',
                ),
                (
                    "確定報酬",
                    "¥" + _num(moshimo_day.get("reward_yen")),
                    f'<span style="color:{MUTED};font-size:12px;">{_num(moshimo_day.get("approved"))} 件</span>',
                ),
                (
                    "クリック",
                    _num(moshimo_day.get("clicks")),
                    _delta(moshimo_day.get("clicks"), prev.get("moshimo_clicks")),
                ),
            ]
        )
        body += (
            f'<div style="margin-top:12px;padding:8px;border-top:1px solid {LINE};color:{MUTED};font-size:12px;">'
            f'今月 発生 ¥{_num(moshimo_month.get("results_yen"))}（{_num(moshimo_month.get("results"))}件）'
            f'　／　確定 ¥{_num(moshimo_month.get("approved_yen"))}'
            f'　／　クリック {_num(moshimo_month.get("clicks"))}</div>'
        )
        if moshimo.get("total_approved_yen") is not None or moshimo.get("pending_transfer_yen") is not None:
            body += (
                f'<div style="padding:0 8px 8px 8px;color:{MUTED};font-size:12px;">'
                f'累計承認額 ¥{_num(moshimo.get("total_approved_yen"))}'
                f'　／　振込予定 ¥{_num(moshimo.get("pending_transfer_yen"))}</div>'
            )
        series = moshimo.get("series") or []
        earned_days = [row for row in series if (row.get("results_yen") or 0) > 0 and row["date"] <= target]
        if earned_days:
            body += f'<div style="margin-top:8px;color:{MUTED};font-size:12px;padding:0 8px;">今月、成果が出た日</div>'
            body += _ranking(
                [
                    {"title": row["date"], "views": row["results_yen"]}
                    for row in sorted(earned_days, key=lambda r: r["results_yen"], reverse=True)[:5]
                ],
                unit="円",
            )
        parts.append(
            _section(
                "収益（もしもアフィリエイト）",
                body,
                "発生＝その日に出た成果、確定＝広告主が承認した金額。成果の反映に最大48時間かかることがあります",
            )
        )
    elif not moshimo.get("disabled"):
        parts.append(_section("収益（もしもアフィリエイト）", _error_box(moshimo.get("error", "不明なエラー"), "moshimo")))

    footer = (
        f'<div style="color:{MUTED};font-size:11px;text-align:center;padding:8px 0 24px 0;">'
        f"日次レポート ／ 生成 {_esc(data.get('generated_at', ''))}</div>"
    )

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>日次レポート {_esc(target)}</title></head>
<body style="margin:0;padding:0;background:{BG};">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{BG};">
    <tr><td align="center" style="padding:16px 12px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
             style="max-width:600px;font-family:-apple-system,'Hiragino Sans','Helvetica Neue',sans-serif;">
        <tr><td>{''.join(parts)}{footer}</td></tr>
      </table>
    </td></tr>
  </table>
</body></html>"""


# ---------------------------------------------------------------------------
def send_mail(subject: str, html_body: str, settings: dict, max_retries: int = 3) -> bool:
    sender = settings["sender_email"]
    password = settings["sender_password"]
    receiver = settings["receiver_email"]
    server_host = settings.get("smtp_server", "smtp.gmail.com")
    port = settings.get("smtp_port", 587)

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"Blog Daily Report <{sender}>"
    msg["To"] = receiver
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    for attempt in range(1, max_retries + 1):
        try:
            with smtplib.SMTP(server_host, port, timeout=30) as server:
                server.ehlo()
                server.starttls()
                server.login(sender, password)
                server.sendmail(sender, receiver, msg.as_string())
            return True
        except Exception as exc:  # noqa: BLE001
            print(f"  メール送信に失敗 ({attempt}/{max_retries}): {exc}")
            if attempt < max_retries:
                time.sleep(5 * attempt)
    return False
