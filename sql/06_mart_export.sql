-- sql/06_mart_export.sql — M8 mart 層匯出:供 Tableau Public 儀表板、Excel／Google Sheets 樞紐核對、決策備忘錄、簡報引用的四張表
-- 執行(psql 預覽與核對):docker exec -i churnlens-pg psql -U postgres -d churnlens < sql/06_mart_export.sql
-- 執行(正式匯出 CSV):python -m src.export_mart(讀取本檔的 [X1]–[X4] 查詢全文、核對不變式(invariant)後,寫入 data/processed/;見本檔「註 3」)

-- 目的:
-- 1.把 (1) M5 定案的「客戶分群結果」(四個行為旗標、命中數、價值層、策略區、加碼回饋旗標)與 (2)  M7 使用的人口屬性分組(性別、年齡組)、(3) M2 使用的在冊年段,整理成「一列一客戶」的客戶層級表,作為「儀表板所有篩選器與圖表」的唯一資料來源(待驗證事項 #13);
-- 2.把 notebook 05 第 3 節的「12 格矩陣」、第 4 節的「四個策略區」彙總、第 8 節的「名單方案總表」,各匯出成一張已彙總的小表(待驗證事項 #30);
-- 3.讓「同一套分群邏輯(旗標門檻、NTILE 排序鍵、策略區 CASE 順序)」只在 SQL 定義一次,下游的 Tableau、試算表、備忘錄、簡報只引用、不重算(「一個數字只有一個來源」,決策日誌 [M8-0]、[M8-5])。
-- 支持的決策:問題定義書決策 1(挽留資源優先投放在哪些客群)的「交付形式」:決策者不讀 notebook,讀「儀表板、備忘錄與簡報」;本檔是這三者共同的資料來源。
-- 對應文件:src/export_mart.py(執行匯出與核對)、data/processed/README.md(資料字典:每張表的粒度與每一欄的定義)、notebooks/05_segmentation_strategy.ipynb(分群邏輯的判讀)、dashboard/README.md(儀表板設計)。
-- 不在本檔做的事:(1) 不寫入資料庫任何永久物件(mart 層以 CSV 形式存在 data/processed/,原因見註 1);(2) 不做 CSV 檔案的寫出與 assert 核對(由 src/export_mart.py 負責,原因見註 3);(3) 不重新定義任何分群規則(全部沿用 sql/04、sql/05 的分群規則)。


-- 本檔查詢索引(順序即執行順序):
--   [X0]    暫存檢視表 mart_base:沿用 sql/05 [E0] 的 m6_base 定義(四旗標、命中數、價值層、風險層、策略區、加碼回饋旗標),
--           再加上 sql/04 [S1-補2] 的兩個組合欄位(shallow_and_low、contact_5plus)、人口屬性分組(gender、age_band)與在冊年段(tenure_band) (此為這整個檔案的基礎)
--   [X1]    表 1 客戶層級表 mart_customer_segments(一列一客戶,10,127 列) (儀表板篩選器、KPI、關鍵維度流失率、tenure 曲線;試算表樞紐的資料來源)
--   [X2]    表 2 12 格矩陣 mart_matrix_cells(一列一格,12 列;sql/04 [S1] 與 [S1-補4] 合併) (儀表板左側矩陣;試算表樞紐核對的 SQL 參考答案)
--   [X3]    表 3 四個策略區彙總 mart_zone_summary(一列一策略區,4 列;sql/04 [S1-補3] 原樣) (儀表板 KPI 列;決策備忘錄與簡報引用)
--   [X4]    表 4 名單方案總表的數字欄 mart_action_list(一列一名單方案,6 列;notebook 05 第 8 節總表的數字部分) (儀表板名單表;儀表板文字欄由 src/export_mart.py 補入)
--   [X-核對] 五段核對查詢:總客戶人數與流失率、策略區人數、年齡組人數、在冊年段人數、加碼回饋人數 (執行前述查詢指令後,將輸出與既有模組的數字逐一比對)


-- 本檔沿用的定義(全部不改,理由與取捨見各原始檔):
-- 1.四個旗標(sql/02 階段 C、notebook 02 Cell C-1):低活躍 total_trans_ct <= 61、零動用 avg_utilization_ratio = 0、淺關係 total_relationship_count <= 2、高聯繫 contacts_count_12_mon >= 4;命中數 = 四個 0/1 相加。
-- 2.價值層(sql/04 [S1]、決策日誌 [M5-1]):total_trans_amt 的 NTILE(3),ORDER BY total_trans_amt, clientnum(第二排序鍵確保任何環境下的排序分層結果相同);邊界約為 2,567 / 4,476 元。
-- 3.風險層與四個策略區(sql/04 [S1-補2]):risk_tier 為 '0' / '1' / '2' / '3+';zone 的 CASE 先判「命中 ≥2 且價值層 3 → 1_rescue」、再判「命中 ≥2 → 2_low_cost」、再判「價值層 3 → 3_deepen」、其餘 4_monitor(順序不可對調,sql/04 語法筆記 (6):CASE 的規則是「由上往下檢查 WHEN 條件,第一個成立的就決定結果,後面的不再看」,若先寫「命中 ≥2 → 2_low_cost」,一位命中 3、價值層 3 的客戶會在第一個 WHEN 就被歸入低成本區,搶救區就會是空的。)。
-- 4.加碼回饋旗標(sql/05 [E0]、notebook 05 第 5 節):(zone = '2_low_cost' AND total_amt_chng_q4_q1 < 0.50)::int,全體 10,127 人中 308 人的此旗標為 1。
-- 5.兩個組合欄位(sql/04 [S1-補2]):shallow_and_low = shallow_rel × low_activity(待驗證事項 #21);contact_5plus = (contacts_count_12_mon >= 5)::int(待驗證事項 #10-a)。
-- 6.年齡組(notebook 07 Cell M7-4):固定年段 26–35 / 36–45 / 46–55 / 56–73;資料集年齡最小 26、最大 73,四組人數 919 / 3,742 / 4,135 / 1,331。
-- 7.在冊年段(sql/03 [D1]、決策日誌 [M2-11]):13–24 / 25–36 / 37–48 / 49–56 個月,對應往來的第 2 / 3 / 4 / 5 年;四段人數 847 / 5,418 / 3,207 / 655。


-- 本檔新增的定義(只新增「標籤欄」與「排序欄」,不新增任何分析邏輯):
-- 1.zone_label:策略區的英文可讀名稱(Rescue / Low-cost / Deepen / Monitor),供儀表板顯示;zone 欄(1_rescue 等代碼)保留作為排序鍵與 notebook 對照。圖內文字一律採英文,沿用決策日誌 [M2-12]。
-- 2.value_tier_label:價值層的英文可讀名稱(Low / Mid / High),供儀表板顯示;value_tier 欄(1 / 2 / 3)保留作為排序鍵。
-- 3.risk_tier_order:風險層的排序鍵(0 / 1 / 2 / 3);原因:risk_tier 是文字,目前的值 '0'、'1'、'2'、'3+' 依文字排序剛好與風險高低一致(sql/04 語法筆記 (4)),但若日後顯示文字改成 Low / Mid / High / Very high 這類名稱,文字排序就會打亂風險順序;儀表板依 risk_tier_order 的數值排序,風險軸順序不受顯示文字影響。本檔 [X2] 的 ORDER BY 也用此欄位排序,而不是用 risk_tier(文字)排序;
-- 在 Tableau 裡,矩陣風險軸的「risk_tier 顯示順序」也會設定成「依 risk_tier_order 欄位的數值排列」(Tableau 排序設定中的 Sort by Field 功能),所以 risk_tier 的顯示文字若日後改名,風險軸仍依命中旗標數由少到多(或由多到少)排列,不會變成依文字排序。
-- 4.is_churned 以 ::int 輸出為 0 / 1,不輸出 PostgreSQL 的布林值 t / f;原因:試算表的 AVERAGEIFS 與 Tableau 的 AVG 對 0/1 可直接算出流失率,對 t/f 文字不能(本案會在資料字典註明「1 = 已流失」)。


-- 本檔的設計原則(mart 層的業界通則與本案做法;完整說明見 data/processed/README.md 第 1 節,決策理由見決策日誌 [M8-5]):
-- 1.一表一粒度(grain):每張表的第一行註解寫明「一列 = 什麼」。表 1 一列一客戶、表 2 一列一格、表 3 一列一策略區、表 4 一列一名單方案。
-- 2.指標只定義一次:所有旗標、分層、策略區的計算只出現在 [X0];表 2 至表 4 都從 [X0] 彙總,Tableau 與試算表不重寫任何 CASE 或門檻。
-- 3.匯出前做「資料對帳」(reconciliation):匯出的表加總後,必須等於既有模組已核對過的真實數值(10,127 人、16.07%、四區 426 / 2,050 / 2,949 / 4,702、12 格 n 加總 10,127、流失者加總 1,627、加碼回饋 308);本檔 [X-核對] 供人工比對,src/export_mart.py 以 assert 自動比對,任一數值不符,就中止執行、不把四張 CSV 寫進 data/processed/(不把查詢結果存成 CSV 檔案);資料夾裡不會出現任何一張錯誤的 mart 表,儀表板就不會讀到錯的數字。
-- 4.欄位名穩定、人類可讀:欄位名與 notebook 05、07 及 sql/04、sql/05 完全相同,讀者在 notebook 看到的名字,在 CSV 裡找得到同一個欄。
-- 5.資料最小化原則 (M7):表 1 只帶「儀表板與核對需要的欄位」;信用額度、收入、教育程度、婚姻狀態等與儀表板無關的欄位不匯出。is_churned 欄位保留的理由與限制見註 2。


-- 本檔案與 sql/05 [E0] 的差別:本檔案沒有「平衡檢查用的七個行為變數與 credit_limit(信用額度欄位)」(儀表板不需要),多了 shallow_and_low、contact_5plus、age_band、tenure_band、months_on_book 與三個顯示用欄位(zone_label、value_tier_label、risk_tier_order)。
-- 「旗標定義、價值層切法、策略區規則、加碼回饋條件」與 sql/04、sql/05 完全相同,因此四區人數必須等於 426 / 2,050 / 2,949 / 4,702、extra_reward = 1 的人數必須等於 308([X-核對] 第 2、5 段)。


-- ============================================================
-- [X0] 暫存檢視表 mart_base:M5 客戶層級表 + 加碼回饋旗標 + 兩個組合欄位 + 人口屬性分組 + 在冊年段 + 顯示用標籤
-- 流程:(1) CTE flags:四個旗標 0/1 與後續需要的原始欄位;(2) CTE scored:命中數、價值層;(3) CTE zoned:風險層、策略區;(4) 最外層:加碼回饋旗標、組合欄位、年齡組、在冊年段、標籤與排序欄。


-- [X0] 輸出樣貌:(檢視表共 10,127 rows、24 欄;本檔只印前 12 欄的前 5 列供核對分群欄位,依 clientnum 排序)
-- clientnum | is_churned | zone       | risk_tier | value_tier | hit_count | low_activity | zero_util | shallow_rel | high_contact | extra_reward | age_band
-- 708082083 | 0          | 3_deepen   | 0         | 3          | 0         | 0            | 0         | 0           | 0            | 0            | 36-45
-- 708083283 | 1          | 4_monitor  | 1         | 1          | 1         | 1            | 0         | 0           | 0            | 0            | 56-73
-- 708084558 | 1          | 4_monitor  | 1         | 1          | 1         | 1            | 0         | 0           | 0            | 0            | 46-55
-- 708085458 | 0          | 4_monitor  | 1         | 2          | 1         | 0            | 1         | 0           | 0            | 0            | 26-35
-- 708086958 | 0          | 4_monitor  | 1         | 2          | 1         | 1            | 0         | 0           | 0            | 0            | 46-55
-- 核對紀錄(執行通過):前 5 列的 zone、risk_tier、value_tier、hit_count、四個旗標與 sql/04 [S1-補2] 及 sql/05 [E0] 的前 5 列完全相同(同一批客戶、同一套規則);is_churned 由 f / t 變為 0 / 1;age_band 與 [X1] 的 customer_age(45 / 58 / 46 / 34 / 49)對應正確。
-- ============================================================
DROP VIEW IF EXISTS mart_base;

CREATE TEMP VIEW mart_base AS
WITH flags AS (
    SELECT clientnum, is_churned,
           (total_trans_ct <= 61)::int           AS low_activity,
           (avg_utilization_ratio = 0)::int       AS zero_util,
           (total_relationship_count <= 2)::int   AS shallow_rel,
           (contacts_count_12_mon >= 4)::int      AS high_contact,
           total_trans_amt, total_trans_ct, total_amt_chng_q4_q1, contacts_count_12_mon,
           gender, customer_age, months_on_book
    FROM clean.customers
),
scored AS (
    SELECT *,
           low_activity + zero_util + shallow_rel + high_contact AS hit_count,
           NTILE(3) OVER (ORDER BY total_trans_amt, clientnum)   AS value_tier
    FROM flags
),
zoned AS (
    SELECT *,
           CASE WHEN hit_count >= 3 THEN '3+' ELSE hit_count::text END AS risk_tier,
           CASE WHEN hit_count >= 2 AND value_tier = 3 THEN '1_rescue'
                WHEN hit_count >= 2                    THEN '2_low_cost'
                WHEN value_tier = 3                    THEN '3_deepen'
                ELSE                                        '4_monitor' END AS zone
    FROM scored
)
SELECT clientnum,
       is_churned::int                                                       AS is_churned,
       zone,
       CASE zone WHEN '1_rescue'   THEN 'Rescue'
                 WHEN '2_low_cost' THEN 'Low-cost'
                 WHEN '3_deepen'   THEN 'Deepen'
                 ELSE                   'Monitor' END                        AS zone_label,
       risk_tier,
       LEAST(hit_count, 3)                                                   AS risk_tier_order,
       value_tier,
       CASE value_tier WHEN 1 THEN 'Low' WHEN 2 THEN 'Mid' ELSE 'High' END    AS value_tier_label,
       hit_count,
       low_activity, zero_util, shallow_rel, high_contact,
       shallow_rel * low_activity                                            AS shallow_and_low,
       (contacts_count_12_mon >= 5)::int                                     AS contact_5plus,
       (zone = '2_low_cost' AND total_amt_chng_q4_q1 < 0.50)::int            AS extra_reward,
       total_trans_amt, total_trans_ct, total_amt_chng_q4_q1,
       gender,
       customer_age,
       CASE WHEN customer_age BETWEEN 26 AND 35 THEN '26-35'
            WHEN customer_age BETWEEN 36 AND 45 THEN '36-45'
            WHEN customer_age BETWEEN 46 AND 55 THEN '46-55'
            WHEN customer_age BETWEEN 56 AND 73 THEN '56-73'
            ELSE 'out_of_range' END                                          AS age_band,
       months_on_book,
       CASE WHEN months_on_book BETWEEN 13 AND 24 THEN '13-24'
            WHEN months_on_book BETWEEN 25 AND 36 THEN '25-36'
            WHEN months_on_book BETWEEN 37 AND 48 THEN '37-48'
            WHEN months_on_book BETWEEN 49 AND 56 THEN '49-56'
            ELSE 'out_of_range' END                                          AS tenure_band
FROM zoned;

SELECT clientnum, is_churned, zone, risk_tier, value_tier, hit_count,
       low_activity, zero_util, shallow_rel, high_contact, extra_reward, age_band
FROM mart_base ORDER BY clientnum LIMIT 5;
-- ============================================================
-- 語法筆記:
-- (1) is_churned::int:布林轉整數,true → 1、false → 0;下游工具對 0/1 取平均即流失率,對 t/f 文字無法計算(「本檔新增的定義」第 4 點)。
-- (2) LEAST(hit_count, 3):取兩個值中較小者;命中 3 與 4 都回傳 3,得到與 risk_tier 的 '3+' 對應的整數排序鍵 0 / 1 / 2 / 3。不另寫 CASE,一個函式即可。
-- (3) CASE zone WHEN '1_rescue' THEN … END:「簡單 CASE」寫法,把要比對的欄位寫在 CASE 之後,每個 WHEN 只寫值;與 sql/04 的「搜尋 CASE」(每個 WHEN 寫完整條件)結果相同,只是在「單一欄位對應多個標籤」時,寫法可以較短。
-- (4) age_band 與 tenure_band 的 ELSE 'out_of_range':防禦型寫法(sql/03 檔頭曾提醒 ELSE 會把超出範圍的值,在未發出警告的情況下,歸入最後一段)。本案資料的年齡為 26–73、在冊月數為 13–56,所以這一個分支不會有客戶落入;src/export_mart.py 會 assert「out_of_range 人數為 0」,若日後資料更新出現新值,匯出就會中止,而不是在未發出警告的情況下歸錯組。
-- (5) 本檔沿用 sql/05 的「DROP VIEW IF EXISTS + CREATE TEMP VIEW」寫法,使本檔可以在同一條資料庫連線內重複執行而不報「檢視表已存在」的錯誤(先刪舊的、再建新的);暫存檢視表 mart_base 在連線結束後自動消失,不會在資料庫留下任何物件(sql/04 語法筆記 (5))。
-- ============================================================



-- ============================================================
-- [X1] 表 1 客戶層級表 mart_customer_segments:一列一客戶(grain = customer),10,127 列、24 欄
-- 目的:(1) 儀表板的「唯一事實來源」。四個篩選器(策略區、價值層、性別、年齡組)、KPI 列(全體與各區的流失率)、關鍵維度流失率(四個旗標、性別、年齡組)、tenure 曲線(在冊年段)全部由此表以 COUNT 與 AVG 算出;
--     (2) 試算表樞紐(data/processed/churn_pivot_summary.xlsx 的 data 工作表)也以此表為資料來源,樞紐表的 12 格與 [X2] 比對。
-- 欄位分五組(每一欄的定義見 data/processed/README.md):
--   (1) 識別與結果:clientnum、is_churned(0/1;只供回顧性分析算流失率,見註 2);
--   (2) 分群結果:zone、zone_label、risk_tier、risk_tier_order、value_tier、value_tier_label、hit_count;
--   (3) 旗標與條件:low_activity、zero_util、shallow_rel、high_contact、shallow_and_low、contact_5plus、extra_reward;
--   (4) 連續變數(儀表板的平均年消費,與試算表核對用):total_trans_amt、total_trans_ct、total_amt_chng_q4_q1;
--   (5) 人口屬性與在冊月數:gender、customer_age、age_band、months_on_book、tenure_band。
-- ORDER BY clientnum:固定列順序,使每次匯出的 CSV 逐列相同,git 的差異比對才有意義(同 M4 [M4-1]、sql/05 [E2] 的可重現性原則)。
-- 執行方式:src/export_mart.py 讀取下方「-- @@ X1 BEGIN」至「-- @@ X1 END」之間的查詢全文執行(不含 LIMIT);本檔接著另印前 5 列供作 psql 核對。

-- [X1] 輸出樣貌:(完整查詢為 10,127 rows;本檔印前 5 列、全部 24 欄,依 clientnum 排序)
-- clientnum | is_churned | zone | zone_label | risk_tier | risk_tier_order | value_tier | value_tier_label | hit_count | low_activity | zero_util | shallow_rel | high_contact | shallow_and_low | contact_5plus | extra_reward | total_trans_amt | total_trans_ct | total_amt_chng_q4_q1 | gender | customer_age | age_band | months_on_book | tenure_band
-- 708082083 | 0 | 3_deepen  | Deepen  | 0 | 0 | 3 | High | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 15149 | 111 | 0.831 | F | 45 | 36-45 | 36 | 25-36
-- 708083283 | 1 | 4_monitor | Monitor | 1 | 1 | 1 | Low  | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 |   992 |  21 | 0.992 | M | 58 | 56-73 | 45 | 37-48
-- 708084558 | 1 | 4_monitor | Monitor | 1 | 1 | 1 | Low  | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 |  1447 |  23 | 0     | M | 46 | 46-55 | 38 | 37-48
-- 708085458 | 0 | 4_monitor | Monitor | 1 | 1 | 2 | Mid  | 1 | 0 | 1 | 0 | 0 | 0 | 0 | 0 |  3940 |  82 | 0.827 | F | 34 | 26-35 | 24 | 13-24
-- 708086958 | 0 | 4_monitor | Monitor | 1 | 1 | 2 | Mid  | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 |  4369 |  59 | 0.598 | F | 49 | 46-55 | 41 | 37-48

-- 核對紀錄(執行通過):(a) total_trans_amt、total_trans_ct、total_amt_chng_q4_q1 前 5 列與 sql/04 [S1-補2]、[S3] 的前 5 列相同(15149/111/0.831、992/21/0.992、1447/23/0、3940/82/0.827、4369/59/0.598);(b) age_band 與 tenure_band 的組別歸屬與 customer_age、months_on_book 逐列對應(例如第 4 列 34 歲 → 26-35、在冊 24 個月 → 13-24,落在邊界的值仍歸入正確的年齡段);(c) 執行前預期「第 5 列 contact_5plus 應為 1」是本檔撰寫時的誤讀:sql/04 [S3] 第 5 列的 contacts_count_12_mon 是 2、months_inactive_12_mon 才是 5,實測 contact_5plus = 0 正確;此處如實記錄撰寫時的誤讀,查詢本身無誤。
-- ============================================================
-- @@ X1 BEGIN
SELECT clientnum, is_churned,
       zone, zone_label, risk_tier, risk_tier_order, value_tier, value_tier_label, hit_count,
       low_activity, zero_util, shallow_rel, high_contact, shallow_and_low, contact_5plus, extra_reward,
       total_trans_amt, total_trans_ct, total_amt_chng_q4_q1,
       gender, customer_age, age_band, months_on_book, tenure_band
FROM mart_base
ORDER BY clientnum
-- @@ X1 END
LIMIT 5;
-- ============================================================
-- 語法筆記:
-- (6) 「-- @@ X1 BEGIN / END」是本檔與 src/export_mart.py 之間的約定標記:Python 只擷取兩個標記之間的文字當作查詢執行,所以查詢本體不帶 LIMIT,也不帶結尾分號;本檔在 END 標記之後再接 LIMIT 5 與分號,讓 psql 執行本檔時只印 5 列預覽。同一段 SQL 同時服務「人工預覽」與「程式匯出」,不必同一份查詢抄兩份(抄兩份的風險是「改了一份卻忘了同步修改另一份」,sql/04 註 3 的「兩個版本不一致」問題)。[X2]–[X4] 的查詢結果都只有 4 至 12 列,不需要 LIMIT,所以約定標記內外相同。
-- ============================================================



-- ============================================================
-- [X2] 表 2 12 格矩陣 mart_matrix_cells:一列一格(grain = risk_tier × value_tier),12 列
-- 目的:(1) 儀表板左側「風險 × 價值矩陣」的資料來源(待驗證事項 #30);(2) 試算表樞紐核對的「SQL 參考答案」(churn_pivot_summary.xlsx 的 sql_reference 工作表),樞紐表算出的 n 與 churn_pct 必須與本表逐格相同。
-- 內容:sql/04 [S1] 的四個數字(n、churn_pct、churners、avg_trans_amt)加上 [S1-補4] 的六個占比(即 sql/04 [S1-補4] 輸出樣貌的最後六欄:low_activity_pct、zero_util_pct、shallow_rel_pct、high_contact_pct 四個旗標的命中占比,以及 shallow_and_low_pct、contact_5plus_pct 兩個組合欄位的占比;每一欄都是「該格中該欄為 1 的人數 ÷ 該格人數 × 100」),再加上該格所屬的策略區與顯示標籤;churn_pct 取小數兩位(與 [S1] 相同,核對時以兩位為準),占比取一位(與 [S1-補4] 相同)。
-- 排序:risk_tier_order 由高到低、value_tier 由低到高,與 notebook 05 Cell M5-7 的 cells 表相同(風險高的格排在上方)。

-- [X2] 輸出樣貌:(12 rows;數字必須與 sql/04 [S1]、[S1-補4] 逐格相同)
--  risk_tier | risk_tier_order | value_tier | value_tier_label | zone       | zone_label |  n   | churners | churn_pct | avg_trans_amt | low_activity_pct | zero_util_pct | shallow_rel_pct | high_contact_pct | shallow_and_low_pct | contact_5plus_pct
--  3+        | 3               | 1          | Low              | 2_low_cost | Low-cost   |  412 |   351    |  85.19    |   1,844       |  100.0  |  88.1  |  56.6  |  70.4  |  56.6  |  13.6
--  3+        | 3               | 2          | Mid              | 2_low_cost | Low-cost   |  105 |    75    |  71.43    |   2,987       |  100.0  |  94.3  |  53.3  |  60.0  |  53.3  |  17.1
--  3+        | 3               | 3          | High             | 1_rescue   | Rescue     |   50 |    44    |  88.00    |   6,520       |   82.0  |  94.0  |  86.0  |  48.0  |  68.0  |  14.0
--  2         | 2               | 1          | Low              | 2_low_cost | Low-cost   | 1093 |   465    |  42.54    |   1,799       |   99.8  |  46.1  |  13.7  |  40.3  |  13.7  |   4.8
--  2         | 2               | 2          | Mid              | 2_low_cost | Low-cost   |  440 |   117    |  26.59    |   3,350       |   68.4  |  64.5  |  17.7  |  49.3  |   9.1  |   6.4
--  2         | 2               | 3          | High             | 1_rescue   | Rescue     |  376 |   119    |  31.65    |   8,118       |   15.2  |  85.6  |  81.4  |  17.8  |   9.0  |   4.8
--  1         | 1               | 1          | Low              | 4_monitor  | Monitor    | 1801 |   249    |  13.83    |   1,726       |   97.3  |   1.6  |   0.0  |   1.1  |   0.0  |   0.2
--  1         | 1               | 2          | Mid              | 4_monitor  | Monitor    | 1320 |    60    |   4.55    |   3,748       |   26.7  |  34.8  |  11.7  |  26.8  |   0.0  |   2.6
--  1         | 1               | 3          | High             | 3_deepen   | Deepen     | 1695 |   109    |   6.43    |   8,441       |    3.2  |  21.4  |  66.8  |   8.6  |   0.0  |   0.8
--  0         | 0               | 1          | Low              | 4_monitor  | Monitor    |   70 |     3    |   4.29    |   2,342       |    0.0  |   0.0  |   0.0  |   0.0  |   0.0  |   0.0
--  0         | 0               | 2          | Mid              | 4_monitor  | Monitor    | 1511 |     0    |   0.00    |   3,917       |    0.0  |   0.0  |   0.0  |   0.0  |   0.0  |   0.0
--  0         | 0               | 3          | High             | 3_deepen   | Deepen     | 1254 |    35    |   2.79    |   6,590       |    0.0  |   0.0  |   0.0  |   0.0  |   0.0  |   0.0
-- 核對預期:n 加總 10,127、churners 加總 1,627;每一格的 zone 由該格的 risk_tier 與 value_tier 唯一決定(同一格內所有客戶的 zone 相同),所以 GROUP BY 可以直接把 zone 放進分組鍵而不會多出列數(見語法筆記 (7))。
-- ============================================================
-- @@ X2 BEGIN
SELECT risk_tier, risk_tier_order, value_tier, value_tier_label, zone, zone_label,
       COUNT(*)                                        AS n,
       SUM(is_churned)                                 AS churners,
       ROUND(100.0 * AVG(is_churned), 2)               AS churn_pct,
       ROUND(AVG(total_trans_amt)::numeric, 0)         AS avg_trans_amt,
       ROUND(100.0 * AVG(low_activity), 1)             AS low_activity_pct,
       ROUND(100.0 * AVG(zero_util), 1)                AS zero_util_pct,
       ROUND(100.0 * AVG(shallow_rel), 1)              AS shallow_rel_pct,
       ROUND(100.0 * AVG(high_contact), 1)             AS high_contact_pct,
       ROUND(100.0 * AVG(shallow_and_low), 1)          AS shallow_and_low_pct,
       ROUND(100.0 * AVG(contact_5plus), 1)            AS contact_5plus_pct
FROM mart_base
GROUP BY risk_tier, risk_tier_order, value_tier, value_tier_label, zone, zone_label
ORDER BY risk_tier_order DESC, value_tier
-- @@ X2 END
;
-- ============================================================
-- 語法筆記:
-- (7) GROUP BY 放入 zone 與三個標籤欄:SQL 規定 SELECT 裡沒有被彙總函式(例如:COUNT(*)、SUM())包住的欄位,都必須寫進 GROUP BY 裡。所以 zone、zone_label、value_tier_label、risk_tier_order 這幾個欄位都要放進 GROUP BY 語句裡,但因為這幾個欄位都是由 risk_tier 與 value_tier 唯一決定的(同一格的客戶這四欄的值完全相同),所以把它們加進 GROUP BY 也不會因此把 12 格切得更細,列數仍是 12;
-- 自帶除錯功能:若把 zone 放進 GROUP BY 之後列數變成 13 以上,代表 zone 的 CASE 與格的對應有出錯,[X-核對] 第 2 段會因四區人數不符而被發現。
-- 這是把「決定性欄位(functionally dependent column)」帶出彙總表的標準寫法:本處想將 zone、zone_label 等相依欄位(依據 risk_tier 和 value_tier 唯一決定)放入最終統計報表內,因此必須放入 SELECT 查詢中,依 SQL 規定必須放入 GROUP BY 語句內。
-- (8) is_churned 在 [X0] 已轉成 int,所以本段 SUM(is_churned) 與 AVG(is_churned) 不必再寫 ::int;AVG(integer) 回傳 numeric,可直接 ROUND(sql/04 語法筆記 (10)、(11))。
-- ============================================================



-- ============================================================
-- [X3] 表 3 四個策略區彙總 mart_zone_summary:一列一策略區(grain = zone),4 列
-- 目的:儀表板 KPI 列(四區的人數、流失率、平均年消費、流失者占比)、決策備忘錄與簡報的「四區數字」直接引用本表,不再從 notebook 抄。
-- 內容:sql/04 [S1-補3] 原樣(欄位、小數位數、1,627 的分母都不改),再加上 zone_label 與該區的客戶占比 customer_share_pct(新增;指「該區在全體客戶的占比」;供 KPI 列並列「占多少客戶」與「占多少流失者」,notebook 05 第 3 節意涵 2 的論點:低成本區占 20.2% 的客戶、62.0% 的流失者)。
-- 排序:zone 代碼的 1_ 至 4_ 前綴即優先順序。

-- [X3] 輸出樣貌:(4 rows;除新增的 zone_label 與 customer_share_pct 外,數字必須與 sql/04 [S1-補3] 相同)
--  zone       | zone_label |  n   | churners | churn_pct | avg_trans_amt | low_activity_pct | zero_util_pct | shallow_rel_pct | high_contact_pct | shallow_and_low_pct | contact_5plus_pct | churner_share_pct | customer_share_pct
--  1_rescue   | Rescue     |  426 |   163    | 38.3      | 7,930         | 23.0 | 86.6 | 81.9 | 21.4 | 16.0 | 5.9 | 10.0 |  4.2
--  2_low_cost | Low-cost   | 2050 |  1008    | 49.2      | 2,202         | 93.1 | 61.0 | 25.2 | 49.3 | 23.4 | 7.5 | 62.0 | 20.2
--  3_deepen   | Deepen     | 2949 |   144    |  4.9      | 7,654         |  1.8 | 12.3 | 38.4 |  5.0 |  0.0 | 0.5 |  8.9 | 29.1
--  4_monitor  | Monitor    | 4702 |   312    |  6.6      | 3,006         | 44.7 | 10.4 |  3.3 |  8.0 |  0.0 | 0.8 | 19.2 | 46.4
-- 核對預期:n 加總 10,127、churners 加總 1,627、churner_share_pct 加總 100.1(四捨五入誤差)、customer_share_pct 加總 99.9(四捨五入誤差);customer_share_pct 的預期值由「各區的 n ÷ 10,127」算出(426 → 4.2、2,050 → 20.2、2,949 → 29.1、4,702 → 46.4)。
-- ============================================================
-- @@ X3 BEGIN
SELECT zone, zone_label,
       COUNT(*)                                          AS n,
       SUM(is_churned)                                   AS churners,
       ROUND(100.0 * AVG(is_churned), 1)                 AS churn_pct,
       ROUND(AVG(total_trans_amt)::numeric, 0)           AS avg_trans_amt,
       ROUND(100.0 * AVG(low_activity), 1)               AS low_activity_pct,
       ROUND(100.0 * AVG(zero_util), 1)                  AS zero_util_pct,
       ROUND(100.0 * AVG(shallow_rel), 1)                AS shallow_rel_pct,
       ROUND(100.0 * AVG(high_contact), 1)               AS high_contact_pct,
       ROUND(100.0 * AVG(shallow_and_low), 1)            AS shallow_and_low_pct,
       ROUND(100.0 * AVG(contact_5plus), 1)              AS contact_5plus_pct,
       ROUND(100.0 * SUM(is_churned) / 1627, 1)          AS churner_share_pct,
       ROUND(100.0 * COUNT(*) / 10127, 1)                AS customer_share_pct
FROM mart_base
GROUP BY zone, zone_label
ORDER BY zone
-- @@ X3 END
;
-- ============================================================
-- 語法筆記:
-- (9) 1627 與 10127 兩個分母寫成常數,沿用 sql/04 [S1-補3] 的寫法;這兩個數字是 M1 以來在本案任何時點都應該成立的條件(不變式,invariant),例如「全體客戶數等於 10,127」「流失者等於 1,627」「clientnum 不重複」;src/cleaning.py 的 validate() 用三個 assert 檢查其中三條,常數 10127 是用來檢查不變式「客戶數 = 10,127」的工具。
-- src/export_mart.py 會先 assert 這幾個數字仍然成立,才會把 [X3] 的查詢結果存成 data/processed/mart_zone_summary.csv。若日後資料有更新,這兩個常數要與 src/cleaning.py 的 EXPECTED_ROWS 同步修改(資料字典會註明此原則)。
-- 同步修改指:若日後資料更新(例如換成下一期的客戶快照),要同時修改 src/cleaning.py 的 EXPECTED_ROWS、EXPECTED_CHURN_RATE 與本檔這兩個常數。因為純 SQL 檔沒有「檔案頂端定義一次、全檔引用」的常數機制(psql 有 \set 變數,但只在 psql 內有效,pandas 執行查詢時讀不到),所以本檔只能寫死常數,再靠 export_mart.py 的 assert 與資料字典的提醒防止漏改。另一種寫法是不寫常數、改用視窗函式算總數:ROUND(100.0 * SUM(is_churned) / SUM(SUM(is_churned)) OVER (), 1),其中 SUM(SUM(is_churned)) OVER () 回傳四區流失者的總和,就不必寫死 1627;本檔不採用,是為了與 sql/04 [S1-補3] 的寫法一致、數字可逐欄對照,且 assert 已保證常數正確;日後資料會定期更新時再改用此寫法。

-- (9-a) GROUP BY 必須列出 zone_label 的原因: 同語法筆記 (7)。zone_label 的值完全由 zone 決定(zone 是 1_rescue,zone_label 就一定是 Rescue),這種「一個欄位的值由另一個欄位唯一決定」的關係稱為功能相依(functional dependency)。直覺上,功能相依的欄位既然不會把分組切得更細,應該可以不列;PostgreSQL 確實有一條對應的放寬規定:當 GROUP BY 的欄位是「某張實體資料表的主鍵」時,該表的其他欄位可以不列進 GROUP BY,因為資料庫從主鍵約束就能確定其他欄位的值被唯一決定。本段不符合這條放寬規定:mart_base 是暫存檢視表,沒有主鍵約束;zone 是一個文字欄位,不是主鍵。資料庫沒有任何依據能自行判斷「zone 唯一決定 zone_label」,所以放寬規定不適用,回到一般規定,zone_label 仍然必須列進 GROUP BY。
-- ============================================================



-- ============================================================
-- [X4] 表 4 名單方案總表的數字欄 mart_action_list:一列一名單方案(grain = action row),6 列
-- 目的:儀表板右側「名單表」與業務單位的執行清單(待驗證事項 #30)。notebook 05 第 8 節總表有六列,每列是「一個策略區內的一組格子」加上動作文字;本段只算每列的數字欄(人數、流失者、流失率、平均年消費),動作、成本層級(例如:人工、高)等文字欄由 src/export_mart.py 依第 8 節原文補入(文字不是 SQL 的負責工作,見註 3)。

-- 六列的圈選條件以 zone 代替「命中 ≥2 或 ≤1」與「價值層」兩個條件(與第 8 節逐列對應;action_row 的數字前綴即優先順序,6 代表「不投放挽留資源」的監測區)
-- 以 zone 書寫的好處:名單條件直接引用策略區的定義,日後策略區規則調整時,本段自動跟著變。第 8 節第 5 列的「往來產品 ≤2 項」即 shallow_rel = 1。

-- 六列的條件逐列對照如下:
--   1 搶救區 ·  命中 3+    (「3+ × 高」,50 人)
--   第 1 列 zone = '1_rescue'   且 hit_count >= 3                    = 第 8 節「命中 ≥3 且交易金額 ≥ 4,476 元」
--   2 搶救區 ·  命中 2     (「2 × 高」,376 人)
--   第 2 列 zone = '1_rescue'   且 hit_count = 2                     = 第 8 節「命中 = 2 且交易金額 ≥ 4,476 元」
--   3 低成本區 ·命中 3+    (「3+ × 中」+「3+ × 低」,517 人;M6 實驗母體)
--   第 3 列 zone = '2_low_cost' 且 hit_count >= 3                    = 第 8 節「命中 ≥3 且交易金額 < 4,476 元」
--   4 低成本區 ·命中 2     (「2 × 中」+「2 × 低」,1,533 人)
--   第 4 列 zone = '2_low_cost' 且 hit_count = 2                     = 第 8 節「命中 = 2 且交易金額 < 4,476 元」
--   5 深化區 ·  交叉銷售   (「1 × 高」格內命中淺關係者,1,133 人;第 8 節估算為 1,132 人,見下方說明)
--   第 5 列 zone = '3_deepen'   且 hit_count = 1 且 shallow_rel = 1  = 第 8 節「命中 ≤1 且交易金額 ≥ 4,476 元且往來產品 ≤2 項」(往來產品 ≤2 項即 shallow_rel = 1;命中淺關係者的命中數至少為 1,所以「命中 ≤1 且 shallow_rel = 1」等於「命中 = 1 且 shallow_rel = 1」)
--   6 監測區  不投放挽留資源(「1 × 低」「1 × 中」「0 × 低」「0 × 中」四格, 4,702 人)
--   第 6 列 zone = '4_monitor'                                       = 第 8 節「命中 ≤1 且交易金額 < 4,476 元」

-- 舉例(讀 mart_base 每一列客戶的 zone 與 hit_count 欄位值,逐條核對六列條件):
-- (1) zone = '1_rescue':這位客戶的 zone 欄位是 1_rescue → 他是搶救區的人(也就是他當初被算進去時,命中 ≥2 且價值層 3)。AND hit_count >= 3:而且他的 hit_count 欄位 ≥ 3。兩個都成立,這位客戶就被貼上 action_row = 1。
-- (2) 以 [X1] 預覽第 1 列的客戶 708082083(hit_count 0、value_tier 3、zone 3_deepen)為例: zone 是 3_deepen,不是 1_rescue,第 1 條不成立,所以他不是第 1 列;再往下試第 5 列 zone = '3_deepen' AND hit_count = 1 AND shallow_rel = 1: 這位客戶的 zone 符合第 5 列,但 hit_count 是 0,不符合第 5 列;最後,這位客戶六列都不成立,不屬於任何一種名單,他的 action_row 是 NULL,就被 WHERE 排除。

--  第 8 節「1 × 高」格內命中淺關係者的 1,132 人是估算值:以「1 × 高」格 1,695 人乘上該格的淺關係占比 66.8%(sql/04 [S1-補4] 的 shallow_rel_pct)得出;本段以 hit_count = 1 AND shallow_rel = 1 逐人篩選後計數,是精確人數。

--   不在六列內的客戶:深化區兩格中共 1,816 人,第 8 節定為不投放,本表不列;所以六列 n 加總為 8,311,不等於 10,127(這是名單方案的設計,不是查詢錯誤;資料字典會註明)。深化區兩格的處理方式與理由如下(依據 notebook 05 第 1 節 1.4、第 4 節 4.2、4.3):
--   (a) 深化區的動作原則:深化區為低風險(命中 ≤1),依 1.4 不投放挽留動作;該區唯一的動作是「深化往來」,也就是 4.2 表中淺關係旗標對應的交叉銷售。
--   (b) 「1 × 高」格(1,695 人):4.3 定義「主要旗標 = 該格命中比例 ≥ 50% 的旗標」,本格只有淺關係達標(66.8%;零動用 21.4%、高聯繫 8.6%、低活躍 3.2%),依 1.4「動作 = 該區主要旗標對應的行動方向」,只對命中淺關係者以自動化推播交叉銷售(本表第 5 列,1,133 人);其餘 562 人命中的是零動用、高聯繫或低活躍,這三個旗標對應的都是挽留動作,深化區不執行,所以不投放、不列入本表。
--   (c) 「0 × 高」格(1,254 人):沒有命中任何旗標,沒有可對應的行動方向,4.3 定為「不投放挽留動作;維持常規服務」,不列入本表。


-- 語法:用 CASE 把每位客戶對應到 action_row(不符合任一列者為 NULL),WHERE 排除 NULL 後 GROUP BY。若不排除,GROUP BY 會把 action_row 為 NULL 的 1,816 人(深化區不投放的 1,254 + 562 人)另聚成一列,輸出變成 7 列,多出的那一列 action_row 與 cells 都是空值,放進儀表板會被誤讀為第七個名單方案。

-- [X4] 輸出樣貌:(6 rows;第 1–4、6 列的 n、churners 由 sql/04 [S1] 的格加總即可預期,第 5 列為本案首次計算,本次資料查詢指令執行後填入)
--  action_row | zone       | zone_label | cells                   |  n   | churners | churn_pct | avg_trans_amt
--  1          | 1_rescue   | Rescue     | 3+ x High               |   50 |    44    |  88.0     | 6,520
--  2          | 1_rescue   | Rescue     | 2 x High                |  376 |   119    |  31.6     | 8,118
--  3          | 2_low_cost | Low-cost   | 3+ x Mid, 3+ x Low      |  517 |   426    |  82.4     | 2,076
--  4          | 2_low_cost | Low-cost   | 2 x Mid, 2 x Low        | 1533 |   582    |  38.0     | 2,244
--  5          | 3_deepen   | Deepen     | 1 x High (shallow only) | 1133 |    39    |   3.4     | 9,457
--  6          | 4_monitor  | Monitor    | 1 x Low, 1 x Mid, 0 x Low, 0 x Mid | 4702 |   312    |   6.6     | 3,006

-- 第 6 列的 cells 明列監測區的四格(與 [X2] 中 zone = 4_monitor 的四列相同);不寫成 'all cells',否則會被誤讀為「其他五列以外的全部客戶」,但深化區不投放的 1,816 人不屬於監測區、也不在本表,故改寫。

-- 核對紀錄(執行通過):(a) 第 3 列 517 / 426 / 82.4 / 2,076 等於 sql/05 [E1] 第 2 列;(b) 第 4 列 1,533 = 1,093 + 440、582 = 465 + 117、2,244 等於 notebook 05 第 8 節的加權平均;(c) 第 1、2、6 列等於 sql/04 [S1] 與 [S1-補3] 的對應格與區;(d) 第 5 列精確計數 1,133 人,與第 8 節的估算值 1,132(1,695 × 66.8%)差 1 人,在預期的 ±1 內(±1 的來源:66.8% 是四捨五入到小數第一位的值,真實占比介於 66.75% 至 66.85%,乘以 1,695 人得 1,131.4 至 1,133.1 人,所以精確人數只可能是 1,131 至 1,133);六列 n 加總 8,311。
-- 第 5 列首次計算的觀察(供 M8 引用,不改變 M5 結論):深化區「1 × 高」格內只命中淺關係的 1,133 人,流失率 3.4%(39 人),低於深化區全區的 4.9% 與「1 × 高」格的 6.43%;平均年消費 9,457 元,高於該格的 8,441 元。意思是:交叉銷售的對象是「消費高、幾乎不流失、只是往來產品少」的客戶,這與第 8 節把這一列的目的定為「深化往來、不是挽留」一致,也說明這一列的效益不應以「留住人數」衡量(notebook 05 第 8 節已如此處理)。M8 的儀表板名單表與資料字典可直接引用 1,133 / 39 / 3.4% / 9,457 這組數字,並註明「首次於 sql/06 計算」。
-- ============================================================
-- @@ X4 BEGIN
SELECT action_row, zone, zone_label, cells,
       COUNT(*)                                   AS n,
       SUM(is_churned)                            AS churners,
       ROUND(100.0 * AVG(is_churned), 1)          AS churn_pct,
       ROUND(AVG(total_trans_amt)::numeric, 0)    AS avg_trans_amt
FROM (
    SELECT *,
           CASE WHEN zone = '1_rescue'   AND hit_count >= 3                      THEN 1
                WHEN zone = '1_rescue'   AND hit_count =  2                      THEN 2
                WHEN zone = '2_low_cost' AND hit_count >= 3                      THEN 3
                WHEN zone = '2_low_cost' AND hit_count =  2                      THEN 4
                WHEN zone = '3_deepen'   AND hit_count =  1 AND shallow_rel = 1  THEN 5
                WHEN zone = '4_monitor'                                          THEN 6
                ELSE NULL END AS action_row,
           CASE WHEN zone = '1_rescue'   AND hit_count >= 3                      THEN '3+ x High'
                WHEN zone = '1_rescue'   AND hit_count =  2                      THEN '2 x High'
                WHEN zone = '2_low_cost' AND hit_count >= 3                      THEN '3+ x Mid, 3+ x Low'
                WHEN zone = '2_low_cost' AND hit_count =  2                      THEN '2 x Mid, 2 x Low'
                WHEN zone = '3_deepen'   AND hit_count =  1 AND shallow_rel = 1  THEN '1 x High (shallow only)'
                WHEN zone = '4_monitor'                                          THEN '1 x Low, 1 x Mid, 0 x Low, 0 x Mid'
                ELSE NULL END AS cells
    FROM mart_base
) AS tagged
WHERE action_row IS NOT NULL
GROUP BY action_row, zone, zone_label, cells
ORDER BY action_row
-- @@ X4 END
;
-- ============================================================
-- 語法筆記:
-- (10) 子查詢先用 CASE 替每位客戶貼上 action_row 標籤,外層再用 action_row 標籤做 GROUP BY:與 sql/05 [E3] 的「子查詢先算 stratum 再分組」是同一種寫法(sql/05 語法筆記 (6))。ELSE NULL 讓不屬於任一列的客戶標籤為空,WHERE action_row IS NOT NULL 再把這些不屬於任一列的客戶排除,避免不符合任一名單方案的客戶被聚成一列多餘的空值方案;這個寫法比寫六段 UNION ALL 短,而且六列的條件集中在一處,日後第 8 節若調整列的定義,只需要改這一個 CASE 的語句。
-- (11) 兩個 CASE(action_row 與 cells)的條件完全相同,只是輸出不同:一個輸出排序用的整數、一個輸出顯示用的文字。寫成兩個 CASE 而不是一個,是因為 SQL 的 CASE 一次只能回傳一個值;「重複寫條件」是本處可接受的代價,因為條件只有六條且並排可對照。
-- (12) 第 5 列的條件 hit_count = 1 AND shallow_rel = 1 等同於「只命中淺關係一個旗標」:命中數為 1 且淺關係為 1,其餘三個旗標必然為 0。第 8 節的 1,132 人是「1,695 × 66.8%」的估算值,本段是精確計數;兩者的差距只來自占比的四捨五入,預期在 ±1 人以內。
-- (13) FROM ( … ) AS tagged:tagged 是子查詢的別名,PostgreSQL 規定 FROM 子句裡的子查詢必須取別名,否則會報錯 subquery in FROM must have an alias(sql/05 語法筆記 (6))。本段外層的欄位名稱沒有重複,不需要寫成 tagged.action_row 的形式,所以別名在後續查詢中沒有再出現,但不能省略。
-- ============================================================



-- ============================================================
-- [X-核對] 五段核對查詢:執行本檔後,逐段與既有模組的數字比對;src/export_mart.py 以 assert 做相同的檢查
-- 第 1 段:總人數與流失率 → 10,127 人、16.07%(M1 不變式,src/cleaning.py EXPECTED_ROWS、EXPECTED_CHURN_RATE)
-- 第 2 段:策略區人數 → 426 / 2,050 / 2,949 / 4,702(sql/04 [S1-補3])
-- 第 3 段:年齡組人數 → 919 / 3,742 / 4,135 / 1,331,out_of_range 不得出現(notebook 07 Cell M7-4)
-- 第 4 段:在冊年段人數 → 847 / 5,418 / 3,207 / 655,out_of_range 不得出現(sql/03 [D1])
-- 第 5 段:加碼回饋人數與流失者 → 308 人、223 人、72.40%(sql/04 [S2-補3]、sql/05 [E1] 第 3 列)
-- ============================================================
SELECT COUNT(*) AS n_total, ROUND(100.0 * AVG(is_churned), 2) AS churn_pct_total FROM mart_base;

SELECT zone, COUNT(*) AS n FROM mart_base GROUP BY zone ORDER BY zone;

SELECT age_band, COUNT(*) AS n FROM mart_base GROUP BY age_band ORDER BY age_band;

SELECT tenure_band, COUNT(*) AS n FROM mart_base GROUP BY tenure_band ORDER BY tenure_band;

SELECT COUNT(*) AS n, SUM(is_churned) AS churners, ROUND(100.0 * AVG(is_churned), 2) AS churn_pct
FROM mart_base WHERE extra_reward = 1;
-- ============================================================



-- ==========================================================
-- 註:
-- 1. 為什麼 mart 層是 CSV 檔、不是資料庫裡的永久表或檢視表:
--    (1) 下游工具的限制:Tableau Public 只能讀取本機檔案(CSV、Excel 等)與少數雲端來源,不能連線 PostgreSQL 等資料庫;發布到 Tableau Public 的工作簿帶的是資料快照(extract),不是即時連線。所以「儀表板的資料來源必須是一份匯出的檔案」。
--    (2) 可核對性:CSV 任何人都能用試算表打開重算;沒有資料庫權限的業務單位、審核者都能核對數字。資料庫裡的檢視表只有能連線到資料庫的人看得到。
--    (3) 版本控制:CSV 進 git 之後,每一次重跑匯出都能用 git diff 看出哪些列變了(ORDER BY clientnum 固定列順序就是為了這一點,若列順序每次不同,git diff 會把整個檔案標成全部改變,看不出哪幾位客戶的分群真的變了;固定順序後,diff 只標出數值改變的那幾列);資料庫裡的表沒有「每個版本各留一份、可逐列比對差異」的性質,資料更新後舊值就被覆蓋。
--    (4) 本案的資料分層因此是:raw(CSV 原樣,資料庫)→ clean(型別正確、驗證過,資料庫)→ mart(已彙總或已分群、給報表讀取,CSV 檔)。若在有 Tableau Server 或 Desktop 的公司內部,mart 層通常會做成資料庫的 schema 或 dbt 的 models,邏輯與本檔相同、只是存放位置不同。
-- 2. 表 1 保留 is_churned 欄位的理由與限制:
--    (1) 理由:儀表板是「回顧性分析」,要回答「哪些客群的流失率高」,若「沒有流失標記就算不出流失率」;資料集為 Kaggle 公開資料,沒有真實客戶的個資,保留此欄不違反資料最小化原則。
--    (2) 限制:交付業務單位執行挽留動作的名單不含 is_churned 欄位(sql/04 [S1-補2]、sql/05 註 3、notebook 05 Cell M5-7 的規定),因為挽留名單產生的當下流失尚未發生,業務單位執行動作也不需要此欄;若日後要從表 1 產生交付名單,須 SELECT 時排除 is_churned 與 total_trans_amt 等非必要欄位,只留客戶識別碼、策略區、動作相關的旗標(這裡指的是表 1 的 SQL 定義在真實業務中的用法:每季對當期仍為有效客戶重跑 [X0]、[X1],得到當期的客戶層級表,再選出客戶識別碼、zone 與旗標交付業務單位;本次快照的流失已經發生,不會由本次匯出的 CSV 產生交付名單(sql/05 註 3))。
--    (3) Tableau Public 會把底層資料(即工作簿連接的資料來源,本案為 mart_customer_segments.csv 這張 10,127 列的客戶層級表;看到儀表板的人都可以下載這張完整的表)一併公開供人下載。本案本就使用公開資料集所以沒問題;若名單為真實客戶資料,此做法違反 M7 第 8 節的資料最小化原則,公司內部必須改用 Tableau Server 或 Desktop(此狀況寫入 dashboard/README.md 與 README 的 Compliance 一節)。
-- 3. 本檔與 src/export_mart.py 的分工(與 M1 的 sql/00 + src/cleaning.py 相同的原則):
--    (1) SQL 負責「定義資料長什麼樣子」:分群邏輯、彙總、欄位、排序,全部在本檔,讀者可以直接讀、psql 可以直接跑。
--    (2) Python 負責「把查詢結果存成 data/processed/ 的四張 CSV 檔」:讀取本檔 @@ 標記內的查詢、執行、assert 核對不變式(10,127 / 16.07% / 四區人數 / 12 格加總 / 1,627 / 308 / out_of_range = 0)、以固定欄位排序與 UTF-8 寫出四張 CSV、補入表 4 的文字欄位。任一 assert 失敗就中止,不產生這四張 CSV,避免把錯誤的數字送進儀表板。
--    (3) 如此分工的原因:邏輯只寫一次(SQL),不在 Python 重抄一份;檔案 I/O、例外處理、文字欄位的補入是 SQL 不擅長的事,因此由 Python 負責。審核者閱讀本檔就能知道「每個數字怎麼算」,讀 export_mart.py 就能知道「數字怎麼被核對、怎麼存成四張 CSV」。
-- 4. 本檔「輸出樣貌」的數字分兩類(做法同 sql/05 註 1):(1) 執行前就能從 sql/04、sql/05、notebook 07 推出的預期值(12 格、四區、517、308、年齡組與年段人數等);(2) 本案首次計算、執行後才填入的數字(表 4 第 5 列的 1,133 / 39 / 3.4 / 9,457、[X0]/[X1] 預覽的人口屬性欄位值)。兩類都已於首次執行本檔時在 PostgreSQL 16 實際執行並核對通過,[X-核對] 五段的實測值為:10,127 / 16.07;426 / 2,050 / 2,949 / 4,702;919 / 3,742 / 4,135 / 1,331(無 out_of_range);847 / 5,418 / 3,207 / 655(無 out_of_range);308 / 223 / 72.40。日後重跑 SQL 指令若與紀錄不一致,應優先檢查 [X0] 的旗標定義與 NTILE 排序鍵是否與 sql/04 完全相同。
-- 5. 本檔新增的欄位(zone_label、value_tier_label、risk_tier_order、customer_share_pct、表 4 第 5 列的精確計數)分三類:顯示用(zone_label、value_tier_label,儀表板顯示英文名稱,不參與計算)、排序用(risk_tier_order,[X2] 的 ORDER BY 與儀表板風險軸的排序依據)、既有數字的另一種呈現(customer_share_pct = n ÷ 10,127;表 4 第 5 列為第 8 節估算值的精確計數),沒有改變任何分群規則或分析結論;notebook 05 的所有數字維持不變。這一點會記載於決策日誌 [M8-5]。
-- ==========================================================
