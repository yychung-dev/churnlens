"""
check_report_numbers.py — 以 mart 層四張 CSV 重算 README、決策備忘錄與簡報引用的數字,逐項比對。

用途
----
文件(README.zh-TW.md、reports/churnlens_decision_memo.zh-TW.md、reports/churnlens_presentation.zh-TW.pdf)
引用的每一個數字,都應能從 data/processed/ 的 mart 層重算出來。英文版(README.md、reports/churnlens_decision_memo.md、
reports/churnlens_presentation.pdf)的數字與中文版逐字相同(決策日誌 [M8-13]),因此本程式的核對結果同時適用於英文版。本程式做兩類核對:

  (A) 文件數字:以表 1(客戶層級表)重算文件中引用的數字,與文件寫的值比對(依文件顯示的位數四捨五入後比較)。
  (B) 表間一致:表 2(12 格矩陣)、表 3(四個策略區)、表 4(名單方案總表)的每一格,與表 1 重算值相減,差值必須為 0。

任一項不符即列出,並以非零結束碼結束(供 src/run_pipeline.py 在排程中判斷失敗)。

執行
----
    python3 -m src.check_report_numbers            # 在 repo 根目錄執行
    python3 -m src.check_report_numbers --verbose  # 同時列出通過的項目

輸入
----
    data/processed/mart_customer_segments.csv  表 1:一列一位客戶
    data/processed/mart_matrix_cells.csv       表 2:一列一格(風險層 × 價值層)
    data/processed/mart_zone_summary.csv       表 3:一列一個策略區
    data/processed/mart_action_list.csv        表 4:一列一個名單方案

設計原則
--------
  - 所有中間量以未四捨五入的值計算,只在與文件比對時依文件的顯示位數四捨五入(決策日誌 [M3-5]、[M8-8])。
  - 文件值直接寫在 check_documents 每一項核對的第二個參數,各段註解標明文件位置;文件改數字時同步改這裡,讓「文件寫了什麼」有程式可對照。
  - 不連資料庫:mart 層 CSV 是文件唯一的數字來源(決策日誌 [M8-5]),核對只讀 CSV。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

PROCESSED = Path("data/processed")

# ---------------------------------------------------------------------------
# 讀取 mart 層
# ---------------------------------------------------------------------------

def load_mart() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    t1 = pd.read_csv(PROCESSED / "mart_customer_segments.csv")
    t2 = pd.read_csv(PROCESSED / "mart_matrix_cells.csv")
    t3 = pd.read_csv(PROCESSED / "mart_zone_summary.csv")
    t4 = pd.read_csv(PROCESSED / "mart_action_list.csv")
    return t1, t2, t3, t4


# ---------------------------------------------------------------------------
# 核對框架
# ---------------------------------------------------------------------------

class Checker:
    """收集每一項核對結果;expected 與 actual 都先轉成字串再比較,避免浮點數表示差異。"""

    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str, bool]] = []

    def eq(self, label: str, expected, actual, nd: int | None = None) -> None:
        """nd:比對前把 actual 四捨五入到的小數位數;None 表示整數或字串。"""
        if nd is not None:
            actual_s = f"{actual:.{nd}f}"
            expected_s = f"{float(expected):.{nd}f}"
        else:
            actual_s = str(actual)
            expected_s = str(expected)
        self.rows.append((label, expected_s, actual_s, actual_s == expected_s))

    def seq(self, label: str, expected: list, actual: list, nd: int | None = None) -> None:
        """序列逐項比對(例如命中 0 到 4 五層)。"""
        if nd is not None:
            a = "/".join(f"{x:.{nd}f}" for x in actual)
            e = "/".join(f"{float(x):.{nd}f}" for x in expected)
        else:
            a = "/".join(str(x) for x in actual)
            e = "/".join(str(x) for x in expected)
        self.rows.append((label, e, a, a == e))

    def zero(self, label: str, diff) -> None:
        """差值必須為 0。"""
        ok = abs(float(diff)) == 0.0
        self.rows.append((label, "0", f"{diff}", ok))

    @property
    def failed(self) -> list[tuple[str, str, str, bool]]:
        return [r for r in self.rows if not r[3]]


# ---------------------------------------------------------------------------
# (A) 文件數字
# ---------------------------------------------------------------------------

def check_documents(c: Checker, t1: pd.DataFrame) -> None:
    N = len(t1)
    C = int(t1.is_churned.sum())

    # --- 全體(README Business Problem、決策備忘錄「二、背景」、簡報第 3 張)
    c.eq("全體客戶數", 10127, N)
    c.eq("全體流失者", 1627, C)
    c.eq("全體流失率 %", 16.07, 100 * C / N, 2)

    # --- 命中數分層(README F2、簡報第 6 張)
    g = t1.groupby("hit_count").agg(n=("clientnum", "size"), ch=("is_churned", "sum"))
    g["rate"] = 100 * g.ch / g.n
    c.seq("命中 0–4 人數", [2835, 4816, 1909, 492, 75], g.n.tolist())
    c.seq("命中 0–4 流失者", [38, 418, 701, 396, 74], g.ch.tolist())
    c.seq("命中 0–4 流失率 %", [1.34, 8.68, 36.72, 80.49, 98.67], g.rate.tolist(), 2)

    h3 = t1[t1.hit_count >= 3]
    h2 = t1[t1.hit_count >= 2]
    hh2 = t1[t1.hit_count == 2]
    c.eq("命中 ≥3 人數", 567, len(h3))
    c.eq("命中 ≥3 流失者", 470, int(h3.is_churned.sum()))
    c.eq("命中 ≥3 流失率(合併層)%", 82.89, 100 * h3.is_churned.mean(), 2)
    c.eq("命中 ≥3 精確率 %", 82.9, 100 * h3.is_churned.mean(), 1)
    c.eq("命中 ≥3 召回率 %", 29, 100 * h3.is_churned.sum() / C, 0)
    c.eq("命中 ≥2 人數", 2476, len(h2))
    c.eq("命中 ≥2 流失者", 1171, int(h2.is_churned.sum()))
    c.eq("命中 ≥2 精確率 %", 47.3, 100 * h2.is_churned.mean(), 1)
    c.eq("命中 ≥2 召回率 %", 72, 100 * h2.is_churned.sum() / C, 0)
    c.eq("命中 =2 流失率 %", 36.7, 100 * hh2.is_churned.mean(), 1)
    c.eq("命中 =2 流失者占全體流失者 %", 43, 100 * hh2.is_churned.sum() / C, 0)

    # --- 每留住一人的成本倍數(README Retention Strategy 細節(四)、備忘錄「五」)
    c.eq("命中 ≥3 成功率 20% 倍數", 6.0, 1 / (h3.is_churned.mean() * 0.2), 1)
    c.eq("命中 ≥2 成功率 20% 倍數", 10.6, 1 / (h2.is_churned.mean() * 0.2), 1)

    # --- 四個策略區(README Retention Strategy、備忘錄「三」、簡報第 7、8 張)
    z = t1.groupby("zone").agg(n=("clientnum", "size"), ch=("is_churned", "sum"), amt=("total_trans_amt", "mean"))
    c.seq("四區人數(搶救/低成本/深化/監測)", [426, 2050, 2949, 4702], z.n.tolist())
    res = t1[t1.zone == "1_rescue"]
    lc = t1[t1.zone == "2_low_cost"]
    c.eq("搶救區流失者", 163, int(res.is_churned.sum()))
    c.eq("搶救區流失率 %", 38.3, 100 * res.is_churned.mean(), 1)
    c.eq("搶救區平均年消費", 7930, round(res.total_trans_amt.mean()))
    c.eq("低成本區流失者", 1008, int(lc.is_churned.sum()))
    c.eq("低成本區流失率 %", 49.2, 100 * lc.is_churned.mean(), 1)
    c.eq("低成本區平均年消費", 2202, round(lc.total_trans_amt.mean()))
    c.eq("低成本區占全體客戶 %", 20.2, 100 * len(lc) / N, 1)
    c.eq("低成本區流失者占全體流失者 %", 62.0, 100 * lc.is_churned.sum() / C, 1)
    c.eq("命中 3+ 落在低價值層 %", 73, 100 * (h3.value_tier == 1).mean(), 0)

    # --- 三情境成本金額(README 細節(四)(2)、備忘錄「四」理由第二點、簡報第 9 張;決策日誌 [M8-8])
    pr = res.is_churned.mean()
    pl = lc.is_churned.mean()
    for s, e_res, e_lc_m, e_lc_a in [(0.1, 13070, 10170, 102), (0.2, 6530, 5080, 51), (0.3, 4360, 3390, 34)]:
        c.eq(f"搶救區人工 500 元 成功率 {s:.0%}(四捨五入至十元)", e_res, round(500 / (pr * s), -1), 0)
        c.eq(f"低成本區人工 500 元 成功率 {s:.0%}(四捨五入至十元)", e_lc_m, round(500 / (pl * s), -1), 0)
        c.eq(f"低成本區推播 5 元 成功率 {s:.0%}(四捨五入至元)", e_lc_a, round(5 / (pl * s)), 0)
    c.eq("搶救區倍數(成功率 20%)", 13.1, 1 / (pr * 0.2), 1)
    c.eq("低成本區倍數(成功率 20%)", 10.2, 1 / (pl * 0.2), 1)
    c.eq("兩區倍數差距 %", 29, 100 * ((1 / (pr * 0.2)) / (1 / (pl * 0.2)) - 1), 0)
    c.eq("兩區每留住一人成本相差倍數", 129, (500 / (pr * 0.2)) / (5 / (pl * 0.2)), 0)
    c.eq("搶救區每一單位投放成本能保留的年消費", 607, res.total_trans_amt.mean() / (1 / (pr * 0.2)), 0)
    c.eq("低成本區每一單位投放成本能保留的年消費", 217, lc.total_trans_amt.mean() / (1 / (pl * 0.2)), 0)

    # --- 預算不足時暫緩(備忘錄「六」、簡報第 13 張)
    cut = t1[(t1.hit_count == 2) & (t1.value_tier == 1)]
    rest = h2[~h2.clientnum.isin(cut.clientnum)]
    c.eq("2 × 低 人數", 1093, len(cut))
    c.eq("2 × 低 流失者", 465, int(cut.is_churned.sum()))
    c.eq("2 × 低 流失者占全體流失者 %", 29, 100 * cut.is_churned.sum() / C, 0)
    c.eq("暫緩後名單人數", 1383, len(rest))
    c.eq("暫緩後名單召回率 %", 43, 100 * rest.is_churned.sum() / C, 0)

    # --- 實驗母體(README Experiment Design、備忘錄「三」第 5 點、簡報第 11 張)
    ex = lc[lc.hit_count >= 3]
    c.eq("實驗母體人數", 517, len(ex))
    c.eq("實驗母體流失者", 426, int(ex.is_churned.sum()))
    c.eq("實驗母體歷史流失率 %", 82.4, 100 * ex.is_churned.mean(), 1)
    c.eq("3+ × 低 人數", 412, int((ex.value_tier == 1).sum()))
    c.eq("3+ × 中 人數", 105, int((ex.value_tier == 2).sum()))

    # --- 加碼回饋(README Retention Strategy、決策日誌 [M5-5])
    er = lc[lc.extra_reward == 1]
    c.eq("加碼回饋人數", 308, len(er))
    c.eq("加碼回饋流失者", 223, int(er.is_churned.sum()))
    c.eq("加碼回饋精確率 %", 72.4, 100 * er.is_churned.mean(), 1)

    # --- 深化區交叉銷售(備忘錄「三」第 3 點、簡報第 8 張)
    dp = t1[t1.zone == "3_deepen"]
    ds = dp[dp.shallow_rel == 1]
    c.eq("深化區淺關係人數", 1133, len(ds))
    c.eq("深化區其餘人數", 1816, len(dp) - len(ds))

    # --- 淺關係 × 低活躍(README F3)
    la = t1[t1.low_activity == 1]
    na = t1[t1.low_activity == 0]
    c.eq("低活躍子群人數", 4165, len(la))
    c.eq("低活躍子群:非淺關係流失率 %", 25.76, 100 * la[la.shallow_rel == 0].is_churned.mean(), 2)
    c.eq("低活躍子群:淺關係流失率 %", 86.29, 100 * la[la.shallow_rel == 1].is_churned.mean(), 2)
    c.eq("活躍正常子群:非淺關係流失率 %", 2.66, 100 * na[na.shallow_rel == 0].is_churned.mean(), 2)
    c.eq("活躍正常子群:淺關係流失率 %", 6.66, 100 * na[na.shallow_rel == 1].is_churned.mean(), 2)
    c.eq("淺關係且低活躍人數", 547, int(t1.shallow_and_low.sum()))
    c.eq("淺關係流失率 %", 26.89, 100 * t1[t1.shallow_rel == 1].is_churned.mean(), 2)
    c.eq("往來 ≥3 項流失率 %", 13.14, 100 * t1[t1.shallow_rel == 0].is_churned.mean(), 2)

    # --- 零動用(README F1;diff_pp 依 notebook 02 定義 = 客群流失率 − 16.07)
    zu = t1[t1.zero_util == 1]
    c.eq("零動用人數", 2470, len(zu))
    c.eq("零動用流失率 %", 36.15, 100 * zu.is_churned.mean(), 2)
    c.eq("零動用 diff_pp", 20.08, 100 * zu.is_churned.mean() - 16.07, 2)

    # --- 性別(README Compliance、儀表板 KPI)
    f = t1[t1.gender == "F"]
    m = t1[t1.gender == "M"]
    c.eq("女性人數", 5358, len(f))
    c.eq("女性流失率 %", 17.36, 100 * f.is_churned.mean(), 2)
    c.eq("男性人數", 4769, len(m))
    c.eq("男性流失率 %", 14.62, 100 * m.is_churned.mean(), 2)
    c.eq("高價值層女性流失率 %", 5.4, 100 * t1[(t1.value_tier == 3) & (t1.gender == "F")].is_churned.mean(), 1)
    c.eq("高價值層男性流失率 %", 14.2, 100 * t1[(t1.value_tier == 3) & (t1.gender == "M")].is_churned.mean(), 1)

    # --- 高聯繫 ≥5 次(決策日誌 [M5-2]、[M8-10])
    c.eq("聯繫 ≥5 次占搶救區 %", 5.9, 100 * res.contact_5plus.mean(), 1)
    c.eq("聯繫 ≥5 次占低成本區 %", 7.5, 100 * lc.contact_5plus.mean(), 1)
    c.eq("聯繫 ≥5 次全體人數(對照名單)", 230, int(t1.contact_5plus.sum()))

    # --- 價值層(README Retention Strategy 細節(一))
    c.seq("價值層人數(低/中/高)", [3376, 3376, 3375], t1.value_tier.value_counts().sort_index().tolist())


# ---------------------------------------------------------------------------
# (B) 表 2、表 3、表 4 與表 1 逐格一致
# ---------------------------------------------------------------------------

def check_tables(c: Checker, t1: pd.DataFrame, t2: pd.DataFrame, t3: pd.DataFrame, t4: pd.DataFrame) -> None:
    # 表 2:12 格
    pct_cols = {
        "low_activity_pct": "low_activity",
        "zero_util_pct": "zero_util",
        "shallow_rel_pct": "shallow_rel",
        "high_contact_pct": "high_contact",
        "shallow_and_low_pct": "shallow_and_low",
        "contact_5plus_pct": "contact_5plus",
    }
    for _, row in t2.iterrows():
        sub = t1[(t1.risk_tier.astype(str) == str(row.risk_tier)) & (t1.value_tier == row.value_tier)]
        tag = f"表2 {row.risk_tier} × 價值層 {row.value_tier}"
        c.zero(f"{tag} 人數差", row.n - len(sub))
        c.zero(f"{tag} 流失者差", row.churners - sub.is_churned.sum())
        c.zero(f"{tag} 流失率差", round(row.churn_pct - round(100 * sub.is_churned.mean(), 2), 2))
        for col, flag in pct_cols.items():
            if col in t2.columns:
                c.zero(f"{tag} {col} 差", round(row[col] - round(100 * sub[flag].mean(), 1), 1))

    # 表 3:四個策略區
    for _, row in t3.iterrows():
        sub = t1[t1.zone == row.zone]
        tag = f"表3 {row.zone}"
        c.zero(f"{tag} 人數差", row.n - len(sub))
        c.zero(f"{tag} 流失者差", row.churners - sub.is_churned.sum())
        c.zero(f"{tag} 流失率差(表 3 顯示至小數一位)", round(row.churn_pct - round(100 * sub.is_churned.mean(), 1), 1))

    # 表 4:名單方案總表(人數與流失者由表 1 依各列的圈選條件重算)
    rules = {  # 與 sql/06 [X4] 六列的圈選條件相同
        1: lambda d: d[(d.zone == "1_rescue") & (d.hit_count >= 3)],
        2: lambda d: d[(d.zone == "1_rescue") & (d.hit_count == 2)],
        3: lambda d: d[(d.zone == "2_low_cost") & (d.hit_count >= 3)],
        4: lambda d: d[(d.zone == "2_low_cost") & (d.hit_count == 2)],
        5: lambda d: d[(d.zone == "3_deepen") & (d.shallow_rel == 1)],
        6: lambda d: d[d.zone == "4_monitor"],
    }
    for _, row in t4.iterrows():
        k = int(row.action_row)
        if k not in rules:
            continue
        sub = rules[k](t1)
        tag = f"表4 第 {k} 列"
        c.zero(f"{tag} 人數差", row.n - len(sub))
        c.zero(f"{tag} 流失者差", row.churners - sub.is_churned.sum())
        c.zero(f"{tag} 流失率差(表 4 顯示至小數一位)", round(row.churn_pct - round(100 * sub.is_churned.mean(), 1), 1))


# ---------------------------------------------------------------------------
# 主程式
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="以 mart 層四張 CSV 重算文件引用的數字並逐項比對")
    ap.add_argument("--verbose", action="store_true", help="同時列出通過的項目")
    args = ap.parse_args()

    try:
        t1, t2, t3, t4 = load_mart()
    except FileNotFoundError as e:
        print(f"check_report_numbers : 找不到 mart 層檔案:{e}", file=sys.stderr)
        return 2

    c = Checker()
    check_documents(c, t1)
    check_tables(c, t1, t2, t3, t4)

    n_total = len(c.rows)
    n_fail = len(c.failed)
    if args.verbose:
        for label, exp, act, ok in c.rows:
            print(f"{'PASS' if ok else 'FAIL'} | {label} | 文件 {exp} | 重算 {act}")
    for label, exp, act, _ in c.failed:
        print(f"FAIL | {label} | 文件 {exp} | 重算 {act}")
    print(f"check_report_numbers : {n_total - n_fail}/{n_total} 項通過(文件數字 {sum(1 for r in c.rows if not r[0].startswith('表'))} 項、表間一致 {sum(1 for r in c.rows if r[0].startswith('表'))} 項)")
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
