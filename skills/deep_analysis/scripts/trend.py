"""
趋势分析 — 销售趋势、移动平均、线性回归、变化率
提取自 modules/analysis.py 的 analyze_sales_trend
"""
import pandas as pd
import numpy as np
from scipy import stats


def analyze_sales_trend(rank_df, item_name, threshold=0.5):
    """
    对单个商品的销售序列做趋势分析。

    Args:
        rank_df: 包含 '销售数量' 列的 DataFrame（按时间排序）
        item_name: 商品名称
        threshold: 显著变化阈值 (0~1)

    Returns:
        dict with trend, confidence, total_change, avg_daily_change
    """
    if len(rank_df) < 3:
        return {
            'item_name': item_name,
            'trend': '数据不足',
            'confidence': None,
            'total_change': None,
            'avg_daily_change': None
        }

    sales = rank_df['销售数量'].values
    ma = pd.Series(sales).rolling(window=3, min_periods=1).mean().values
    slope, _, r_value, _, _ = stats.linregress(range(len(sales)), sales)
    r_squared = r_value ** 2

    total_change = (sales[-1] - sales[0]) / sales[0] if sales[0] != 0 else 0
    daily_changes = np.diff(sales) / np.where(sales[:-1] != 0, sales[:-1], np.nan)
    avg_daily_change = np.nanmean(daily_changes)

    result = {
        'item_name': item_name,
        'trend': None,
        'confidence': r_squared,
        'total_change': total_change,
        'avg_daily_change': avg_daily_change
    }

    if abs(total_change) > threshold:
        result['trend'] = '增长' if total_change > 0 else '下降'
    else:
        result['trend'] = '无显著变化'

    return result


def monthly_revenue_trend(sales_detail_df):
    """
    月度销售额趋势 — 含环比增长率和线性趋势。

    Returns:
        DataFrame with 月份, 销售额, 环比增长率, 趋势值
    """
    df = sales_detail_df.copy()
    df['日期'] = pd.to_datetime(df['日期'])
    df['月份'] = df['日期'].dt.to_period('M')

    monthly = df.groupby('月份')['实收金额'].sum().reset_index()
    monthly['环比增长率'] = monthly['实收金额'].pct_change() * 100
    monthly['月份序数'] = range(len(monthly))

    # 线性趋势
    coefs = np.polyfit(monthly['月份序数'], monthly['实收金额'], 1)
    monthly['趋势值'] = np.polyval(coefs, monthly['月份序数'])

    return monthly


def weekday_pattern(sales_detail_df):
    """
    星期几销售模式分析。

    Returns:
        DataFrame with 星期, 日均销售, 天数, 占比
    """
    df = sales_detail_df.copy()
    df['日期'] = pd.to_datetime(df['日期'])
    df['星期'] = df['日期'].dt.day_of_week
    df['星期名'] = df['星期'].map({
        0: '周一', 1: '周二', 2: '周三', 3: '周四',
        4: '周五', 5: '周六', 6: '周日'
    })

    pattern = df.groupby(['星期', '星期名']).agg(
        日均销售=('实收金额', 'mean'),
        总销售=('实收金额', 'sum'),
        天数=('实收金额', 'count')
    ).reset_index().sort_values('星期')

    total = pattern['总销售'].sum()
    pattern['占比'] = (pattern['总销售'] / total * 100).round(1)

    return pattern
