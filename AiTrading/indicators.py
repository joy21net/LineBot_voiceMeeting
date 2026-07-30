import pandas as pd

def calculate_ichimoku(df: pd.DataFrame, conversion_period=9, base_period=26, lagging_period=52, displacement=26):
    """
    DataFrame에 일목균형표 지표를 계산하여 추가합니다.
    :param df: OHLCV 데이터를 포함하는 pandas DataFrame (High, Low, Close 컬럼 필수)
    :param conversion_period: 전환선 계산 기간 (기본값: 9)
    :param base_period: 기준선 계산 기간 (기본값: 26)
    :param lagging_period: 후행스팬 계산 기간 (기본값: 52)
    :param displacement: 선행스팬 이동 기간 (기본값: 26)
    :return: 일목균형표 지표가 추가된 DataFrame
    """

    # 전환선 (Conversion Line): (과거 N일간의 최고가 + 과거 N일간의 최저가) / 2
    df["conversion_line"] = (df["High"].rolling(window=conversion_period).max() + \
                             df["Low"].rolling(window=conversion_period).min()) / 2

    # 기준선 (Base Line): (과거 M일간의 최고가 + 과거 M일간의 최저가) / 2
    df["base_line"] = (df["High"].rolling(window=base_period).max() + \
                       df["Low"].rolling(window=base_period).min()) / 2

    # 선행스팬 1 (Leading Span 1): (전환선 + 기준선) / 2를 N일 앞으로 이동
    df["leading_span_1"] = ((df["conversion_line"] + df["base_line"]) / 2).shift(displacement)

    # 선행스팬 2 (Leading Span 2): (과거 P일간의 최고가 + 과거 P일간의 최저가) / 2를 N일 앞으로 이동
    df["leading_span_2"] = ((df["High"].rolling(window=lagging_period).max() + \
                             df["Low"].rolling(window=lagging_period).min()) / 2).shift(displacement)

    # 후행스팬 (Lagging Span): 현재 종가를 N일 뒤로 이동
    df["lagging_span"] = df["Close"].shift(-displacement)

    return df
