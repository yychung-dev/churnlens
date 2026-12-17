"""職責:產生試算表檔案 churn_pivot_summary.xlsx 的骨架(data、pivot、sql_reference、check、notes 五張工作表;pivot 工作表留空,樞紐分析表與 check 的公式在 Google 試算表手動建立)。

執行本腳本的前提: 在專案根目錄下、在 venv 啟用狀態下、data/processed/ 已有 src.export_mart 產生的表 1 與表 2;本腳本只讀 CSV 檔,不連線資料庫。
執行方式: python3 -m src.build_pivot_workbook

流程: load_tables → validate_tables → build_workbook → save_workbook(由 main 函式依序執行)。
完整的手動建立步驟見 churn_pivot_summary.xlsx 的 notes 工作表(第 4、6、7 項)與 docs/decision_log.md [M8-6];每一欄位的定義見 data/processed/README.md(資料字典)。

本腳本與 src/export_mart.py 的分工: export_mart.py 負責「從資料庫匯出並核對四張 CSV」,本腳本只負責「把其中兩張 CSV 排成試算表可直接使用的版面」;兩者分開的原因是本腳本不連線資料庫,職責不同。

本腳本不產生樞紐分析表: 樞紐分析表是試算表的互動物件,由執行者在 Google 試算表手動建立;check 工作表的公式也由執行者輸入,本腳本只排好標題、列標籤、欄標籤與待填儲存格(黃底)。

本腳本不覆寫既有檔案: 樞紐分析表建好並下載成 .xlsx 後,會以同一個檔名存回 data/processed/;若再執行本腳本而覆寫該檔,手動建立的樞紐分析表與公式會遺失,所以當檔案已存在時,本腳本會直接中止。
"""

from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill


# ========================================================================
# ---------- 常數區 ----------
# 整份檔案共用的路徑、預期值與版面位置,只在檔案頂部集中定義一次(同 src/export_mart.py 常數區的原則)。

DATA_DIR = Path("data/processed")
CUSTOMERS_CSV = DATA_DIR / "mart_customer_segments.csv"   # 表 1:一列一位客戶,10,127 列 × 24 欄
CELLS_CSV = DATA_DIR / "mart_matrix_cells.csv"            # 表 2:一列一格,12 列
OUT_PATH = DATA_DIR / "churn_pivot_summary.xlsx"          # 骨架與最終檔案使用同一個檔名:repo 只保留一個檔案,文件引用的路徑不變;代價是重跑會覆寫手動建立的內容,此問題由 save_workbook 的「已存在就中止」防止,且骨架在核對通過前不 commit,問題可避免。故本案決定採用同一個檔名。

# 核對用的預期值(出處同 src/export_mart.py 常數區)。
EXPECTED_ROWS = 10_127
EXPECTED_CHURNERS = 1_627
EXPECTED_CELLS = 12

# 矩陣的列與欄順序:風險層由高到低(3+ 在最上方),價值層由低到高;與樞紐分析表設定「risk_tier 遞減、value_tier 遞增」的結果相同。
RISK_ORDER = ["3+", "2", "1", "0"]
RISK_ORDER_NUM = [3, 2, 1, 0]          # 路徑 B 的列標籤用 risk_tier_order(整數),理由見 notes 第 7 項
VALUE_ORDER = [1, 2, 3]

# 三個指標（總人數、流失人數、流失率）的區塊起始列。
# sql_reference 與 check(路徑 A)兩張工作表的區塊位置完全相同,所以 check 工作表的公式「GETPIVOTDATA(...) - sql_reference!B3」向右、向下填滿時,減去的 sql_reference 儲存格會跟著移到同一位置;pivot 的三張樞紐分析表也放在相同的起始列,方便對照,但路徑 A 以 GETPIVOTDATA 取值,不依賴樞紐分析表的版面。

# 每個區塊 7 列:第 1 列標題、第 2 列欄標籤、第 3 至 6 列四個風險層、第 7 列總計;與 Google 試算表樞紐分析表「列 × 欄」版面的位置相同。
BLOCK_TOP = {"n": 1, "churners": 10, "churn_pct": 19}

# 路徑 B(COUNTIFS / SUMIFS 重算)的區塊起始列;與路徑 A 相差 27 列,所以引用 sql_reference 的公式填滿時,列位移固定。
PATH_B_TOP = {"n": 28, "churners": 37, "churn_pct": 46}
BLOCK_TITLE = {
    "n": "n:人數(COUNTA of clientnum)",
    "churners": "churners:流失者(SUM of is_churned)",
    "churn_pct": "churn_pct:流失率 %(AVERAGE of is_churned)",
}

YELLOW = PatternFill("solid", start_color="FFF2CC")   # 待填公式的儲存格
BOLD = Font(bold=True)
# ========================================================================





# ========================================================================
# ---------- 讀取與核對 ----------

def load_tables() -> tuple[pd.DataFrame, pd.DataFrame]:
    """讀取表 1 與表 2。risk_tier 一律讀成文字:目前因為欄內有 '3+',pandas 本來就會讀成文字;
    但若某份檔案沒有 '3+',pandas 會把整欄讀成整數,之後用 '0'、'3+' 這類文字去查表就會找不到。
    明確指定型別,讀取結果就不受檔案內容影響,試算表中也一律是文字。"""
    customers = pd.read_csv(CUSTOMERS_CSV, dtype={"risk_tier": str})
    cells = pd.read_csv(CELLS_CSV, dtype={"risk_tier": str})
    return customers, cells


# 功能:確認兩張 CSV 是 export_mart.py 核對過的版本;任一項不符就中止程式,不產生「試算表樞紐核對檔骨架」。
# 檢查五項:表 1 列數、clientnum 不重複、表 1 流失者人數、表 2 列數、表 2 人數與流失者加總等於表 1。
def validate_tables(customers: pd.DataFrame, cells: pd.DataFrame) -> None:
    """核對兩張 CSV 內容的總數與彼此的一致性。"""
    assert len(customers) == EXPECTED_ROWS, f"表 1 列數 {len(customers)} != {EXPECTED_ROWS}"
    assert customers["clientnum"].is_unique, "表 1 clientnum 有重複"
    assert customers["is_churned"].sum() == EXPECTED_CHURNERS, "表 1 流失者人數不等於 1,627"
    assert len(cells) == EXPECTED_CELLS, f"表 2 列數 {len(cells)} != {EXPECTED_CELLS}"
    assert cells["n"].sum() == EXPECTED_ROWS and cells["churners"].sum() == EXPECTED_CHURNERS, \
        "表 2 的總人數或流失者加總不等於表 1"
# ========================================================================





# ========================================================================
# ---------- 版面工具 ----------

def pct_half_up(churners: int, n: int) -> float:
    """
    用四捨五入計算流失率(%)到小數點後第二位
    """
    # 將 churners 轉成 Decimal 後乘以 100 (換算成百分比),再除以轉成 Decimal 的 n,存進變數 value (避免 Python 預設二進位浮點數計算造成微小誤差)
    value = Decimal(churners) * 100 / Decimal(n) 
    
    # 四捨五入到小數點後第二位,算完後將 Decimal 物件轉回 Python 的浮點數 (float),方便寫入試算表儲存格
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def write_block_frame(ws, top: int, title: str, row_labels: list, row_header: str, with_total: bool) -> None:
    """
    排好一個 4 x 3 區塊的標題、欄標籤與列標籤。在指定的位置畫出一個小表格的「外框與標題」(不含中間的數據)
    """
    # ws.cell(列號, 欄號, 寫入的值),其中「列」和「欄」都是從 1 開始算的數字。
    ws.cell(top, 1, title).font = BOLD           # 找到第 top 列、第 1 欄的儲存格,將 title 標題寫進去,並設為粗體
    ws.cell(top + 1, 1, row_header).font = BOLD  # 在標題的下一列 (top + 1)、第 1 欄,寫入左上角的表頭名稱 row_header (例如 risk_tier),並設為粗體

    # enumerate 會同時拿出「索引值 j（從 0 開始：0, 1, 2）」和「內容值 v（1, 2, 3）」,VALUE_ORDER 是 [1, 2, 3] (三個價值層)。
    # 在表頭那一列 (top + 1),從第 2 欄開始往右排:j=0：寫入第 2 欄，值為 1;j=1：寫入第 3 欄，值為 2;j=2：寫入第 4 欄，值為 3
    for j, v in enumerate(VALUE_ORDER):
        ws.cell(top + 1, 2 + j, v).font = BOLD
    
    # enumerate(row_labels):拿出索引 i（0, 1, 2, 3）和風險層標籤 r（例如 "3+", "2", "1", "0"）
    # ws.cell(top + 2 + i, 1, r)：固定在第一欄，從表頭再往下兩列（top + 2）,開始往下排四列：i=0：寫入 top + 2 列 第一欄，值為 "3+";i=1：寫入 top + 3 列 第一欄，值為 "2",依此類推。
    for i, r in enumerate(row_labels):
        ws.cell(top + 2 + i, 1, r).font = BOLD
    
    # 呼叫函式時傳入 True,就執行以下兩行程式碼
    if with_total:
        ws.cell(top + 1, 5, "Total").font = BOLD   # 在欄標籤那一列（top + 1）的第 5 欄，寫入 "Total"
        ws.cell(top + 6, 1, "Total").font = BOLD   # 在四個風險層（top + 2 到 top + 5）正下方的那一列（top + 6）第 1 欄，寫入 "Total"

# ========================================================================



# ========================================================================
# ---------- 五張工作表 ----------

# ----------
# data 工作表:將表 1 原樣排入,工作表第 1 列為欄位名;欄位的順序與 CSV 相同,所以 risk_tier_order 在 F 欄、value_tier 在 G 欄、is_churned 在 B 欄(check 路徑 B 的公式依此引用)。
def write_data(ws, customers: pd.DataFrame) -> None:
    ws.append(list(customers.columns))  # 從最底下新增一列:因為 ws 工作表剛建立是空的,這行會直接寫入第 1 列當作表頭。
    for c in ws[1]:                     # 取出這張工作表的「第 1 列」的每一個儲存格,設為粗體
        c.font = BOLD
    for row in customers.itertuples(index=False):   # 把每一筆客戶資料轉成清單後,依序加入到工作表下方(第 2 列到第 10128 列)
        ws.append(list(row))
    ws.freeze_panes = "A2"              # 第 1 列（表頭）固定住,往下捲動視窗看資料時,標題列永遠留在頂部 (凍結 A2 儲存格上方與左側的區域)
# ----------


# ----------
# sql_reference 工作表:表 2 排成與樞紐分析表相同的三個區塊(第 1 至 25 列),並自動補上右側與下方的總計。
# 第 28 列起附上表 2 原表,供與原始小表逐列對照。
# 總計欄與總計列由表 2 的 n、churners 加總後計算(流失率 = 流失者加總 ÷ 人數加總),不是把各格流失率平均。
def write_sql_reference(ws, cells: pd.DataFrame) -> None:
    lookup = cells.set_index(["risk_tier", "value_tier"])
    for key, top in BLOCK_TOP.items():
        write_block_frame(ws, top, BLOCK_TITLE[key] + "(sql/06 [X2])", RISK_ORDER, "risk_tier", with_total=True)
        
        # 雙層迴圈,將中間 4 × 3 = 12 格的內容填入:外層跑四個風險層 r（列索引 i 為 0~3）,內層跑三個價值層 v（欄索引 j 為 0~2）。
        for i, r in enumerate(RISK_ORDER):
            for j, v in enumerate(VALUE_ORDER):
                # 用座標 (r, v) 去剛才建好的索引表找出對應指標 key 的數值。把 pandas 抓出來的單一數值（可能是 numpy 特殊數字型別）轉成純粹的 Python 數字，確保 Excel 能順利寫入
                ws.cell(top + 2 + i, 2 + j, lookup.loc[(r, v), key].item()) 
            
            # 以下這三行還在外層迴圈（同一風險層 r）裡面，負責寫入最右邊第 5 欄（E 欄）的「列總計」:該風險層下,(1)三個價值層的人數加總、(2)三個價值層的流失人數加總,先建立一個有三種指標總計的臨時字典,再用[key]根據現在正在畫的特定區塊抓出對應的值和(3)重算流失率,將三個價值層各自的三種指標的總計數字寫入第五欄
            row_n = int(lookup.loc[r, "n"].sum())        
            row_c = int(lookup.loc[r, "churners"].sum())
            ws.cell(top + 2 + i, 5, {"n": row_n, "churners": row_c, "churn_pct": pct_half_up(row_c, row_n)}[key])
        
        # 負責寫入 top + 6 列 (最底層列)的「欄總計」(按價值層 1, 2, 3 分別加總):該價值層下,(1)四列的人數加總、(2)四列的流失人數加總,先建立一個有三種指標總計的臨時字典,再用[key]根據現在正在畫的特定區塊抓出對應的值和(3)重算流失率,將四個風險層各自的三種指標的總計數字寫入對應的 B、C、D 欄的總計列
        for j, v in enumerate(VALUE_ORDER):
            col = cells[cells["value_tier"] == v]          # 從 cells 表中篩選出價值層等於 v 的那 4 列資料
            col_n, col_c = int(col["n"].sum()), int(col["churners"].sum())
            ws.cell(top + 6, 2 + j, {"n": col_n, "churners": col_c, "churn_pct": pct_half_up(col_c, col_n)}[key])

        # 寫入右下角交叉點(top + 6 列、第 5 欄)的「總計中的總計（Grand Total）」,直接帶入全體總人數 10,127 與總流失數 1,627,並依此計算總流失率,將三種指標的總計數字填入
        ws.cell(top + 6, 5, {"n": EXPECTED_ROWS, "churners": EXPECTED_CHURNERS,
                             "churn_pct": pct_half_up(EXPECTED_CHURNERS, EXPECTED_ROWS)}[key])
        # 如果目前正在處理的是流失率（churn_pct）區塊，就把中間包含總計的所有數字格子（列 top+2 到 top+6，欄 2 到 5），全部設定數字顯示格式為 "0.00"（強制顯示兩位小數，例如 16.1 會顯示成 16.10）
        if key == "churn_pct":
            for r in range(top + 2, top + 7):
                for c in range(2, 6):
                    ws.cell(r, c).number_format = "0.00"
    # 上面三個區塊畫完剛好停在第 25 列。這裡在第 28 列 A 欄寫上小標題，然後用 ws.append 緊接著在第 29 列寫入表頭、第 30～41 列寫入表 2 的 12 列原始數據，方便往下捲動時直接核對
    ws.cell(28, 1, "表 2 原表(data/processed/mart_matrix_cells.csv)").font = BOLD
    ws.append(list(cells.columns))
    for row in cells.itertuples(index=False):
        ws.append(list(row))
# ----------


# ----------
# check 工作表:兩條核對路徑的區塊框架;待填公式的儲存格標黃底,公式由執行者輸入
def write_check(ws) -> None:
    # 畫出路徑 A（第 1～25 列）的三個區塊
    # 雙層迴圈走訪中間 5 × 4（含總計）的所有空格（列 top+2 到 top+6，欄 2 到 5），把背景色（.fill）填成黃色（YELLOW），提醒使用者這裡要填公式
    for key, top in BLOCK_TOP.items():
        write_block_frame(ws, top, "路徑 A|" + BLOCK_TITLE[key] + ":pivot − sql_reference", RISK_ORDER, "risk_tier", with_total=True)
        for r in range(top + 2, top + 7):
            for c in range(2, 6):
                ws.cell(r, c).fill = YELLOW
    
    # 畫出路徑 B（第 28～51 列）的三個區塊
    # 傳入的是數字標籤 RISK_ORDER_NUM（[3, 2, 1, 0]），表頭為 "risk_tier_order"，而且 with_total=False（路徑 B 不需要算總計列與總計欄）。
    # 因為沒有總計，所以填黃底的範圍縮小為中間 4 × 3 = 12 格（列 top+2 到 top+5，欄 2 到 4）
    for key, top in PATH_B_TOP.items():
        write_block_frame(ws, top, "路徑 B|" + BLOCK_TITLE[key] + ":COUNTIFS / SUMIFS 重算 − sql_reference",
                          RISK_ORDER_NUM, "risk_tier_order", with_total=False)
        for r in range(top + 2, top + 6):
            for c in range(2, 5):
                ws.cell(r, c).fill = YELLOW
    # 在右上角第 1 列第 7 欄（G1）寫上總驗算標題，並把正下方的 G2 儲存格填成黃底（之後要在 G2 寫一個 SUM 公式把所有黃底格子的絕對值加起來，確認總誤差為 0）
    ws.cell(1, 7, "全部差值的絕對值加總(必須等於 0)").font = BOLD
    ws.cell(2, 7).fill = YELLOW
    # 手動調寬 A 欄（寬度設為 16，避免 risk_tier_order 被截斷）與 G 欄（寬度設為 34，讓長標題能完整顯示）
    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["G"].width = 34
# ----------


# ----------
# notes 工作表:做法、核對規則、結論與限制。第 14 項「結論」是公式,依 check!G2 的值顯示核對結果,check 未填完時顯示「尚未完成核對」。

# 一、check!G2 代表「check 這張工作表的 G2 儲存格」(工作表名稱!儲存格座標 代表「跨工作表引用」)。write_check 函式在 check 表的 G2 填成黃底。
# 二、怎麼和 check 表核對 (全自動連動核對):
# (1) check 表裡總共有 96 個黃底格子（路徑 A 有 3 個區塊 × 20 格 = 60 格；路徑 B 有 3 個區塊 × 12 格 = 36 格），每一格都是在算「試算表算出來的結果 − 資料庫標準答案」。只要兩邊完全一致，這 96 個格子裡面的數字全部都會是 0。在 Google 試算表把這 96 格填好公式後，最後會在 check!G2 輸入一個總加總公式(例如把這 96 格取 ABS 絕對值後全部 SUM 起來，避免正負誤差互相抵消)。
# (2) notes 工作表第 14 項的「結論」格子預先寫好雙層 if 判斷式,依 check!G2 的狀態自動切換顯示文字: (1) 還沒填 G2 時（空白 ""）：自動顯示「尚未完成核對」;(2) G2 算出來等於 0 時：自動顯示「核對通過（96 個差值全為 0...）」;(3) G2 不等於 0 時：自動跳出警告「核對未通過：check!G2 不等於 0...」。若用 Python 條件判斷結構會是：
# if check_G2 == "":
#     print("尚未完成核對")
# elif check_G2 == 0:
#     print("路徑 A 的 60 個差值...完全相同。")
# else:  # <-- 也就是公式最後那個逗號後面的字串！
#     print("核對未通過:check!G2 不等於 0,請檢查樞紐分析表設定與公式。")
# (3)「結論」格的第二個字串是以 =IF(...)（等號開頭）寫成,當 openpyxl 將「以等號開頭的字串」寫進 Excel 儲存格時，試算表軟體會自動將其認成「活的公式」而不是純文字。所以一打開試算表，這格就會立刻開始運作並偵測 check!G2 的值。

NOTES = [
    ("目的", "以試算表樞紐分析表重現 sql/06 [X2] 的 12 格矩陣(人數、流失者、流失率),並與 SQL 結果逐格核對,確認同一份明細在 SQL 與試算表算出相同的數字。"),
    ("資料來源", "data 工作表 = data/processed/mart_customer_segments.csv(表 1,10,127 列 × 24 欄);sql_reference 工作表 = data/processed/mart_matrix_cells.csv(表 2,12 列);兩檔由 src/export_mart.py 依 sql/06 產生,欄位定義見 data/processed/README.md。"),
    ("樞紐分析表與 SQL 的對應", "列(Rows)= GROUP BY 的第一個鍵 risk_tier;欄(Columns)= GROUP BY 的第二個鍵 value_tier,攤開成橫向;值(Values)= 彙總函式:clientnum 計數對應 COUNT(*),is_churned 加總對應 SUM(is_churned),is_churned 平均值對應 AVG(is_churned);總計列與總計欄 = 只依其中一個鍵分組的結果。"),
    ("樞紐分析表設定", "三張樞紐分析表的範圍都是 data!A1:X10128,列 risk_tier(遞減,3+ 在最上方)、欄 value_tier(遞增);pivot!A1 為人數、pivot!A10 為流失者、pivot!A19 為流失率(百分比,小數兩位)。"),
    ("欄用 value_tier 的原因", "value_tier 是整數 1、2、3,依數值排序即為價值由低到高;value_tier_label 是文字 Low / Mid / High,若依字典序會排成 High、Low、Mid,打亂價值順序。"),
    ("核對路徑 A", "check 第 1 至 25 列 = 以 GETPIVOTDATA 依值的名稱與列欄項目取出樞紐分析表的值 − sql_reference 同位置儲存格;列欄項目用 $A3、B$2 這類混合引用讀取 check 工作表自己的列標籤與欄標籤,每個區塊以 4 個公式(12 格、列總計、欄總計、總計)填滿。這條路徑檢查樞紐分析表的結果。"),
    ("核對路徑 B", "check 第 28 至 51 列 = 以 COUNTIFS / SUMIFS 從 data 工作表直接重算 − sql_reference,不經過樞紐分析表,是第二條獨立路徑。公式中 $A30 鎖定欄($ 在欄號前,公式貼到任何一欄都讀 A 欄的列標籤(風險層),列號則跟著移動)、B$29 鎖定列($ 在列號前,公式貼到任何一列都讀第 29 列的欄標籤(價值層),欄號則跟著移動),所以同一個公式填滿 12 格時,每一格都對應自己的風險層與價值層;條件欄用 risk_tier_order(整數),避免文字 '0' 與數字 0 比對不一致。"),
    ("用 GETPIVOTDATA 而不直接引用儲存格的原因", "樞紐分析表的版面由打開檔案的軟體重新排版,不同軟體或版本的排法不同;以 Mac 版 LibreOffice 開啟本檔時,樞紐分析表少了第一列(值的名稱),整張表上移一列,直接引用儲存格(例如 pivot!B3)會讀到錯誤的格子。GETPIVOTDATA 依值的名稱與列欄項目取值,不受版面影響,在 Google 試算表與 LibreOffice 都取到相同的值。最初選擇直接引用儲存格,是擔心下載成 .xlsx 後樞紐分析表變成靜態數字而使 GETPIVOTDATA 失效;實測下載後仍為樞紐分析表物件,此顧慮不成立,因此決定使用 GETPIVOTDATA。決策理由見決策日誌 [M8-6]。"),
    ("比對規則一:整數", "人數與流失者是整數,差值必須正好是 0,不設容許誤差。"),
    ("比對規則二:比率", "流失率是小數,先把樞紐分析表的平均值換成百分比並取到小數兩位(ROUND(值 × 100, 2)),與 SQL 的 ROUND(…, 2) 位數相同後再相減;若直接相減而未取到小數兩位的小數,會因浮點數表示而出現極小的非零差值。"),
    ("比對規則三:比率不能直接平均", "合併數格的流失率要用「流失者加總 ÷ 人數加總」,不能把各格流失率直接平均;樞紐分析表的總計對 is_churned 取平均,等同對全部明細取平均,所以總計正確。例:搶救區兩格直接平均得出流失率 59.8%,但正確值為 (44 + 119) ÷ (50 + 376) = 38.3%(data/processed/README.md 第 2 節)。"),
    ("總計的意義", "樞紐分析表的總計為 10,127 人、1,627 位流失者、16.07%,與 src/cleaning.py 的三個不變式相同,是另一次資料對帳。"),
    ("資料更新時", "Google 試算表的樞紐分析表在 data 工作表改變後會自動重算;Excel 的樞紐分析表須執行「重新整理」(Refresh)才會更新。check 工作表的公式在兩種工具中都會自動重算。"),
    ("結論", '=IF(check!G2="","尚未完成核對",IF(check!G2=0,"路徑 A 的 60 個差值(含總計)與路徑 B 的 36 個差值全為 0:試算表樞紐分析表與 COUNTIFS / SUMIFS 算出的 12 格人數、流失者、流失率,與 sql/06 [X2] 完全相同。","核對未通過:check!G2 不等於 0,請檢查樞紐分析表設定與公式。"))'),
    ("限制", "本檔只核對 12 格與總計的人數、流失者、流失率;旗標占比與平均年消費不在核對範圍(已由 sql/06 [X2] 的輸出樣貌逐格核對)。下載成 .xlsx 後仍為樞紐分析表物件(檔案內有三份樞紐分析表定義,來源 data!A1:X10128,打開檔案時自動重新整理);檔案只保存樞紐分析表的設定、不保存計算結果,須以支援樞紐分析表的試算表軟體(Excel、Google 試算表、LibreOffice)開啟才會顯示數字,且各軟體的排版可能不同,所以 check 路徑 A 以 GETPIVOTDATA 取值。"),
]

# 接收目標工作表,將上方 15 條說明寫進 notes 工作表,並調整欄位寬度與文字換行,將文件做好排版
def write_notes(ws) -> None:    
    ws.append(["項目", "內容"])                   # 在空工作表 notes 的第 1 列寫入兩個表頭欄位：A1 是「項目」，B1 是「內容」
    for c in ws[1]:                              # 選出第 1 列的所有儲存格（A1 和 B1），將字體設為粗體（BOLD）。
        c.font = BOLD

    # 走訪 NOTES 清單，同時產生從 1 開始的流水編號 i（預設是從 0 開始，這裡特別指定 start=1)。(item, text)：tuple 解包。直接把清單裡每一組 ("目的", "以試算表...") 拆成兩個變數，標題放進 item，內文放進 text。
    for i, (item, text) in enumerate(NOTES, start=1):     
        # 組裝成兩欄寫入工作表。例如第一圈會寫入 ["1. 目的", "以試算表樞紐分析表..."]，依序往下排到第 16 列。
        ws.append([f"{i}. {item}", text])        
    ws.column_dimensions["A"].width = 30         # 手動設定 A 欄寬 30
    ws.column_dimensions["B"].width = 120        # 手動設定 B 欄寬 120 (要放長篇說明,寬一點避免文字擁擠難讀)
    
    # 從第 2 列開始（跳過第 1 列標題）逐列取得所有資料列，直到最後一列
    for row in ws.iter_rows(min_row=2):
        # 走訪該列裡的每一個儲存格（A 欄與 B 欄）
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")   # 設定儲存格的對齊樣式:自動換行、靠上對齊
# ========================================================================





# ========================================================================
# ---------- 組成與存檔 ----------

def build_workbook(customers: pd.DataFrame, cells: pd.DataFrame) -> Workbook:
    """依 data、pivot、sql_reference、check、notes 的順序建立五張工作表。
    建立一個全新的 Excel 檔案物件,並依指定順序塞入五張工作表。
    前面讀進來的兩張資料表 customers 與 cells,最後回傳一個 openpyxl 的活頁簿物件(Workbook)"""

    # 建立一個全新的空白 Excel 活頁簿（變數通常簡稱為 wb）:每次呼叫 Workbook() 時，它預設都會自動附帶一張空白工作表（預設名稱叫 "Sheet"），而且這張表會處於「目前作用中（active）」的狀態。
    wb = Workbook()                   
    
    # wb.active：取得活頁簿裡那張預設附帶的第一張工作表
    # 先呼叫 write_data 把一萬多筆客戶資料寫進這張表，接著透過 .title = "data" 把它的標籤名稱從 "Sheet" 改名為 "data"
    write_data(wb.active, customers)
    wb.active.title = "data"
    
    # 在目前工作表的最右邊新增第二張工作表，命名為 "pivot"。因為這張表是之後要去 Google 試算表手動拉樞紐分析表要用的，所以這裡完全不填入任何東西，直接留空。
    wb.create_sheet("pivot")    # 留空:三張樞紐分析表分別放在 A1、A10、A19
    
    # 先用 wb.create_sheet("sql_reference") 新增第三張工作表，並直接把回傳的工作表物件交給 write_sql_reference 函式，填入 cells 這張表內的真實資料。
    # write_sql_reference 函式的功能:原本的 cells 檔案是一個扁平的 12 列長條清單（每一列代表一個組合），長得跟樞紐分析表的「格子狀」不一樣，人眼很難直接比對。所以 write_sql_reference 函式就是「把 cells 裡的真實數據拿出來，重新排成跟樞紐分析表一模一樣的三個九宮格（十二宮格）版面，並補上總計」。這樣之後在試算表裡拉好樞紐分析表後，就能直接用「算出的格子」減去「sql_reference 工作表同一位置的標準答案格子」，只要減出來全都是 0，就代表操作無誤
    write_sql_reference(wb.create_sheet("sql_reference"), cells)
    
    # 依序新增第四張 "check"（核對表）與第五張 "notes"（說明書），並各自呼叫對應的函式將內容與樣式畫上去
    write_check(wb.create_sheet("check"))
    write_notes(wb.create_sheet("notes"))
    
    # 將這本已經裝好五張工作表的完整活頁簿 wb 回傳，交給下一個函式執行
    return wb


def save_workbook(wb: Workbook) -> None:
    """若檔案已存在就中止建立此 workbook,避免覆寫「已手動建立的樞紐分析表的版本」。"""
    if OUT_PATH.exists():
        raise SystemExit(f"{OUT_PATH} 已存在;為避免覆寫手動建立的樞紐分析表與公式,本腳本中止。若確定要重建試算表樞紐核對檔骨架,請先自行刪除該檔。")
    wb.save(OUT_PATH)
# ========================================================================





# ========================================================================
# ---------- 主流程 ----------

def main() -> None:
    # 呼叫第一步的 load_tables() 函式，讀取兩份 CSV 檔案，並利用「tuple 解包」同時把回傳的兩張資料表存進 customers 與 cells 變數
    customers, cells = load_tables() 
    print(f"load_tables    : 表 1 {customers.shape[0]:,} 列 × {customers.shape[1]} 欄、表 2 {cells.shape[0]} 列")

    # 呼叫 validate_tables 函式，執行五項防呆檢查。如果任何一項不符，程式會在第一行就報錯中止，不會走到第二行 print(...)
    validate_tables(customers, cells)
    print(f"validate_tables: 5/5 通過(列數 {EXPECTED_ROWS:,}、clientnum 唯一、流失者 {EXPECTED_CHURNERS:,}、12 格、表 2 加總等於表 1)")
    
    # 呼叫 build_workbook 函式，在記憶體中組裝好「包含五張工作表的 Excel 活頁簿」，存進變數 wb
    wb = build_workbook(customers, cells)
    
    # 呼叫 save_workbook(wb) 函式，檢查此 workbook 檔案是否已存在並寫入硬碟，若檢查通過,在終端機印出最終的存檔路徑與下一步提醒
    save_workbook(wb)
    print(f"save_workbook  : {OUT_PATH}(data、pivot、sql_reference、check、notes 五張工作表;pivot 與 check 的黃底儲存格待手動建立)")


if __name__ == "__main__":
    main()



# ========================================================================
# 語法筆記:
# 1.用「Decimal 的 ROUND_HALF_UP」,與「試算表 ROUND」及「PostgreSQL ROUND」的進位方式相同,都是採「四捨五入」這個進位方式。
# 2.Python 內建 round() 遇到 .xx5 採「四捨六入五成雙(遇到 5 時會看前一位是奇數或偶數,奇進偶不進, 例如 2.345 會捨去變成 2.34)」且受二進位浮點數誤差(例如:2.675 在電腦實際儲存的值可能是 2.6749999...,但 Python 甚至沒機會判斷五,就直接無條件捨去變成 2.67)影響,結果可能與試算表差 0.01 (因為這份資料的流失率百分比取到小數點後第二位,因此若在最後一位數發生是否進位的分歧,相差的最小單位就是 0.01),所以不用 Python 內建的 round()。
# 3.這份腳本在做自動化核對時(在 check 工作表裡會用「樞紐分析表算出的數字」減去「Python 產出的標準答案」,預期所有格子都要等於 0 (代表兩邊完全一致，沒有拉錯欄位或漏掉資料),若因為進位方式不同,導致核對時出現 -0.01 或 0.01,就無法判斷是「進位誤差」或「資料真的算錯」,失去自動化核對的意義。
# 4.使用 Python 標準庫 decimal 的十進位精確數字型別,避免電腦二進位小數的誤差 (例如 0.1 + 0.2 = 0.30000000000000004 的問題))
# 5.quantize(Decimal)是 Decimal 物件專屬的四捨五入方法,括號內的 0.01 指定要保留到小數點後第二位
# 6.rounding=ROUND_HALF_UP:明確指定進位規則為傳統的四捨五入,遇到 5 就無條件進位
# 7.算完後再把 Decimal 物件轉回 Python 一般的浮點數 (float),方便寫入 Excel 儲存格,並回傳
# 8.openpyxl 套件的一個重要規則: ws.cell(列號, 欄號, 寫入的值),其中「列」和「欄」都是從 1 開始算的數字。(1) ws:要寫入的目標工作表物件。(2) top 是 int,此區塊的起始列號。(3) title 是 str,此區塊最上方的標題文字。(4) row_labels 是 list,表示「左側列標籤的清單」(例如:["3+", "2", "1", "0"]。(5) row_header 是 str,表示「左上角交叉格子的欄位名稱」(例如:"risk_tier"))。(6) with_total 是 bool,決定這個表格要不要加上右邊與下面的 "Total"(總計)標籤。
# 9.NOTES 第七項:
# $A30 的意思：「列標籤固定在 A 欄」,圖釘釘在 A 前面（$A），30 前面沒有釘。因此,無論把公式往右複製到 B 欄、C 欄還是 D 欄，永遠都會守在 A 欄找風險層；但當你往下複製到第 31、32、33 列時，列號可以跟著往下變（30 → 31 → 32 → 33）。結果：貼到 C31 時，$A30 變成 $A31（剛好抓到第 31 列最左邊的風險層 2）。
# B$29 的意思：「欄標籤固定在第 29 列」,圖釘釘在 29 前面（$29），B 前面沒有釘。因此,無論把公式往下複製到第 30、31、32、33 列，永遠都會守在第 29 列找價值層；但當你往右複製到 C 欄、D 欄時，欄號可以跟著往右變（B → C → D）。結果：貼到 C31 時，B$29 變成 C$29（剛好抓到 C 欄最上面的價值層 2）。
# ========================================================================