"""Desktop interface for running the SOP v2 PDF-to-video pipeline."""

import logging
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

LANGUAGES = {
    "English": "en",
    "Deutsch": "de",
    "Tiếng Việt": "vi",
    "繁體中文（台灣）": "zh-tw",
    "简体中文（中国）": "zh-ch",
}
logger = logging.getLogger(__name__)


class QueueLogHandler(logging.Handler):
    """Send formatted log records to the Tk event loop through a queue."""

    def __init__(self, log_queue: queue.Queue[str]):
        super().__init__(level=logging.INFO)
        self.log_queue = log_queue
        self.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S"
            )
        )

    def emit(self, record: logging.LogRecord) -> None:
        self.log_queue.put(self.format(record))


class Sop2Interface:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("TeachingMonster SOP2")
        self.root.geometry("900x680")
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.is_running = False
        self.log_handler = QueueLogHandler(self.log_queue)

        logging.getLogger().setLevel(logging.INFO)
        logging.getLogger().addHandler(self.log_handler)

        self.folder_var = tk.StringVar()
        self.pdf_var = tk.StringVar()
        self.language_var = tk.StringVar(value="繁體中文（台灣）")
        self.status_var = tk.StringVar(value="請選擇包含 PDF 的資料夾。")

        self._build_ui()
        self.root.after(100, self._drain_log_queue)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        container = ttk.Frame(self.root, padding=16)
        container.pack(fill=tk.BOTH, expand=True)
        container.columnconfigure(1, weight=1)
        container.rowconfigure(5, weight=1)

        ttk.Label(container, text="PDF 資料夾").grid(
            row=0, column=0, sticky="w", pady=6
        )
        ttk.Entry(container, textvariable=self.folder_var, state="readonly").grid(
            row=0, column=1, sticky="ew", padx=(10, 8), pady=6
        )
        ttk.Button(container, text="選擇資料夾…", command=self._choose_folder).grid(
            row=0, column=2, sticky="ew", pady=6
        )

        ttk.Label(container, text="PDF 檔案").grid(row=1, column=0, sticky="w", pady=6)
        self.pdf_combo = ttk.Combobox(
            container, textvariable=self.pdf_var, state="readonly"
        )
        self.pdf_combo.grid(
            row=1, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=6
        )

        ttk.Label(container, text="旁白語言").grid(row=2, column=0, sticky="w", pady=6)
        self.language_combo = ttk.Combobox(
            container,
            textvariable=self.language_var,
            state="readonly",
            values=list(LANGUAGES),
        )
        self.language_combo.grid(
            row=2, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=6
        )

        ttk.Label(container, text="Persona / 目標聽眾").grid(
            row=3, column=0, sticky="nw", pady=6
        )
        self.persona_text = tk.Text(container, height=4, wrap=tk.WORD)
        self.persona_text.grid(
            row=3, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=6
        )
        self.persona_text.insert(
            "1.0", "聽眾是公司新進員工。請使用清楚、易懂的語言說明。"
        )

        controls = ttk.Frame(container)
        controls.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(8, 10))
        self.run_button = ttk.Button(
            controls, text="開始執行", command=self._start_pipeline
        )
        self.run_button.pack(side=tk.LEFT)
        ttk.Label(controls, textvariable=self.status_var).pack(side=tk.LEFT, padx=12)

        log_frame = ttk.LabelFrame(container, text="執行日誌", padding=8)
        log_frame.grid(row=5, column=0, columnspan=3, sticky="nsew")
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        self.log_text = tk.Text(log_frame, state=tk.DISABLED, wrap=tk.WORD)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=scrollbar.set)

    def _choose_folder(self) -> None:
        selected = filedialog.askdirectory(title="選擇包含 PDF 的資料夾")
        if not selected:
            return

        folder = Path(selected)
        pdf_files = sorted(
            (
                path
                for path in folder.rglob("*")
                if path.is_file() and path.suffix.lower() == ".pdf"
            ),
            key=lambda path: str(path).casefold(),
        )
        self.folder_var.set(str(folder))
        choices = [str(path.relative_to(folder)) for path in pdf_files]
        self.pdf_combo.configure(values=choices)

        if choices:
            self.pdf_combo.current(0)
            self.status_var.set(f"找到 {len(choices)} 個 PDF，請選擇要處理的檔案。")
            logger.info("Found %d PDF files under %s", len(choices), folder)
        else:
            self.pdf_var.set("")
            self.status_var.set("此資料夾及其子資料夾沒有 PDF。")
            logger.info("No PDF files found under %s", folder)

    def _selected_pdf(self) -> Path | None:
        folder_value = self.folder_var.get()
        selected = self.pdf_var.get()
        if not folder_value or not selected:
            return None
        return Path(folder_value) / Path(selected)

    def _start_pipeline(self) -> None:
        pdf_path = self._selected_pdf()
        persona = self.persona_text.get("1.0", tk.END).strip()
        language = LANGUAGES.get(self.language_var.get())

        if pdf_path is None or not pdf_path.is_file():
            messagebox.showerror("缺少 PDF", "請先選擇資料夾和要處理的 PDF。")
            return
        if not persona:
            messagebox.showerror("缺少 Persona", "請輸入目標聽眾或 persona 描述。")
            return
        if language is None:
            messagebox.showerror("缺少語言", "請從下拉選單選擇旁白語言。")
            return

        self.run_button.configure(state=tk.DISABLED)
        self.is_running = True
        self.status_var.set("SOP2 正在執行…")
        logger.info(
            "Starting SOP2: pdf=%s language=%s persona=%s",
            pdf_path,
            language,
            persona,
        )
        worker = threading.Thread(
            target=self._run_pipeline,
            args=(pdf_path, persona, language),
            daemon=True,
        )
        worker.start()

    def _run_pipeline(self, pdf_path: Path, persona: str, language: str) -> None:
        status = "SOP2 執行失敗；請查看日誌。"
        try:
            import os

            os.environ["env"] = "PROD"
            from src.sop_v2.run import main

            output_path = main(pdf_path, persona=persona, language=language)
            logger.info("SOP2 completed. Output video: %s", output_path)
            status = "SOP2 執行完成。"
        except Exception:
            logger.exception("SOP2 failed")
        finally:
            self.root.after(0, self._pipeline_finished, status)

    def _pipeline_finished(self, status: str) -> None:
        self.is_running = False
        self.run_button.configure(state=tk.NORMAL)
        self.status_var.set(status)

    def _drain_log_queue(self) -> None:
        while True:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self.log_text.configure(state=tk.NORMAL)
            self.log_text.insert(tk.END, line + "\n")
            self.log_text.see(tk.END)
            self.log_text.configure(state=tk.DISABLED)
        self.root.after(100, self._drain_log_queue)

    def _on_close(self) -> None:
        if self.is_running:
            messagebox.showinfo("SOP2 正在執行", "請等待目前的流程完成後再關閉視窗。")
            return
        logging.getLogger().removeHandler(self.log_handler)
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    Sop2Interface(root)
    root.mainloop()


if __name__ == "__main__":
    main()
