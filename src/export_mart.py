"""職責:產生 mart 層: clean.customers → data/processed/ 的四張 CSV 檔(表 1 客戶層級表、表 2 12 格矩陣、表 3 四個策略區彙總、表 4 名單方案總表)。

執行本腳本的前提: 在專案根目錄下、在 venv 啟用狀態下、資料庫容器執行中、clean.customers 已由 python3 -m src.cleaning 建立。
執行方式: python3 -m src.export_mart

流程: load_sql → run_queries → validate_all → attach_action_text → cast_avg_amount → write_csv(由 main 函式將六個函式串起來,依序執行)。
分群規則與每張表的欄位定義: sql/06_mart_export.sql(本腳本不寫任何 SQL,只讀取此 SQL 檔並執行該檔內的查詢);每一欄的定義: data/processed/README.md(資料字典);決策理由: docs/decision_log.md [M8-5]。

本腳本與 sql/06 的分工(sql/06 註 3): SQL 負責「定義資料長什麼樣子」(分群邏輯、彙總、欄位、排序),Python 負責「把查詢結果安全地存成 CSV 檔」(讀取查詢、執行、assert 核對、補入表 4 的文字欄位、存成四張 CSV 檔)。
分工的原因: 分群邏輯只寫一次(在 SQL),本腳本不重抄一份;檔案讀寫、assert 核對、文字欄位的補入是 SQL 不擅長的事,由 Python 負責。

本腳本具冪等性(idempotent): 無論重跑幾次,data/processed/ 內四張 CSV 的內容都相同(查詢結果依 clientnum 或分組鍵固定排序,每次輸出逐列相同;舊檔直接被覆寫,不會疊加)。
本腳本的核對原則與 src/cleaning.py 相同: 存成四張 CSV 檔之前先以 assert 檢查不變式(invariant,在本案任何時點都應該成立的條件,例如「全體客戶數等於 10,127」),任一條不成立就拋出 AssertionError、程式中止、不寫任何 CSV,避免把錯誤的數字送進儀表板。
"""

import re
from pathlib import Path

import pandas as pd

from src.db import get_engine


# ========================================================================
# ---------- 常數區 ----------
# 整份檔案共用的路徑、檔名、預期值與表 4 的文字欄位,只在檔案頂部集中定義一次(整份檔案的單一事實來源),引用時來源一致,日後若修改就不會漏改(同 src/cleaning.py 常數區的原則)。

SQL_PATH = Path("sql/06_mart_export.sql")    # 四段查詢的來源;本腳本不自己寫 SQL
OUT_DIR = Path("data/processed")             # 四張 CSV 的輸出資料夾(與 06_experiment_assignment.csv 同處)

# 四張表的查詢標記與輸出檔名。鍵 = sql/06 的查詢編號(對應「-- @@ X1 BEGIN」這類標記),值 = CSV 檔名。
OUTPUT_FILES = {
    "X1": "mart_customer_segments.csv",   # 表 1 客戶層級表:一列一客戶,10,127 列
    "X2": "mart_matrix_cells.csv",        # 表 2 12 格矩陣:一列一格,12 列
    "X3": "mart_zone_summary.csv",        # 表 3 四個策略區彙總:一列一策略區,4 列
    "X4": "mart_action_list.csv",         # 表 4 名單方案總表:一列一名單方案,6 列
}

# 核對用的預期值。每一個值都來自既有模組已核對過的數字,出處寫在註解行尾;validate_all 以 assert 逐一比對。
EXPECTED_ROWS = 10_127                        # 全體客戶數(src/cleaning.py EXPECTED_ROWS、M1 不變式)
EXPECTED_CHURN_RATE = 16.07                   # 全體流失率(%)(src/cleaning.py EXPECTED_CHURN_RATE、問題定義書第三條)
EXPECTED_CHURNERS = 1_627                     # 全體流失者人數(sql/04 [S1] 核對紀錄:12 格 churners 加總)
EXPECTED_ZONE_N = {                           # 四個策略區人數(sql/04 [S1-補3])
    "1_rescue": 426, "2_low_cost": 2_050, "3_deepen": 2_949, "4_monitor": 4_702,
}
EXPECTED_EXTRA_REWARD_N = 308                 # 加碼回饋旗標為 1 的人數(sql/04 [S2-補3]、sql/05 [E1] 第 3 列)
EXPECTED_CELLS = 12                           # 12 格矩陣的列數(4 個風險層 × 3 個價值層)
EXPECTED_ACTION_N = {                         # 表 4 六列的人數(sql/06 [X4] 輸出樣貌;第 5 列 1,133 為 sql/06 首次精確計數)
    1: 50, 2: 376, 3: 517, 4: 1_533, 5: 1_133, 6: 4_702,
}

# 表 4 的文字欄位:每一列的名稱、動作與成本層級,action_zh 與 README.zh-TW Retention Strategy 的名單表「整格動作與處理時限」欄逐字相同(決策日誌 [M8-9]);儀表板以 Alias 顯示精簡的英文。
# 鍵 = action_row(與 sql/06 [X4] 的 action_row 欄相同);三個值依序為 list_label(英文名稱,供儀表板顯示;圖內文字一律採英文,決策日誌 [M2-12])、action_zh(動作)、cost_level_zh(成本層級)。
# 文字放在 Python 而不是 SQL 的原因: 這些文字不是從資料算出來的,是 README.zh-TW 名單表的設計決定;放在 SQL 的 CASE 裡會讓查詢變長,且將數字邏輯與文字說明混在一起(sql/06 註 3)。
# 聯繫 ≥ 4 次由客服系統標記,客戶來電時優先處理;≥ 5 次改由人工回訪(客戶經理主動聯繫客戶)。
# 高聯繫旗標的定義：聯繫 ≥4 次 ; 聯繫 ≥5 次是更嚴的門檻,所以改用人工回訪
# list_label 的寫法:策略區英文名 + 該列在區內的圈選條件(第 1 至 4 列的條件為命中數、第 5 列為只命中淺關係、第 6 列為整區,不加條件)
ACTION_TEXT = {
    1: ("Rescue · hit 3+",
        "(1)客戶經理於名單交付後一週內主動聯繫：推薦一項適合產品 + 分期零利率 + 個人化消費回饋；(2)「淺關係且低活躍」者最優先聯繫",
        "人工、高"),
    2: ("Rescue · hit 2",
        "(1)客戶經理於名單交付後一個月內主動聯繫：推薦一項適合產品 + 分期零利率 + 個人化消費回饋（個人化消費回饋只對「命中低活躍訊號者」執行）；(2)「淺關係且低活躍」者最優先聯繫",
        "人工、中"),
    3: ("Low-cost · hit 3+",
        "(1)自動化：分期方案推送 + 滿額回饋 + 推播推薦一項標準產品 + 高聯繫（≥ 4 次）者（客服系統標記，客戶來電時優先處理）；(2)消費變化比 < 0.50 者改發加碼回饋版本；(3)聯繫 ≥ 5 次者改由人工回訪（客戶經理主動聯繫客戶）",
        "自動化、低"),
    4: ("Low-cost · hit 2",
        "(1)自動化：滿額回饋；「2 × 中」另加分期方案推送；(2)消費變化比 < 0.50 者改發加碼回饋版本；(3)聯繫 ≥ 5 次者由人工回訪（客戶經理主動聯繫客戶）；(4)預算不足時「2 × 低」的 1,093 人可先暫緩投放",
        "自動化、低"),
    5: ("Deepen · shallow only",
        "自動化推播交叉銷售一項產品（深化往來，不是挽留動作；效益以產品滲透率衡量，不以挽留的人數衡量）",
        "自動化、低"),
    6: ("Monitor",
        "(1)不投放挽留資源；(2)每季重算此區客戶的行為訊號命中數，升到命中 ≥ 2 者依其價值層移入搶救區或低成本區",
        "不投放"),
}
# ========================================================================





# ========================================================================
# ---------- Pure Function (純函式):讀取 sql/06 的查詢文字 ----------
# 功能:讀取 sql/06_mart_export.sql 全文,取出 (1) [X0] 建立暫存檢視表 mart_base 的語句,(2) X1 至 X4 四段查詢。
# 回傳:字典,鍵為 "X0"、"X1"、"X2"、"X3"、"X4",值為查詢文字(字串)。
# 過程:
# 1. X0 沒有 @@ 標記,以「CREATE TEMP VIEW mart_base AS」到「FROM zoned;」這段文字取出(這是 sql/06 [X0] 建立檢視表的完整語句)。
# 2. X1 至 X4 以 sql/06 語法筆記 (6) 約定的標記「-- @@ X1 BEGIN」與「-- @@ X1 END」取出中間的文字;標記內的查詢不帶 LIMIT、不帶分號,可以直接交給 pandas 執行。
# 3. 任一段找不到就拋出 ValueError,提示 sql/06 的標記被改動;本腳本不猜測、不使用預設查詢(fail-fast:在讀取階段就中止,確保查詢的唯一來源是 sql/06)。
# 原因:查詢只寫在 sql/06 一份,本腳本不複製查詢文字;sql/06 修改後,本腳本自動讀到新版本 SQL 指令,就不會出現 SQL 檔與 Python 檔兩套查詢不一致的問題(sql/04 註 3)。

def load_sql(sql_path: Path = SQL_PATH) -> dict:
    """讀取 sql/06,回傳 X0 至 X4 五段查詢文字。"""
    sql_text = sql_path.read_text(encoding="utf-8")

    segments = {}
    # re.S 讓「.」可以跨行比對 SQL 指令全文;「.*?」取最短的一段:遇到第一個 FROM zoned; 就立刻停下來,避免從第一個 CREATE 一路讀到檔案結尾
    m = re.search(r"CREATE TEMP VIEW mart_base AS.*?FROM zoned;", sql_text, re.S)
    if m is None:
        raise ValueError("sql/06 找不到 [X0] 的 CREATE TEMP VIEW mart_base 語句")
    segments["X0"] = m.group(0)

    for tag in ("X1", "X2", "X3", "X4"):
        m = re.search(rf"-- @@ {tag} BEGIN\n(.*?)\n-- @@ {tag} END", sql_text, re.S)
        if m is None:
            raise ValueError(f"sql/06 找不到 {tag} 的 @@ BEGIN / END 標記")
        segments[tag] = m.group(1)
    return segments
# ========================================================================





# ========================================================================
# ---------- Boundary Function (I/O Function):執行查詢 ----------
# 功能:在同一條資料庫連線內,先建立暫存檢視表 mart_base,再依序執行 X1 至 X4,把結果讀成四個 DataFrame。
# 回傳:字典,鍵為 "X1" 至 "X4",值為 DataFrame。
# 過程:
# 1. engine.connect() 開一條連線,with 區塊結束時自動關閉。
# 2. 先執行 DROP VIEW IF EXISTS 與 CREATE TEMP VIEW(X0):暫存檢視表只存在於建立它的那一條連線(sql/04 語法筆記 (5)),所以 X1 至 X4 必須在同一條連線內執行,否則會報「mart_base 不存在」。
# 3. 查詢文字直接以字串送出,不經過 SQLAlchemy 的參數解析:sql/06 的查詢含「::int」這類 PostgreSQL 轉型寫法,而 SQLAlchemy 的 text() 會把「:名稱」解讀為參數佔位符(placeholder,執行時才填入值的位置);為避免誤判,X0 以 conn.exec_driver_sql() 原樣送給資料庫驅動程式(driver,psycopg2),X1 至 X4 交給 pd.read_sql(字串, 連線),pandas 對字串查詢同樣以 exec_driver_sql 原樣送出(此為 pandas 2.x 版本的行為)。
# 4. 每段查詢執行後 print 一行列數,供執行者對照 sql/06 的輸出樣貌。

def run_queries(engine, segments: dict) -> dict:
    """在同一條連線內建立 mart_base,執行 X1 至 X4,回傳四個 DataFrame。"""
    tables = {}
    with engine.connect() as conn:
        conn.exec_driver_sql("DROP VIEW IF EXISTS mart_base")
        conn.exec_driver_sql(segments["X0"])
        for tag in ("X1", "X2", "X3", "X4"):
            tables[tag] = pd.read_sql(segments[tag], conn)
            print(f"run_queries: {tag} → {len(tables[tag]):,} 列 × {tables[tag].shape[1]} 欄")
    return tables
# ========================================================================





# ========================================================================
# ---------- Pure Function (純函式):核對不變式(在本案任何時點都應該成立的條件) ----------
# 功能:對四個 DataFrame 檢查下列條件,任一條不成立就拋出 AssertionError,程式中止,後續就不會存成四張 CSV 檔(與 src/cleaning.py validate() 相同的做法)。
# 無回傳值。
# 檢查項目與出處(每一項的預期值見常數區):
#  表 1: (1) 列數 10,127;(2) clientnum 不重複;(3) 流失率 16.07%;(4) 四個策略區人數;(5) age_band 與 tenure_band 沒有 out_of_range(sql/06 語法筆記 (4) :不得有客戶落入該防禦型分支);(6) extra_reward 加總 308。
#  表 2: (7) 列數 12;(8) n 加總 10,127;(9) churners 加總 1,627。
#  表 3: (10) 列數 4;(11) 四區 n 等於預期值(與表 1 的檢查 (4) 用同一組預期值;表 1 與表 3 都由同一個 mart_base 彙總,四區人數必須一致)。
#  表 4: (12) 列數 6;(13) 六列 n 各等於預期值(50 / 376 / 517 / 1,533 / 1,133 / 4,702)。
# 已知限制:這些檢查核對的是「總數與分組人數」,不逐格核對 12 格的流失率與占比;逐格核對由執行者比對 CSV 與 sql/06 [X2] 輸出樣貌完成(sql/06 註 4),原因與 cleaning.py 的 assert 相同:總數核對成本低、能攔住絕大多數的不一致。12 格的逐格核對只在第一次產出 CSV 時做一次(由執行者比對 CSV 與 sql/06 [X2] 輸出樣貌,結果記在 sql/06 註 4);日後若因 sql/06 或 clean 層修改而重新執行本腳本時,以 assert 為準,不再逐格比對;試算表樞紐(churn_pivot_summary.xlsx)另提供 12 格的第二道獨立核對。真實業務中,每季名單重算時需重新執行本腳本,同樣以 assert 核對不變式、不逐格比對

def validate_all(tables: dict) -> None:
    """核對四張表的不變式;任一失敗就拋 AssertionError,程式中止,後續不會存成四張 CSV 檔。"""
    t1, t2, t3, t4 = tables["X1"], tables["X2"], tables["X3"], tables["X4"]

    # 表 1 客戶層級表
    assert len(t1) == EXPECTED_ROWS, f"表 1 列數 {len(t1)} != {EXPECTED_ROWS}"
    
    dup = t1["clientnum"].duplicated().sum()
    assert dup == 0, f"表 1 clientnum 重複 {dup} 筆:不符合「一列一客戶」"
    
    churn = round(t1["is_churned"].mean() * 100, 2)
    assert churn == EXPECTED_CHURN_RATE, f"表 1 流失率 {churn}% != {EXPECTED_CHURN_RATE}%"
    
    zone_n = t1["zone"].value_counts().to_dict()
    assert zone_n == EXPECTED_ZONE_N, f"表 1 策略區人數 {zone_n} != {EXPECTED_ZONE_N}"
    
    for col in ("age_band", "tenure_band"):
        n_out = (t1[col] == "out_of_range").sum()
        assert n_out == 0, f"表 1 {col} 有 {n_out} 人落在 out_of_range:資料中的客戶年齡或在冊月數超出 sql/06 [X0] 的分組範圍"
    
    extra_n = int(t1["extra_reward"].sum())
    assert extra_n == EXPECTED_EXTRA_REWARD_N, f"表 1 extra_reward 加總 {extra_n} != {EXPECTED_EXTRA_REWARD_N}"

    # 表 2 12 格矩陣
    assert len(t2) == EXPECTED_CELLS, f"表 2 列數 {len(t2)} != {EXPECTED_CELLS}"
    assert int(t2["n"].sum()) == EXPECTED_ROWS, f"表 2 n 加總 {int(t2['n'].sum())} != {EXPECTED_ROWS}"
    assert int(t2["churners"].sum()) == EXPECTED_CHURNERS, f"表 2 churners 加總 {int(t2['churners'].sum())} != {EXPECTED_CHURNERS}"

    # 表 3 四個策略區彙總
    assert len(t3) == 4, f"表 3 列數 {len(t3)} != 4"
    zone_n_t3 = dict(zip(t3["zone"], t3["n"].astype(int)))      # zip 語法: 將「策略區名稱欄位」和「人數欄位」一對一配對
    assert zone_n_t3 == EXPECTED_ZONE_N, f"表 3 策略區人數 {zone_n_t3} != {EXPECTED_ZONE_N}"

    # 表 4 名單方案總表
    assert len(t4) == 6, f"表 4 列數 {len(t4)} != 6"
    action_n = dict(zip(t4["action_row"].astype(int), t4["n"].astype(int))) # 將表 4 的人數欄位 n 強制轉成標準整數(int)。因為兩欄由資料庫讀入時型別可能是 numpy 整數或 Decimal,統一轉成整數後,再與常數區的整數比對
    assert action_n == EXPECTED_ACTION_N, f"表 4 六列人數 {action_n} != {EXPECTED_ACTION_N}"
# ========================================================================





# ========================================================================
# ---------- Pure Function (純函式):補入表 4 的文字欄位 ----------
# 功能:依 action_row 把常數區 ACTION_TEXT 的三個文字欄位(list_label、action_zh、cost_level_zh)接到表 4,並固定欄位順序。
# 回傳:補完文字欄位的表 4(DataFrame,6 列 × 11 欄)。
# 過程:
# 1. df.copy():深拷貝一份 df 複本,在複本上操作,不改動傳入的 DataFrame(同 cleaning.py clean() 的做法)。
# 2. 以 action_row 為鍵,用 .map() 逐列查 ACTION_TEXT 取出對應的文字:.map() 可以對每一列的 action_row 值直接查字典並回傳對應值,不必額外建表、額外寫迴圈;以 lambda 取值時,若鍵不存在,會自動拋出 KeyError,不會未經提示就填入空值 NaN(防呆機制)。
# 3. 欄位順序固定為:識別與排序(action_row、list_label)→ 分群(zone、zone_label、cells)→ 數字(n、churners、churn_pct、avg_trans_amt)→ 文字(action_zh、cost_level_zh),讓 CSV 每次輸出的欄序相同。

def attach_action_text(t4: pd.DataFrame) -> pd.DataFrame:
    """依 action_row 補入表 4 的三個文字欄位,並固定欄位順序。"""
    df = t4.copy()
    df["action_row"] = df["action_row"].astype(int)  # 將此欄數字轉成純整數,確保查詢鍵的型別一致
    df["list_label"] = df["action_row"].map(lambda k: ACTION_TEXT[k][0])    # 取出這組文字清單裡的第 1 個 (名單標籤),存成新欄位
    df["action_zh"] = df["action_row"].map(lambda k: ACTION_TEXT[k][1])     # 取出這組文字清單裡的第 2 個 (行動方案中文),存成新欄位
    df["cost_level_zh"] = df["action_row"].map(lambda k: ACTION_TEXT[k][2]) # 取出這組文字清單裡的第 3 個 (成本等級中文),存成新欄位
    cols = ["action_row", "list_label", "zone", "zone_label", "cells",
            "n", "churners", "churn_pct", "avg_trans_amt", "action_zh", "cost_level_zh"]  # 重新排列欄位順序,回傳排版完成的表格
    return df[cols]
# ========================================================================


# ========================================================================
# ---------- Pure Function (純函式):平均年消費欄轉整數 ----------
# 功能:把表 2、表 3、表 4 的 avg_trans_amt 欄由浮點數轉成整數。
# 回傳:轉換後的三張表(字典,鍵與傳入的鍵相同)。
# 原因:sql/06 以 ROUND(AVG(total_trans_amt)::numeric, 0) 把平均年消費四捨五入到整數元,但 PostgreSQL 的 numeric 型別經 pandas 讀入後成為 float64,寫進 CSV 會變成「6520.0」;轉成 int 後 CSV 顯示「6520」,與 sql/06 輸出樣貌、notebook 05 的表格一致,讀者不會誤以為這一欄有小數位。
# 表 1 的 total_trans_amt 不轉:因為它是 clean 層的原始欄位,src/cleaning.py 依 [M1-0] 定為 float64(金額語意上可有小數),表 1 是 mart 層四張表中唯一帶原始欄位的表,此欄保持與 clean 層相同的型別 (mart 層指 data/processed/ 的四張 CSV 整體,表 1 是其中一張)。

def cast_avg_amount(tables: dict) -> dict:
    """把表 2、表 3、表 4 的 avg_trans_amt 轉成整數。"""
    out = dict(tables)
    for tag in ("X2", "X3", "X4"):
        df = out[tag].copy()
        df["avg_trans_amt"] = df["avg_trans_amt"].astype(int)
        out[tag] = df
    return out
# ========================================================================




# ========================================================================
# ---------- Boundary Function (I/O Function):存成四張 CSV 檔 ----------
# 功能:把四個 DataFrame 存成 data/processed/ 的四張 CSV 檔。
# 無回傳值。
# 過程:
# 1. OUT_DIR.mkdir(exist_ok=True):資料夾不存在就建立,已存在就略過。
# 2. to_csv 的三個設定(lineterminator 這個參數名稱需要 pandas 1.5 以上版本;現行版本為 pandas 2.x ,符合):index=False(不把 DataFrame 的列索引寫成一欄,否則 CSV 會多出一欄沒有意義的數字);encoding="utf-8"(表 4 的文字欄位為繁體中文,Tableau 與試算表皆以 UTF-8 讀取);lineterminator="\n"(固定換行符號,使 macOS 與 Windows 產生的檔案逐位元組相同,git diff 才不會把整個檔案標成改變)。
# 3. 列順序沿用查詢的 ORDER BY(表 1 依 clientnum、表 2 依風險層與價值層、表 3 依 zone、表 4 依 action_row),本函式不再排序,所以每次匯出的 CSV 逐列相同(sql/06 註 1 (3) 的版本控制原則)。

def write_csv(tables: dict) -> None:
    """把四張表存成 data/processed/ 的 CSV 檔(UTF-8、不含索引、固定換行符號)。"""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for tag, filename in OUTPUT_FILES.items():
        path = OUT_DIR / filename
        tables[tag].to_csv(path, index=False, encoding="utf-8", lineterminator="\n")
        print(f"write_csv  : {path}({len(tables[tag]):,} 列 × {tables[tag].shape[1]} 欄)")  # 讀 tables[tag] 這個 Dataframe 的列數與欄數
# ========================================================================





# ========================================================================
# ---------- 主流程 ----------
# 六個步驟依序執行(每一步的輸入是上一步的輸出):讀 sql/06 的查詢 → 執行查詢 → 核對不變式 → 補入表 4 文字欄位 → 表 2 至表 4 的 avg_trans_amt 轉整數 → 存成四張 CSV 檔。
# 每一步執行完就 print 一行摘要,說明該步完成後,資料的狀態為何;validate_all 通過時印出核對了幾項,讓執行者不必打開 CSV 就知道數字正確。

def main() -> None:
    """1. 取得資料庫連線"""
    engine = get_engine()

    """2. 讀取 sql/06 的五段查詢(純函式)"""
    segments = load_sql()
    print(f"load_sql   : 讀取 {SQL_PATH},取得 X0 至 X4 共 {len(segments)} 段查詢")

    """3. 在同一條連線內建立 mart_base 並執行 X1 至 X4(邊界函式)"""
    tables = run_queries(engine, segments)

    """4. 核對不變式(純函式);任一失敗就在此中止,不存成四張 CSV 檔"""
    validate_all(tables)
    print(f"validate   : 13/13 通過(列數 {EXPECTED_ROWS:,}、clientnum 唯一、流失率 {EXPECTED_CHURN_RATE}%、"
          f"四區 {list(EXPECTED_ZONE_N.values())}、12 格加總、流失者 {EXPECTED_CHURNERS:,}、加碼回饋 {EXPECTED_EXTRA_REWARD_N}、表 4 六列人數)")

    """5. 補入表 4 的文字欄位(純函式)"""
    tables["X4"] = attach_action_text(tables["X4"])

    """6. 表 2 至表 4 的 avg_trans_amt 轉整數(純函式)"""
    tables = cast_avg_amount(tables)

    """7. 存成四張 CSV 檔(邊界函式)"""
    write_csv(tables)

# ========================================================================





# ========================================================================
# 執行 python3 -m src.export_mart 時,Python 把本檔的 __name__ 設為 "__main__",下方條件成立,才呼叫 main();若本檔被其他程式 import(例如 notebook 借用 load_sql),__name__ 是 "src.export_mart",條件不成立,不會執行匯出(說明同 src/cleaning.py 檔尾)。

if __name__ == "__main__":
    main()
# ========================================================================


# ========================================================================
# export_mart.py 完成後,執行與驗證:
# 1. docker ps 確認容器在執行中(若沒在執行中,就 docker start churnlens-pg);clean.customers 已存在(若不存在,先執行 python3 -m src.cleaning)。
# 2. 位置進到專案根目錄、啟用 venv,執行:python3 -m src.export_mart,預期輸出:load_sql 一行、run_queries 四行(10,127 / 12 / 4 / 6 列)、validate 一行(13/13 通過)、write_csv 四行。
# 3. 核對 CSV 與 sql/06 的輸出樣貌:data/processed/mart_matrix_cells.csv 的 12 列應與 sql/06 [X2] 輸出樣貌逐格相同;mart_zone_summary.csv 的 4 列應與 [X3] 相同;mart_action_list.csv 的 6 列數字欄應與 [X4] 相同。
# 4. 實測冪等性:重跑一次 python3 -m src.export_mart,再執行 git status,四張 CSV 不應出現在已修改的檔案清單中(內容逐位元組相同)。
# 5. assert 實測:把常數區 EXPECTED_EXTRA_REWARD_N 暫改為 309,重跑本檔案,確認 validate_all 有攔截錯誤並印出「AssertionError: 表 1 extra_reward 加總 308 != 309」,且 data/processed/ 的四張 CSV 維持上一次的正確內容(因為被 assert 擋下,沒有執行 write_csv);確認後改回 308 再跑一次。
# ========================================================================
