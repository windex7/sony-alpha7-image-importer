"""ファイル操作モジュール - コピー・削除・フォルダ作成を管理"""

import json
import logging
import os
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from exif_reader import format_date_folder, get_capture_date, is_supported_file

logger = logging.getLogger(__name__)

def _get_app_dir() -> Path:
    """アプリケーションフォルダを返す。

    exe化（PyInstaller）されている場合、__file__ は終了時に削除される
    一時展開フォルダを指すため、exe のあるフォルダを使う。
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


# 設定や処理済みログを保存するアプリケーションフォルダ
APP_DIR = _get_app_dir()

# 処理済みファイルのログをアプリケーションフォルダに保存
PROCESSED_LOG_FILE = APP_DIR / "processed_files.json"

# 中身を比較するときに一度に読み込むサイズ
_COMPARE_CHUNK_SIZE = 1024 * 1024


@dataclass
class ImportResult:
    """1ファイルの取り込み結果"""
    source_path: str
    dest_path: str
    success: bool
    deleted_from_source: bool = False
    error: str = ""
    # 保存先に同じ内容のファイルが既にあったため、コピーしなかった
    skipped: bool = False
    # 保存先に同名で内容の異なるファイルがあったため、連番付きの別名で保存した
    renamed: bool = False


@dataclass
class ImportSummary:
    """取り込み処理全体のサマリー"""
    total_files: int = 0
    imported: int = 0
    skipped: int = 0
    renamed: int = 0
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

    保存先に同名ファイルがある場合は中身を比較する。
    同じ内容ならコピーせずスキップし（ソースは削除しない）、
    異なる内容なら連番付きの別名で保存する。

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

        # 同名ファイル対策：同じ内容ならスキップ、異なる内容なら連番付与
        filename = Path(source_file).name
        dest_file, already_exists = _resolve_dest_path(
            source_file, dest_folder, filename
        )
        if already_exists:
            return ImportResult(
                source_path=source_file,
                dest_path=str(dest_file),
                success=True,
                skipped=True,
            )
        renamed = dest_file.name != filename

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
            renamed=renamed,
        )

    except Exception as e:
        logger.error(f"ファイル処理エラー: {source_file} - {e}")
        return ImportResult(
            source_path=source_file,
            dest_path="",
            success=False,
            error=str(e),
        )


def _resolve_dest_path(
    source_file: str, dest_folder: Path, filename: str
) -> tuple[Path, bool]:
    """保存先のパスを決める。

    同名ファイル（および過去に連番付きで保存したファイル）と中身を比較し、
    同じ内容のものがあればそのパスと True を返す（コピー不要）。
    なければ、空いている最初の名前（元の名前 → _1 → _2 …）と False を返す。
    """
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    dest_path = dest_folder / filename
    counter = 0

    while dest_path.exists():
        if _files_identical(source_file, dest_path):
            return dest_path, True
        counter += 1
        dest_path = dest_folder / f"{stem}_{counter}{suffix}"

    return dest_path, False


def _files_identical(file_a: str | Path, file_b: str | Path) -> bool:
    """2つのファイルの中身が完全に一致するかを判定する。

    サイズが違えば読まずに不一致とし、同じならバイト単位で比較する。
    """
    if not os.path.isfile(file_a) or not os.path.isfile(file_b):
        return False
    if os.path.getsize(file_a) != os.path.getsize(file_b):
        return False

    with open(file_a, "rb") as fa, open(file_b, "rb") as fb:
        while True:
            chunk_a = fa.read(_COMPARE_CHUNK_SIZE)
            chunk_b = fb.read(_COMPARE_CHUNK_SIZE)
            if chunk_a != chunk_b:
                return False
            if not chunk_a:
                return True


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
