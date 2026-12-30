"""アップデートモジュール - GitHubのリリースを参照して exe を更新する"""

import hashlib
import http.client
import json
import logging
import os
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

GITHUB_REPO = "windex7/sony-alpha7-image-importer"
LATEST_RELEASE_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
# ダウンロードを許可するURLの先頭（このリポジトリのリリース添付ファイルだけ）
DOWNLOAD_URL_PREFIX = f"https://github.com/{GITHUB_REPO}/releases/download/"

ASSET_NAME = "PhotoImporter.exe"
HASH_ASSET_NAME = ASSET_NAME + ".sha256"

USER_AGENT = "PhotoImporter-Updater"
CHECK_TIMEOUT = 5  # 秒（起動時の確認で待たせない）
DOWNLOAD_TIMEOUT = 30  # 秒
MAX_DOWNLOAD_SIZE = 300 * 1024 * 1024
_CHUNK_SIZE = 256 * 1024

# (受信済みバイト数, 全体のバイト数)
DownloadProgressCallback = Callable[[int, int], None]


# 通信・書き込みで起こりうる例外（URLError や タイムアウトは OSError に含まれる）
_IO_ERRORS = (OSError, http.client.HTTPException)


class UpdateError(Exception):
    """更新に失敗したことを表す（メッセージはそのまま画面に表示する）"""


@dataclass
class ReleaseInfo:
    """GitHubのリリース1件の情報"""
    version: str
    notes: str
    page_url: str
    asset_url: str
    asset_size: int
    sha256: str = ""
    hash_url: str = ""


def is_frozen() -> bool:
    """exe化（PyInstaller）された状態で実行されているか"""
    return bool(getattr(sys, "frozen", False))


def parse_version(text: str) -> tuple[int, ...] | None:
    """'v1.2.3' や '1.2.3' を (1, 2, 3) に変換する。数字とドット以外を含む場合は None"""
    text = text.strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    parts = text.split(".")
    if not all(part.isascii() and part.isdigit() for part in parts):
        return None
    numbers = [int(part) for part in parts]
    # 1.0 と 1.0.0 を同じ扱いにするため、末尾の 0 を落とす
    while len(numbers) > 1 and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers)


def is_newer(candidate: str, current: str) -> bool:
    """candidate が current より新しいバージョンか。解釈できない場合は False"""
    candidate_version = parse_version(candidate)
    current_version = parse_version(current)
    if candidate_version is None or current_version is None:
        return False
    return candidate_version > current_version


def parse_release(data: dict) -> ReleaseInfo | None:
    """GitHub APIのリリース情報から、更新に必要な情報を取り出す。

    exe が添付されていない・バージョンが読めないなど、更新に使えない場合は None
    """
    tag = str(data.get("tag_name") or "")
    if parse_version(tag) is None:
        return None

    assets = {
        str(asset.get("name")): asset
        for asset in data.get("assets") or []
        if isinstance(asset, dict)
    }
    exe_asset = assets.get(ASSET_NAME)
    if exe_asset is None:
        return None

    asset_url = str(exe_asset.get("browser_download_url") or "")
    if not asset_url.startswith(DOWNLOAD_URL_PREFIX):
        return None

    hash_url = str((assets.get(HASH_ASSET_NAME) or {}).get("browser_download_url") or "")
    if not hash_url.startswith(DOWNLOAD_URL_PREFIX):
        hash_url = ""

    return ReleaseInfo(
        version=tag.strip().lstrip("vV"),
        notes=str(data.get("body") or "").strip(),
        page_url=str(data.get("html_url") or ""),
        asset_url=asset_url,
        asset_size=int(exe_asset.get("size") or 0),
        sha256=_normalize_sha256(str(exe_asset.get("digest") or "")),
        hash_url=hash_url,
    )


def check_for_update(current_version: str) -> ReleaseInfo | None:
    """最新リリースを確認し、今より新しければその情報を返す。

    新しいものがない場合や、確認できなかった場合（オフラインなど）は None
    """
    try:
        with _open_url(LATEST_RELEASE_URL, CHECK_TIMEOUT) as response:
            data = json.loads(response.read(2 * 1024 * 1024))
        release = parse_release(data) if isinstance(data, dict) else None
    except (*_IO_ERRORS, ValueError, TypeError) as e:
        logger.info(f"更新の確認に失敗: {e}")
        return None

    if release is None or not is_newer(release.version, current_version):
        return None
    return release


def download_update(
    release: ReleaseInfo,
    target_exe: Path,
    on_progress: DownloadProgressCallback | None = None,
) -> Path:
    """新しい exe を target_exe と同じフォルダにダウンロードし、ハッシュ値を検証する。

    Returns:
        ダウンロードしたファイルのパス（target_exe の名前 + ".new"）

    Raises:
        UpdateError: ダウンロードや検証に失敗した場合（途中のファイルは残さない）
    """
    expected_hash = release.sha256 or _fetch_expected_hash(release)
    if not expected_hash:
        raise UpdateError("リリースにハッシュ値がないため、更新を中止しました。")

    new_path = _with_suffix(target_exe, ".new")
    hasher = hashlib.sha256()
    received = 0

    try:
        with _open_url(release.asset_url, DOWNLOAD_TIMEOUT) as response, \
                open(new_path, "wb") as f:
            while chunk := response.read(_CHUNK_SIZE):
                received += len(chunk)
                if received > MAX_DOWNLOAD_SIZE:
                    raise UpdateError("ダウンロードするファイルが大きすぎます。")
                f.write(chunk)
                hasher.update(chunk)
                if on_progress:
                    on_progress(received, release.asset_size)
    except PermissionError as e:
        _remove_quietly(new_path)
        raise UpdateError(
            f"アプリのあるフォルダに書き込めません: {target_exe.parent}"
        ) from e
    except _IO_ERRORS as e:
        _remove_quietly(new_path)
        raise UpdateError(f"ダウンロードに失敗しました: {e}") from e
    except UpdateError:
        _remove_quietly(new_path)
        raise

    if hasher.hexdigest() != expected_hash:
        _remove_quietly(new_path)
        raise UpdateError(
            "ダウンロードしたファイルのハッシュ値が一致しません。更新を中止しました。"
        )
    return new_path


def apply_update(new_file: Path, target_exe: Path) -> None:
    """target_exe を new_file に入れ替える。

    実行中の exe は上書きできないが改名はできるため、
    今の exe を ".old" に改名してから、新しい exe を元の名前にする。
    ".old" は次回起動時に cleanup_leftovers() で削除する。

    Raises:
        UpdateError: 入れ替えに失敗した場合（今の exe は元の名前のまま残す）
    """
    old_path = _with_suffix(target_exe, ".old")
    try:
        if old_path.exists():
            old_path.unlink()
        os.replace(target_exe, old_path)
    except OSError as e:
        _remove_quietly(new_file)
        raise UpdateError(f"今のバージョンを退避できませんでした: {e}") from e

    try:
        os.replace(new_file, target_exe)
    except OSError as e:
        # 元に戻す
        try:
            os.replace(old_path, target_exe)
        except OSError as rollback_error:
            logger.error(f"元のバージョンに戻せませんでした: {rollback_error}")
        _remove_quietly(new_file)
        raise UpdateError(f"新しいバージョンを配置できませんでした: {e}") from e


def cleanup_leftovers(target_exe: Path) -> None:
    """前回の更新で残った一時ファイル（.old / .new）を削除する"""
    for suffix in (".old", ".new"):
        _remove_quietly(_with_suffix(target_exe, suffix))


def _open_url(url: str, timeout: float):
    """HTTPSのURLを開く（GitHubはUser-Agentのないリクエストを拒否する）"""
    if not url.startswith("https://"):
        raise UpdateError(f"HTTPS以外のURLは開けません: {url}")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
    )
    return urllib.request.urlopen(request, timeout=timeout)


def _fetch_expected_hash(release: ReleaseInfo) -> str:
    """リリースに添付された .sha256 ファイルからハッシュ値を取得する"""
    if not release.hash_url:
        return ""
    try:
        with _open_url(release.hash_url, CHECK_TIMEOUT) as response:
            text = response.read(4096).decode("ascii", errors="replace")
    except _IO_ERRORS as e:
        raise UpdateError(f"ハッシュ値を取得できませんでした: {e}") from e
    # 形式: "<ハッシュ値>  PhotoImporter.exe"
    return _normalize_sha256(text.split()[0] if text.split() else "")


def _normalize_sha256(text: str) -> str:
    """'sha256:ABC...' や 'abc...' を小文字64桁の16進数にそろえる。不正な値は空文字"""
    text = text.strip().lower()
    if text.startswith("sha256:"):
        text = text[len("sha256:"):]
    if len(text) == 64 and all(c in "0123456789abcdef" for c in text):
        return text
    return ""


def _with_suffix(path: Path, suffix: str) -> Path:
    """ファイル名の末尾に suffix を足したパスを返す（PhotoImporter.exe → PhotoImporter.exe.new）"""
    return path.with_name(path.name + suffix)


def _remove_quietly(path: Path) -> None:
    """ファイルを削除する。存在しない・使用中などで消せなくても無視する"""
    try:
        path.unlink()
    except OSError:
        pass
