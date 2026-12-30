"""GUI定義 - tkinterによるシンプルなユーザーインターフェース"""

import logging
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import updater
from photo_importer import AppConfig, ImportSummary, PhotoImporter, detect_camera_drives
from version import __version__

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler()],
)
logger = logging.getLogger(__name__)


class PhotoImporterApp:
    """写真取り込みツールのメインGUIアプリケーション"""

    def __init__(self) -> None:
        self.importer = PhotoImporter()
        self.root = tk.Tk()
        self.root.title(f"写真取り込みツール v{__version__}")
        self.root.geometry("600x500")
        self.root.minsize(500, 400)
        self.root.resizable(True, True)

        self._available_update: updater.ReleaseInfo | None = None
        self._is_updating = False

        self._build_ui()
        self._load_config()

        # 更新の確認は exe 実行時だけ行う（メインループ開始後に始める）
        if updater.is_frozen():
            updater.cleanup_leftovers(Path(sys.executable))
            self.root.after(500, self._check_update_async)

    def _build_ui(self) -> None:
        """UIコンポーネントを構築する"""
        # メインフレーム
        main_frame = ttk.Frame(self.root, padding=15)
        main_frame.pack(fill=tk.BOTH, expand=True)

        # --- 取り込み元 ---
        source_frame = ttk.LabelFrame(main_frame, text="取り込み元（カメラ / SDカード）", padding=10)
        source_frame.pack(fill=tk.X, pady=(0, 10))

        source_inner = ttk.Frame(source_frame)
        source_inner.pack(fill=tk.X)

        self.source_var = tk.StringVar()
        source_entry = ttk.Entry(source_inner, textvariable=self.source_var, font=("", 10))
        source_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        source_btn = ttk.Button(
            source_inner, text="参照...", command=self._browse_source, width=8
        )
        source_btn.pack(side=tk.RIGHT)

        # --- 取り込み先 ---
        dest_frame = ttk.LabelFrame(main_frame, text="保存先フォルダ", padding=10)
        dest_frame.pack(fill=tk.X, pady=(0, 10))

        dest_inner = ttk.Frame(dest_frame)
        dest_inner.pack(fill=tk.X)

        self.dest_var = tk.StringVar()
        dest_entry = ttk.Entry(dest_inner, textvariable=self.dest_var, font=("", 10))
        dest_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        dest_btn = ttk.Button(
            dest_inner, text="参照...", command=self._browse_dest, width=8
        )
        dest_btn.pack(side=tk.RIGHT)

        # --- ボタンエリア ---
        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(fill=tk.X, pady=(0, 10))

        self.start_btn = ttk.Button(
            btn_frame,
            text="取り込み開始",
            command=self._start_import,
            style="Accent.TButton",
        )
        self.start_btn.pack(side=tk.LEFT, padx=(0, 10))

        self.cancel_btn = ttk.Button(
            btn_frame, text="中断", command=self._cancel_import, state=tk.DISABLED
        )
        self.cancel_btn.pack(side=tk.LEFT)

        # 新しいバージョンが見つかったときだけ表示する
        self.update_btn = ttk.Button(btn_frame, command=self._start_update)

        # --- プログレスバー ---
        self.progress_var = tk.DoubleVar()
        self.progress_bar = ttk.Progressbar(
            main_frame, variable=self.progress_var, maximum=100
        )
        self.progress_bar.pack(fill=tk.X, pady=(0, 5))

        # --- ステータスラベル ---
        self.status_var = tk.StringVar(value="準備完了")
        status_label = ttk.Label(
            main_frame, textvariable=self.status_var, font=("", 9)
        )
        status_label.pack(fill=tk.X, pady=(0, 10))

        # --- ログ表示エリア ---
        log_frame = ttk.LabelFrame(main_frame, text="処理ログ", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log_text = tk.Text(
            log_frame, height=10, font=("Consolas", 9), state=tk.DISABLED, wrap=tk.WORD
        )
        scrollbar = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)

        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

    def _load_config(self) -> None:
        """保存済みの設定を読み込み、カメラドライブを自動検出する"""
        config = AppConfig.load()

        # カメラドライブの自動検出を試みる
        camera_drives = detect_camera_drives()
        if camera_drives:
            self.source_var.set("; ".join(camera_drives))
            self.status_var.set(f"カメラを検出しました（{len(camera_drives)}ドライブ）")
        elif config.source_dir:
            self.source_var.set(config.source_dir)

        if config.dest_dir:
            self.dest_var.set(config.dest_dir)

    def _browse_source(self) -> None:
        """取り込み元フォルダを選択する"""
        path = filedialog.askdirectory(title="取り込み元フォルダを選択")
        if path:
            self.source_var.set(path)

    def _browse_dest(self) -> None:
        """保存先フォルダを選択する"""
        path = filedialog.askdirectory(title="保存先フォルダを選択")
        if path:
            self.dest_var.set(path)

    def _start_import(self) -> None:
        """取り込み処理を開始する"""
        source = self.source_var.get().strip()
        dest = self.dest_var.get().strip()

        if not source:
            messagebox.showwarning("入力エラー", "取り込み元フォルダを指定してください。")
            return
        if not dest:
            messagebox.showwarning("入力エラー", "保存先フォルダを指定してください。")
            return

        # 確認ダイアログ
        confirm = messagebox.askyesno(
            "確認",
            f"取り込み元: {source}\n保存先: {dest}\n\n"
            "取り込みを開始しますか？\n"
            "※取り込み済みファイルはカメラから削除されます。",
        )
        if not confirm:
            return

        # UI状態を更新
        self.start_btn.configure(state=tk.DISABLED)
        self.cancel_btn.configure(state=tk.NORMAL)
        self.update_btn.configure(state=tk.DISABLED)
        self.progress_var.set(0)
        self._clear_log()
        self._log("取り込みを開始します...")

        self.importer.start_import(
            source_dirs=source,
            dest_dir=dest,
            on_progress=self._on_progress,
            on_complete=self._on_complete,
            on_error=self._on_error,
        )

    def _cancel_import(self) -> None:
        """取り込みを中断する"""
        self.importer.cancel_import()
        self._log("中断を要求しました。現在のファイル処理完了後に停止します...")

    def _on_progress(self, current: int, total: int, filename: str) -> None:
        """進捗コールバック（ワーカースレッドから呼ばれる）"""
        self.root.after(0, self._update_progress, current, total, filename)

    def _update_progress(self, current: int, total: int, filename: str) -> None:
        """メインスレッドで進捗を更新する"""
        percent = (current / total * 100) if total > 0 else 0
        self.progress_var.set(percent)
        self.status_var.set(f"処理中... {current}/{total} - {filename}")
        self._log(f"[{current}/{total}] {filename}")

    def _on_complete(self, summary: ImportSummary) -> None:
        """完了コールバック（ワーカースレッドから呼ばれる）"""
        self.root.after(0, self._show_complete, summary)

    def _show_complete(self, summary: ImportSummary) -> None:
        """メインスレッドで完了を表示する"""
        self.start_btn.configure(state=tk.NORMAL)
        self.cancel_btn.configure(state=tk.DISABLED)
        self.update_btn.configure(state=tk.NORMAL)
        self.progress_var.set(100)

        msg = (
            f"取り込み完了！\n\n"
            f"合計ファイル数: {summary.total_files}\n"
            f"取り込み成功: {summary.imported}\n"
            f"スキップ: {summary.skipped}\n"
            f"エラー: {summary.errors}"
        )

        if summary.renamed > 0:
            msg += f"\n\n別名で保存: {summary.renamed}（同名で内容の異なるファイルあり）"

        if summary.imported > 0:
            msg += (
                "\n\n【重要】カメラの「管理ファイルの修復」を実行してください。\n"
                "メニュー → セットアップ → 管理ファイル修復"
            )

        self._log("=" * 40)
        self._log(
            f"完了 - 成功: {summary.imported}（うち別名保存: {summary.renamed}）, "
            f"スキップ: {summary.skipped}, エラー: {summary.errors}"
        )

        if summary.errors > 0:
            self._log("エラーがあったファイル:")
            for r in summary.results:
                if not r.success:
                    self._log(f"  {r.source_path}: {r.error}")

        self.status_var.set("完了")
        messagebox.showinfo("完了", msg)

    def _on_error(self, error_msg: str) -> None:
        """エラーコールバック（ワーカースレッドから呼ばれる）"""
        self.root.after(0, self._show_error, error_msg)

    def _show_error(self, error_msg: str) -> None:
        """メインスレッドでエラーを表示する"""
        self.start_btn.configure(state=tk.NORMAL)
        self.cancel_btn.configure(state=tk.DISABLED)
        self.update_btn.configure(state=tk.NORMAL)
        self._log(f"エラー: {error_msg}")
        self.status_var.set("エラーが発生しました")
        messagebox.showerror("エラー", error_msg)

    # --- アップデート ---

    def _check_update_async(self) -> None:
        """別スレッドで新しいバージョンがあるか確認する（失敗しても何も表示しない）"""

        def worker() -> None:
            release = updater.check_for_update(__version__)
            if release is not None:
                self.root.after(0, self._show_update_available, release)

        threading.Thread(target=worker, daemon=True).start()

    def _show_update_available(self, release: updater.ReleaseInfo) -> None:
        """メインスレッドで更新ボタンを表示する"""
        self._available_update = release
        self.update_btn.configure(text=f"v{release.version} に更新")
        self.update_btn.pack(side=tk.RIGHT)
        self._log(f"新しいバージョン v{release.version} があります（現在 v{__version__}）")

    def _start_update(self) -> None:
        """確認のうえ、新しいバージョンのダウンロードと入れ替えを開始する"""
        release = self._available_update
        if release is None or self._is_updating or self.importer.is_running:
            return

        notes = release.notes
        if len(notes) > 600:
            notes = notes[:600] + "…"
        confirm = messagebox.askyesno(
            "アップデート",
            f"新しいバージョン v{release.version} があります（現在 v{__version__}）。\n\n"
            + (f"{notes}\n\n" if notes else "")
            + "更新しますか？\n※更新後、アプリを終了します。",
        )
        if not confirm:
            return

        self._is_updating = True
        self.start_btn.configure(state=tk.DISABLED)
        self.update_btn.configure(state=tk.DISABLED)
        self.progress_var.set(0)
        self.status_var.set("更新をダウンロード中...")
        self._log(f"v{release.version} をダウンロードします...")

        target_exe = Path(sys.executable)

        def on_progress(received: int, total: int) -> None:
            self.root.after(0, self._update_download_progress, received, total)

        def worker() -> None:
            try:
                new_file = updater.download_update(release, target_exe, on_progress)
                updater.apply_update(new_file, target_exe)
            except updater.UpdateError as e:
                self.root.after(0, self._show_update_failed, release, str(e))
            except Exception as e:
                logger.error(f"更新中の予期しないエラー: {e}")
                self.root.after(0, self._show_update_failed, release, str(e))
            else:
                self.root.after(0, self._show_update_done, release)

        threading.Thread(target=worker, daemon=True).start()

    def _update_download_progress(self, received: int, total: int) -> None:
        """メインスレッドでダウンロードの進捗を更新する"""
        percent = min(received / total * 100, 100) if total > 0 else 0
        self.progress_var.set(percent)
        self.status_var.set(f"更新をダウンロード中... {percent:.0f}%")

    def _show_update_done(self, release: updater.ReleaseInfo) -> None:
        """メインスレッドで更新完了を知らせ、アプリを終了する。

        exe を入れ替えた後は、まだ読み込んでいないモジュールを読めなくなるため、
        そのまま使い続けずに終了する。
        """
        self.progress_var.set(100)
        self.status_var.set("更新完了")
        self._log(f"v{release.version} に更新しました。")
        messagebox.showinfo(
            "アップデート",
            f"v{release.version} に更新しました。\n"
            "アプリを終了します。もう一度起動してください。",
        )
        self.root.destroy()

    def _show_update_failed(self, release: updater.ReleaseInfo, error_msg: str) -> None:
        """メインスレッドで更新の失敗を表示する（今のバージョンのまま使い続けられる）"""
        self._is_updating = False
        self.start_btn.configure(state=tk.NORMAL)
        self.update_btn.configure(state=tk.NORMAL)
        self.progress_var.set(0)
        self.status_var.set("更新に失敗しました")
        self._log(f"更新エラー: {error_msg}")

        message = f"更新に失敗しました。\n{error_msg}"
        if release.page_url.startswith("https://"):
            if messagebox.askyesno(
                "アップデート",
                message + "\n\nリリースページを開いて手動でダウンロードしますか？",
                icon=messagebox.ERROR,
            ):
                webbrowser.open(release.page_url)
        else:
            messagebox.showerror("アップデート", message)

    def _log(self, message: str) -> None:
        """ログ表示エリアにメッセージを追加する"""
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, message + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _clear_log(self) -> None:
        """ログ表示をクリアする"""
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def run(self) -> None:
        """アプリケーションを起動する"""
        self.root.mainloop()


def main() -> None:
    app = PhotoImporterApp()
    app.run()


if __name__ == "__main__":
    main()
