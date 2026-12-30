"""メインアプリケーション - 写真取り込み処理のオーケストレーション"""

import json
import logging
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from file_manager import (
    APP_DIR,
    ImportResult,
    ImportSummary,
    _make_file_key,
    copy_file_to_dest,
    load_processed_log,
    save_processed_log,
    scan_source_files,
)

logger = logging.getLogger(__name__)

# 設定ファイルをアプリケーションフォルダに保存（起動時のカレントフォルダに依存させない）
CONFIG_FILE = APP_DIR / "config.json"


@dataclass
class AppConfig:
    """アプリケーション設定"""
    source_dir: str = ""
    dest_dir: str = ""

    def save(self, config_path: str | Path | None = None) -> None:
        path = config_path or CONFIG_FILE
        data = {"source_dir": self.source_dir, "dest_dir": self.dest_dir}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    @classmethod
    def load(cls, config_path: str | Path | None = None) -> "AppConfig":
        path = config_path or CONFIG_FILE
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return cls(
                    source_dir=data.get("source_dir", ""),
                    dest_dir=data.get("dest_dir", ""),
                )
        except (FileNotFoundError, json.JSONDecodeError):
            return cls()


def detect_camera_drives() -> list[str]:
    """カメラのSDカードドライブを自動検出する。
    リムーバブルドライブ（DriveType=2）の中からDCIMフォルダを持つドライブを返す。
    """
    try:
        result = subprocess.run(
            [
                "powershell", "-Command",
                "Get-WmiObject Win32_LogicalDisk"
                " | Where-Object { $_.DriveType -eq 2 }"
                " | Select-Object -ExpandProperty DeviceID",
            ],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode != 0:
            return []

        drives = []
        for line in result.stdout.strip().splitlines():
            drive = line.strip()
            if not drive:
                continue
            dcim_path = Path(drive + "/") / "DCIM"
            if dcim_path.is_dir():
                drives.append(str(dcim_path))
        return sorted(drives)
    except Exception:
        return []


# コールバック型の定義
ProgressCallback = Callable[[int, int, str], None]  # (current, total, filename)
CompleteCallback = Callable[[ImportSummary], None]


class PhotoImporter:
    """写真取り込みを管理するメインクラス"""

    def __init__(self) -> None:
        self.config = AppConfig.load()
        self._cancel_event = threading.Event()
        self._is_running = False

    @property
    def is_running(self) -> bool:
        return self._is_running

    def start_import(
        self,
        source_dirs: str,
        dest_dir: str,
        on_progress: ProgressCallback | None = None,
        on_complete: CompleteCallback | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        """
        別スレッドで取り込み処理を開始する。

        Args:
            source_dirs: 取り込み元ディレクトリ（セミコロン区切りで複数指定可）
            dest_dir: 取り込み先ベースディレクトリ
            on_progress: 進捗コールバック (current, total, filename)
            on_complete: 完了コールバック (ImportSummary)
            on_error: エラーコールバック (error_message)
        """
        if self._is_running:
            return

        self._cancel_event.clear()
        self._is_running = True

        # 設定を保存
        self.config.source_dir = source_dirs
        self.config.dest_dir = dest_dir
        self.config.save()

        thread = threading.Thread(
            target=self._import_worker,
            args=(source_dirs, dest_dir, on_progress, on_complete, on_error),
            daemon=True,
        )
        thread.start()

    def cancel_import(self) -> None:
        """実行中の取り込み処理をキャンセルする"""
        self._cancel_event.set()

    def _import_worker(
        self,
        source_dirs: str,
        dest_dir: str,
        on_progress: ProgressCallback | None,
        on_complete: CompleteCallback | None,
        on_error: Callable[[str], None] | None,
    ) -> None:
        """取り込み処理のワーカースレッド"""
        summary = ImportSummary()

        try:
            # セミコロン区切りで複数ソースディレクトリを処理
            dirs = [d.strip() for d in source_dirs.split(";") if d.strip()]

            # 全ソースからファイルを収集
            files: list[str] = []
            for source_dir in dirs:
                try:
                    files.extend(scan_source_files(source_dir))
                except FileNotFoundError:
                    logger.warning(f"スキップ: {source_dir} (見つかりません)")

            summary.total_files = len(files)

            if not files:
                if on_complete:
                    on_complete(summary)
                return

            # 処理済みログを読み込み
            processed = load_processed_log()

            for i, file_path in enumerate(files):
                # キャンセルチェック
                if self._cancel_event.is_set():
                    logger.info("取り込み処理がキャンセルされました")
                    break

                filename = Path(file_path).name
                file_key = _make_file_key(file_path)

                # 処理済みファイルをスキップ（パス+サイズ+更新日時で判定）
                if file_key in processed:
                    summary.skipped += 1
                    if on_progress:
                        on_progress(i + 1, summary.total_files, f"スキップ: {filename}")
                    continue

                # 進捗通知
                if on_progress:
                    on_progress(i + 1, summary.total_files, filename)

                # ファイルをコピー＆削除
                result = copy_file_to_dest(file_path, dest_dir)

                if result.success:
                    if result.skipped:
                        # 保存先に同じ内容のファイルがあった（ソースは残す）
                        summary.skipped += 1
                        if on_progress:
                            on_progress(
                                i + 1,
                                summary.total_files,
                                f"スキップ（保存先に同じ内容のファイルあり）: {filename}",
                            )
                    else:
                        summary.imported += 1
                        if result.renamed:
                            summary.renamed += 1
                            if on_progress:
                                on_progress(
                                    i + 1,
                                    summary.total_files,
                                    "別名で保存（同名で内容の異なるファイルあり）: "
                                    f"{filename} → {Path(result.dest_path).name}",
                                )
                    processed.add(file_key)
                    # 1ファイルごとにログを保存（中断対策）
                    save_processed_log(processed)
                else:
                    summary.errors += 1
                    logger.error(f"取り込み失敗: {file_path} - {result.error}")

                summary.results.append(result)

        except Exception as e:
            logger.error(f"予期しないエラー: {e}")
            if on_error:
                on_error(f"予期しないエラーが発生しました: {e}")
        finally:
            self._is_running = False
            if on_complete:
                on_complete(summary)
