"""Known exchange notices (static registry, Day 8).

FinAgent has no live exchange-notice feed yet, so stocks whose
listing status is a matter of public record are carried here
as a small, sourced registry -- the same role a notice feed
would play, without inventing a feed that does not exist.

Rules for adding an entry: the delisting / suspension must be
confirmed by an exchange decision or a company announcement,
with the decision date, last trading day and source recorded
below. Never add an entry from memory, and never infer a
delisting from a missing quote -- a missing quote is
``unavailable``, not evidence of delisting.

Current entries (verified 2026-11-21 against the cited
source; see also backend/app/eval/cases.json, case E20):

- 002731.SZ 萃华退: SZSE termination decision 2026-10-15,
  last trading day 2026-11-12, for failure to disclose the
  2025 annual report on time.
"""

from __future__ import annotations

DELISTED_STOCKS: dict[str, dict[str, str]] = {
    "002731.SZ": {
        "symbol": "002731.SZ",
        "name": "萃华退",
        "company": "沈阳萃华金银珠宝股份有限公司",
        "decision": "2026-10-15 深交所《关于沈阳萃华金银珠宝股份有限公司股票终止上市的决定》",
        "decision_date": "2026-10-15",
        "last_trading_day": "2026-11-12",
        "reason": "未在法定期限内披露2025年年度报告",
        "source": "公司公告（2026-11-11），经21财经/新浪财经报道",
        "source_url": (
            "https://finance.sina.cn/stock/ssgs/2026-11-11/"
            "detail-iniykkpz2303978.d.html"
        ),
    },
}


def delisting_notice(symbol: str) -> dict[str, str] | None:
    """The delisting notice for ``symbol``, or None when the
    stock is not in the registry. A missing entry means
    "no delisting on record", never "listed and trading"."""
    if not symbol:
        return None
    entry = DELISTED_STOCKS.get(symbol.strip().upper())
    return dict(entry) if entry else None
