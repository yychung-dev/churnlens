"""
run_pipeline.py — 依序執行「清理 → 匯出 mart 層 → 核對文件數字」三支腳本,任一步失敗即中止。

用途
----
把本案已有的三支腳本串成一條可排程執行的流程:
    步驟 1  python -m src.cleaning               raw 層 → clean 層(寫入前 3 道 assert)
    步驟 2  python -m src.export_mart            clean 層 → mart 層四張 CSV(匯出前 13 項 assert)
    步驟 3  python -m src.check_report_numbers   以 mart 層重算文件引用的數字並逐項比對
任一步的結束碼非零就立即中止,不執行後面的步驟,本程式也以非零結束碼結束；
每一步的開始時間、耗時、結果追加寫入 logs/pipeline_runs.log。

執行
----
    python3 -m src.run_pipeline              # 在 repo 根目錄執行,跑完整三步
    python3 -m src.run_pipeline --from 2     # clean 層沒變時,從步驟 2(匯出)開始
    python3 -m src.run_pipeline --from 3     # 只重跑核對
    python3 -m src.run_pipeline --dry-run    # 只列出會執行的指令,不執行

排程(cron 範例)
----------------
新的客戶快照放入 data/raw/BankChurners.csv 並以「\\copy」載入 raw 層後(README「重現步驟」第 3 步),
每季第一天 02:00 執行一次;結束碼非零時,logs/pipeline_runs.log 會留下中止於哪一步的紀錄,logs/cron.out 保留三支腳本的完整輸出;若要 cron 寄信通知,要移除範例末尾的 2>&1:

    0 2 1 1,4,7,10 * cd /path/to/churnlens && .venv/bin/python -m src.run_pipeline >> logs/cron.out 2>&1

cron 欄位的意思:0 分、2 點、1 號、1, 4, 7, 10 月、最後的 * 代表不限星期幾,組合起來就是「每季第一天的凌晨 02:00」。

說明
----
  - 執行本程式之後,notebook 不需要重跑:clean 層的內容在同一份原始 CSV 下重跑結果相同(src/cleaning.py 冪等)。
  - 本程式不改寫任何資料,只呼叫既有腳本；三支腳本各自的 assert 與訊息維持不變。
  - 本案資料為單一時點快照,沒有週期性更新,所以 repo 只提供排程入口,不建置排程平台；
    若改用 Airflow,三個步驟各對應一個 task、依賴順序與本程式相同(決策日誌 [M8-11])。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

LOG_DIR = Path("logs")
LOG_FILE = LOG_DIR / "pipeline_runs.log"

STEPS: list[tuple[int, str, list[str]]] = [
    (1, "cleaning", [sys.executable, "-m", "src.cleaning"]),
    (2, "export_mart", [sys.executable, "-m", "src.export_mart"]),
    (3, "check_report_numbers", [sys.executable, "-m", "src.check_report_numbers"]),
]


def log(line: str) -> None:
    """同一行同時印到畫面與追加寫入 log 檔。"""
    LOG_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = f"{stamp} | {line}"
    print(text)
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(text + "\n")


def run_step(no: int, name: str, cmd: list[str], dry_run: bool) -> int:
    if dry_run:
        print(f"[dry-run] 步驟 {no} {name}: {' '.join(cmd)}")
        return 0
    log(f"步驟 {no} {name} 開始")
    t0 = time.perf_counter()
    result = subprocess.run(cmd)  # 子程式的輸出直接顯示在畫面上,不攔截
    secs = time.perf_counter() - t0
    status = "成功" if result.returncode == 0 else f"失敗(結束碼 {result.returncode})"
    log(f"步驟 {no} {name} {status},耗時 {secs:.1f} 秒")
    return result.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description="依序執行清理、匯出 mart 層、核對文件數字；任一步失敗即中止")
    ap.add_argument("--from", dest="start", type=int, default=1, choices=[1, 2, 3], help="從第幾步開始(預設 1)")
    ap.add_argument("--dry-run", action="store_true", help="只列出會執行的指令")
    args = ap.parse_args()

    if not Path("src").is_dir():
        print("run_pipeline : 請在 repo 根目錄執行(找不到 src/ 資料夾)", file=sys.stderr)
        return 2

    if not args.dry_run:
        log(f"pipeline 開始(從步驟 {args.start})")
    t0 = time.perf_counter()
    for no, name, cmd in STEPS:
        if no < args.start:
            continue
        rc = run_step(no, name, cmd, args.dry_run)
        if rc != 0:
            log(f"pipeline 中止於步驟 {no} {name},後續步驟未執行")
            return rc
    if not args.dry_run:
        log(f"pipeline 完成,總耗時 {time.perf_counter() - t0:.1f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
