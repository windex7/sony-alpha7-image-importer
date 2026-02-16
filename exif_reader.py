"""EXIF情報から撮影日時を取得するモジュール"""

import os
from datetime import datetime
from pathlib import Path

import exifread
from PIL import Image
from PIL.ExifTags import Base as ExifBase


# Sony ARWファイルのマジックバイト (TIFF形式)
SUPPORTED_EXTENSIONS = {".arw", ".jpg", ".jpeg"}


def get_capture_date(file_path: str) -> datetime:
    """
    画像ファイルからEXIF撮影日時を取得する。
    取得できない場合はファイルの更新日時にフォールバックする。

    Args:
        file_path: 画像ファイルのパス

    Returns:
        撮影日時のdatetimeオブジェクト
    """
    ext = Path(file_path).suffix.lower()

    if ext == ".arw":
        date = _read_exif_with_exifread(file_path)
    elif ext in {".jpg", ".jpeg"}:
        date = _read_exif_with_pillow(file_path)
        if date is None:
            date = _read_exif_with_exifread(file_path)
    else:
        date = None

    if date is None:
        date = _get_file_modified_date(file_path)

    return date


def _read_exif_with_pillow(file_path: str) -> datetime | None:
    """PillowでJPEGのEXIF DateTimeOriginalを読み取る"""
    try:
        with Image.open(file_path) as img:
            exif_data = img.getexif()
            if not exif_data:
                return None
            # DateTimeOriginal (36867)
            date_str = exif_data.get(ExifBase.DateTimeOriginal)
            if date_str is None:
                # DateTime (306) にフォールバック
                date_str = exif_data.get(ExifBase.DateTime)
            if date_str:
                return _parse_exif_datetime(str(date_str))
    except Exception:
        pass
    return None


def _read_exif_with_exifread(file_path: str) -> datetime | None:
    """exifreadでRAW/JPEGのEXIF DateTimeOriginalを読み取る"""
    try:
        with open(file_path, "rb") as f:
            tags = exifread.process_file(f, stop_tag="DateTimeOriginal", details=False)
            date_str = tags.get("EXIF DateTimeOriginal")
            if date_str is None:
                date_str = tags.get("Image DateTime")
            if date_str:
                return _parse_exif_datetime(str(date_str))
    except Exception:
        pass
    return None


def _parse_exif_datetime(date_str: str) -> datetime | None:
    """EXIF日時文字列 'YYYY:MM:DD HH:MM:SS' をdatetimeに変換する"""
    try:
        return datetime.strptime(date_str, "%Y:%m:%d %H:%M:%S")
    except (ValueError, TypeError):
        return None


def _get_file_modified_date(file_path: str) -> datetime:
    """ファイルの更新日時を取得する(フォールバック用)"""
    timestamp = os.path.getmtime(file_path)
    return datetime.fromtimestamp(timestamp)


def is_supported_file(file_path: str) -> bool:
    """対応する画像ファイルかどうかを判定する"""
    return Path(file_path).suffix.lower() in SUPPORTED_EXTENSIONS


def format_date_folder(dt: datetime) -> str:
    """datetimeをYYYY-MM-DD形式のフォルダ名に変換する"""
    return dt.strftime("%Y-%m-%d")
