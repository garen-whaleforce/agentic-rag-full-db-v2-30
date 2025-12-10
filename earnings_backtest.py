"""
Earnings Backtest Service

計算 earnings call 前後的股價變化：
- BMO (Before Market Open): 前一交易日收盤 → 當天收盤
- AMC (After Market Close): 當天收盤 → 下一交易日收盤
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import List, Literal, Optional, TypedDict

logger = logging.getLogger(__name__)

# Type definitions
EarningsSession = Literal["BMO", "AMC", "UNKNOWN"]


class EarningsBacktest(TypedDict, total=False):
    """Earnings backtest result structure."""
    earnings_date: str          # 'YYYY-MM-DD'
    session: EarningsSession    # BMO, AMC, or UNKNOWN
    from_date: str              # 比較起始日
    to_date: str                # 比較結束日
    from_close: Optional[float] # 起始收盤價
    to_close: Optional[float]   # 結束收盤價
    change_pct: Optional[float] # 漲跌百分比 (e.g., -0.67 means -0.67%)


def infer_earnings_session_from_transcript(transcript: str) -> EarningsSession:
    """
    從 transcript 內容推斷 earnings call 是盤前 (BMO) 還是盤後 (AMC)。

    規則：
    1. 把 transcript 轉成小寫，掃描全文
    2. 找 "good morning", "good afternoon", "good evening" 第一次出現的位置
    3. 取三者中 index 最小且非 -1 的作為判定依據：
       - good morning → BMO (盤前)
       - good afternoon / good evening → AMC (盤後)
    4. 如果都沒出現 → UNKNOWN
    """
    if not transcript:
        return "UNKNOWN"

    text_lower = transcript.lower()

    # Find first occurrence of each greeting
    idx_morning = text_lower.find("good morning")
    idx_afternoon = text_lower.find("good afternoon")
    idx_evening = text_lower.find("good evening")

    # Collect valid (non -1) indices with their session type
    candidates: List[tuple[int, EarningsSession]] = []
    if idx_morning != -1:
        candidates.append((idx_morning, "BMO"))
    if idx_afternoon != -1:
        candidates.append((idx_afternoon, "AMC"))
    if idx_evening != -1:
        candidates.append((idx_evening, "AMC"))

    if not candidates:
        return "UNKNOWN"

    # Return session type of the earliest occurrence
    candidates.sort(key=lambda x: x[0])
    return candidates[0][1]


def _get_trading_days_around(
    symbol: str,
    target_date: str,
    days_before: int = 5,
    days_after: int = 5,
) -> List[dict]:
    """
    取得指定日期前後的交易日價格資料。

    複用 fmp_client._historical_prices()。
    """
    # Lazy import to avoid circular dependency
    from fmp_client import _historical_prices

    try:
        dt = datetime.fromisoformat(target_date)
    except ValueError:
        try:
            dt = datetime.strptime(target_date, "%Y-%m-%d")
        except ValueError:
            return []

    start = dt - timedelta(days=days_before + 5)  # Extra buffer for weekends/holidays
    end = dt + timedelta(days=days_after + 5)

    return _historical_prices(symbol, start, end)


def get_previous_trading_day(symbol: str, date: str) -> Optional[str]:
    """
    取得指定日期的前一個交易日。

    Returns:
        前一交易日的日期字串 (YYYY-MM-DD)，若找不到回傳 None
    """
    prices = _get_trading_days_around(symbol, date, days_before=10, days_after=0)
    if not prices:
        return None

    # Find the last trading day before the target date
    for p in reversed(prices):
        if p.get("date", "") < date:
            return p.get("date")

    return None


def get_next_trading_day(symbol: str, date: str) -> Optional[str]:
    """
    取得指定日期的下一個交易日。

    Returns:
        下一交易日的日期字串 (YYYY-MM-DD)，若找不到回傳 None
    """
    prices = _get_trading_days_around(symbol, date, days_before=0, days_after=10)
    if not prices:
        return None

    # Find the first trading day after the target date
    for p in prices:
        if p.get("date", "") > date:
            return p.get("date")

    return None


def get_close_price(symbol: str, date: str) -> Optional[float]:
    """
    取得指定 symbol 在指定日期的收盤價。

    Returns:
        收盤價，若該日無資料回傳 None
    """
    prices = _get_trading_days_around(symbol, date, days_before=3, days_after=3)
    if not prices:
        return None

    # Find exact date match
    for p in prices:
        if p.get("date") == date:
            try:
                return float(p.get("close"))
            except (TypeError, ValueError):
                return None

    return None


def compute_earnings_backtest(
    symbol: str,
    earnings_date: str,
    transcript: str,
) -> Optional[EarningsBacktest]:
    """
    計算 earnings call 的回測資訊。

    Args:
        symbol: 股票代號
        earnings_date: Earnings call 日期 (YYYY-MM-DD)
        transcript: Earnings call 全文

    Returns:
        EarningsBacktest 結構，包含：
        - earnings_date: 原始日期
        - session: BMO/AMC/UNKNOWN
        - from_date/to_date: 比較的兩個日期
        - from_close/to_close: 兩個日期的收盤價
        - change_pct: 漲跌百分比
    """
    if not symbol or not earnings_date:
        return None

    try:
        # 檢查日期格式
        dt = datetime.fromisoformat(earnings_date[:10])
        earnings_date = dt.strftime("%Y-%m-%d")
    except ValueError:
        logger.warning(f"Invalid earnings_date format: {earnings_date}")
        return None

    # 1. 推斷 session
    session = infer_earnings_session_from_transcript(transcript or "")

    # 2. 根據 session 決定比較日期
    if session == "BMO":
        # 盤前：前一交易日收盤 → 當天收盤
        from_date = get_previous_trading_day(symbol, earnings_date)
        to_date = earnings_date

        # 如果 earnings_date 不是交易日，找最近的交易日
        if from_date and not get_close_price(symbol, to_date):
            # 嘗試找 earnings_date 當天或之後最近的交易日
            next_day = get_next_trading_day(symbol, from_date)
            if next_day and next_day >= earnings_date:
                to_date = next_day
    else:
        # 盤後或 UNKNOWN：當天收盤 → 下一交易日收盤
        from_date = earnings_date
        to_date = get_next_trading_day(symbol, earnings_date)

        # 如果 earnings_date 不是交易日，調整
        if not get_close_price(symbol, from_date):
            prev_day = get_previous_trading_day(symbol, earnings_date)
            if prev_day:
                from_date = prev_day
                to_date = get_next_trading_day(symbol, from_date)

    if not from_date or not to_date:
        logger.warning(f"Could not determine trading days for {symbol} around {earnings_date}")
        return EarningsBacktest(
            earnings_date=earnings_date,
            session=session,
            from_date=from_date or "",
            to_date=to_date or "",
            from_close=None,
            to_close=None,
            change_pct=None,
        )

    # 3. 取得收盤價
    from_close = get_close_price(symbol, from_date)
    to_close = get_close_price(symbol, to_date)

    # 4. 計算漲跌百分比
    change_pct: Optional[float] = None
    if from_close is not None and to_close is not None and from_close != 0:
        change_pct = round((to_close - from_close) / from_close * 100, 2)

    return EarningsBacktest(
        earnings_date=earnings_date,
        session=session,
        from_date=from_date,
        to_date=to_date,
        from_close=round(from_close, 2) if from_close is not None else None,
        to_close=round(to_close, 2) if to_close is not None else None,
        change_pct=change_pct,
    )


# ============================================================================
# T+30 Trading Days Backtest Functions
# ============================================================================

class EarningsBacktestT30(TypedDict, total=False):
    """Earnings backtest result structure for T+30 trading days."""
    earnings_date: str          # 'YYYY-MM-DD'
    session: EarningsSession    # BMO, AMC, or UNKNOWN
    from_date: str              # 起始日 (event day or next trading day)
    to_date: str                # T+30 結束日
    from_close: Optional[float] # 起始收盤價
    to_close: Optional[float]   # T+30 收盤價
    change_pct: Optional[float] # T+30 漲跌百分比
    trading_days: int           # 實際交易日數


def _get_trading_days_forward(
    symbol: str,
    start_date: str,
    days_forward: int = 35,
) -> List[dict]:
    """
    取得指定日期之後的交易日價格資料。

    Args:
        symbol: 股票代號
        start_date: 起始日期 (YYYY-MM-DD)
        days_forward: 需要往後取幾天的資料 (預設 35，確保有足夠的 30 個交易日)

    Returns:
        按日期升序排列的價格列表
    """
    from fmp_client import _historical_prices

    try:
        dt = datetime.fromisoformat(start_date)
    except ValueError:
        try:
            dt = datetime.strptime(start_date, "%Y-%m-%d")
        except ValueError:
            return []

    # 往後取足夠多的日曆天 (考慮週末和假日，大約需要 1.5x)
    start = dt - timedelta(days=5)  # 往前幾天確保能找到起始點
    end = dt + timedelta(days=days_forward + 15)  # 額外 buffer

    return _historical_prices(symbol, start, end)


def compute_t30_return(
    symbol: str,
    earnings_date: str,
    transcript: str = "",
    holding_days: int = 30,
) -> Optional[EarningsBacktestT30]:
    """
    計算 T+30 trading days 的報酬。

    Args:
        symbol: 股票代號
        earnings_date: Earnings call 日期 (YYYY-MM-DD)
        transcript: Earnings call 全文 (用於推斷 BMO/AMC)
        holding_days: 持有交易日數 (預設 30)

    Returns:
        EarningsBacktestT30 結構，包含：
        - earnings_date: 原始日期
        - session: BMO/AMC/UNKNOWN
        - from_date: 進場日
        - to_date: T+30 出場日
        - from_close/to_close: 兩個日期的收盤價
        - change_pct: T+30 漲跌百分比
        - trading_days: 實際持有交易日數
    """
    if not symbol or not earnings_date:
        return None

    try:
        dt = datetime.fromisoformat(earnings_date[:10])
        earnings_date = dt.strftime("%Y-%m-%d")
    except ValueError:
        logger.warning(f"Invalid earnings_date format: {earnings_date}")
        return None

    # 1. 推斷 session
    session = infer_earnings_session_from_transcript(transcript or "")

    # 2. 取得價格資料
    prices = _get_trading_days_forward(symbol, earnings_date, days_forward=holding_days + 20)
    if not prices:
        logger.warning(f"No price data for {symbol} around {earnings_date}")
        return EarningsBacktestT30(
            earnings_date=earnings_date,
            session=session,
            from_date="",
            to_date="",
            from_close=None,
            to_close=None,
            change_pct=None,
            trading_days=0,
        )

    # 3. 找到進場日 (from_date)
    # BMO: 用 earnings_date 當天收盤價作為進場價
    # AMC: 用 earnings_date 下一個交易日收盤價作為進場價
    from_date = None
    from_idx = None

    if session == "BMO":
        # BMO: 找 earnings_date 當天或之後最近的交易日
        for i, p in enumerate(prices):
            if p.get("date", "") >= earnings_date:
                from_date = p.get("date")
                from_idx = i
                break
    else:
        # AMC or UNKNOWN: 找 earnings_date 之後的第一個交易日
        for i, p in enumerate(prices):
            if p.get("date", "") > earnings_date:
                from_date = p.get("date")
                from_idx = i
                break

    if from_date is None or from_idx is None:
        logger.warning(f"Could not find entry date for {symbol} around {earnings_date}")
        return EarningsBacktestT30(
            earnings_date=earnings_date,
            session=session,
            from_date="",
            to_date="",
            from_close=None,
            to_close=None,
            change_pct=None,
            trading_days=0,
        )

    # 4. 找到 T+30 出場日 (往後 30 個交易日)
    to_idx = from_idx + holding_days
    if to_idx >= len(prices):
        to_idx = len(prices) - 1  # 用最後可用的日期
        logger.debug(f"Not enough trading days for {symbol}, using {to_idx - from_idx} days instead of {holding_days}")

    to_date = prices[to_idx].get("date", "")
    actual_days = to_idx - from_idx

    # 5. 取得收盤價
    try:
        from_close = float(prices[from_idx].get("close"))
    except (TypeError, ValueError):
        from_close = None

    try:
        to_close = float(prices[to_idx].get("close"))
    except (TypeError, ValueError):
        to_close = None

    # 6. 計算漲跌百分比
    change_pct: Optional[float] = None
    if from_close is not None and to_close is not None and from_close != 0:
        change_pct = round((to_close - from_close) / from_close * 100, 2)

    return EarningsBacktestT30(
        earnings_date=earnings_date,
        session=session,
        from_date=from_date,
        to_date=to_date,
        from_close=round(from_close, 2) if from_close is not None else None,
        to_close=round(to_close, 2) if to_close is not None else None,
        change_pct=change_pct,
        trading_days=actual_days,
    )


def compute_t30_win_rate(
    results: List[dict],
    signal_col: str = "predicted",
    direction_col: str = "direction",
    actual_col: str = "t30_change_pct",
) -> dict:
    """
    根據預測方向與實際 T+30 報酬，計算勝率。

    Args:
        results: 結果列表，每個元素需包含 signal_col 和 actual_col
        signal_col: 預測方向欄位名稱 (Bullish/Bearish/Neutral 或 UP/DOWN/NEUTRAL)
        direction_col: Direction score 欄位名稱 (0-10)
        actual_col: 實際 T+30 報酬欄位名稱 (百分比)

    Returns:
        dict 包含:
        - total: 總樣本數
        - traded: 有方向性預測的樣本數
        - correct: 正確預測數
        - wrong: 錯誤預測數
        - win_rate: 勝率
        - skip: 中性預測數
    """
    total = len(results)
    correct = 0
    wrong = 0
    skip = 0

    for r in results:
        signal = str(r.get(signal_col, "")).upper()
        direction = r.get(direction_col)
        actual = r.get(actual_col)

        if actual is None:
            skip += 1
            continue

        # 將 direction score 轉換為信號 (如果 signal 是 N/A)
        if signal in ("N/A", "UNKNOWN", "", "NONE") and direction is not None:
            try:
                d = int(direction)
                if d <= 3:
                    signal = "DOWN"
                elif d >= 7:
                    signal = "UP"
                else:
                    signal = "NEUTRAL"
            except (TypeError, ValueError):
                pass

        # 判斷正確/錯誤
        if signal in ("UP", "BULLISH"):
            if actual > 0:
                correct += 1
            else:
                wrong += 1
        elif signal in ("DOWN", "BEARISH"):
            if actual < 0:
                correct += 1
            else:
                wrong += 1
        else:
            # Neutral 或無法判斷
            skip += 1

    traded = correct + wrong
    win_rate = (correct / traded * 100) if traded > 0 else 0.0

    return {
        "total": total,
        "traded": traded,
        "correct": correct,
        "wrong": wrong,
        "win_rate": round(win_rate, 2),
        "skip": skip,
    }
