"""ファイル操作モジュール - コピー・削除・フォルダ作成を管理"""

import json
import logging
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from exif_reader import format_date_folder, get_capture_date, is_supported_file

logger = logging.getLogger(__name__)

# 処理済みファイルのログをアプリケーションフォルダに保存
_APP_DIR = Path(__file__).resolve().parent
PROCESSED_LOG_FILE = _APP_DIR / "processed_files.json"


@dataclass
class ImportResult:
    """1ファイルの取り込み結果"""
    source_path: str
    dest_path: str
    success: bool
    deleted_from_source: bool = False
    error: str = ""


@dataclass
class ImportSummary:
    """取り込み処理全体のサマリー"""
    total_files: int = 0
    imported: int = 0
    skipped: int = 0
    errors: int = 0
    results: list[ImportResult] = field(default_factory=list)


def scan_source_files(source_dir: str) -> list[str]:
    """
    ソースディレクトリから対応する画像ファイルの一覧を取得する。

    Args:
        source_dir: スキャン対象のディレクトリパス

    Returns:
        対応する画像ファイルのフルパスリスト
    """
    files = []
    source_path = Path(source_dir)

    if not source_path.exists():
        raise FileNotFoundError(f"ソースディレクトリが見つかりません: {source_dir}")

    for root, _dirs, filenames in os.walk(source_path):
        for filename in filenames:
            file_path = os.path.join(root, filename)
            if is_supported_file(file_path):
                files.append(file_path)

    files.sort()
    return files


def copy_file_to_dest(
    source_file: str,
    dest_base_dir: str,
) -> ImportResult:
    """
    1ファイルをコピーし、成功したらソースから削除する。
    YYYY-MM-DD形式のサブフォルダに配置する。

    Args:
        source_file: コピー元のファイルパス
        dest_base_dir: コピー先のベースディレクトリ

    Returns:
        ImportResult
    """
    try:
        # EXIF撮影日時を取得
        capture_date = get_capture_date(source_file)
        folder_name = format_date_folder(capture_date)

        # 出力先フォルダを作成
        dest_folder = Path(dest_base_dir) / folder_name
        dest_folder.mkdir(parents=True, exist_ok=True)

        # 同名ファイル対策：連番付与
        dest_file = _get_unique_dest_path(dest_folder, Path(source_file).name)

        # ファイルコピー
        shutil.copy2(source_file, dest_file)

        # コピー先のファイルサイズ検証
        source_size = os.path.getsize(source_file)
        dest_size = os.path.getsize(dest_file)

        if source_size != dest_size:
            os.remove(dest_file)
            return ImportResult(
                source_path=source_file,
                dest_path=str(dest_file),
                success=False,
                error="ファイルサイズが一致しません。コピーに失敗した可能性があります。",
            )

        # ソースファイル削除
        try:
            os.remove(source_file)
            deleted = True
        except OSError as e:
            logger.warning(f"ソースファイルの削除に失敗: {source_file} - {e}")
            deleted = False

        return ImportResult(
            source_path=source_file,
            dest_path=str(dest_file),
            success=True,
            deleted_from_source=deleted,
        )

    except Exception as e:
        logger.error(f"ファイル処理エラー: {source_file} - {e}")
        return ImportResult(
            source_path=source_file,
            dest_path="",
            success=False,
            error=str(e),
        )


def _get_unique_dest_path(dest_folder: Path, filename: str) -> Path:
    """同名ファイルが存在する場合、連番を付与してユニークなパスを返す"""
    dest_path = dest_folder / filename
    if not dest_path.exists():
        return dest_path

    stem = Path(filename).stem
    suffix = Path(filename).suffix
    counter = 1

    while True:
        new_name = f"{stem}_{counter}{suffix}"
        dest_path = dest_folder / new_name
        if not dest_path.exists():
            return dest_path
        counter += 1


def _make_file_key(file_path: str) -> str:
    """ファイルパス+サイズ+更新日時からユニークキーを生成する。
    同じパスでも中身が異なるファイル（カメラがファイル名を再利用した場合）を区別する。
    ドライブレターを除いたパスを使用する（接続のたびにドライブレターが変わる可能性があるため）。
    """
    stat = os.stat(file_path)
    _, path_without_drive = os.path.splitdrive(file_path)
    return f"{path_without_drive}|{stat.st_size}|{stat.st_mtime}"


def _normalize_key(key: str) -> str:
    """旧フォーマットのキー（ドライブレター付き）を新フォーマットに正規化する"""
    path_part, sep, rest = key.partition("|")
    if not sep:
        return key
    _, path_without_drive = os.path.splitdrive(path_part)
    return f"{path_without_drive}|{rest}"


def load_processed_log() -> set[str]:
    """処理済みファイルのログを読み込む"""
    if not PROCESSED_LOG_FILE.exists():
        return set()
    try:
        with open(PROCESSED_LOG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return {_normalize_key(k) for k in data.get("processed_files", [])}
    except (json.JSONDecodeError, OSError):
        return set()


def save_processed_log(processed_files: set[str]) -> None:
    """処理済みファイルのログを保存する"""
    data = {
        "last_updated": datetime.now().isoformat(),
        "processed_files": sorted(processed_files),
    }
    with open(PROCESSED_LOG_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
