"""updater モジュールのテスト（ネットワークには接続しない）

実行: python -m unittest discover -s tests -v
"""

import hashlib
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import updater  # noqa: E402

EXE_BYTES = b"new exe contents " * 50_000
EXE_HASH = hashlib.sha256(EXE_BYTES).hexdigest()
DOWNLOAD_BASE = updater.DOWNLOAD_URL_PREFIX + "v1.2.0/"


def make_release_json(tag="v1.2.0", digest=f"sha256:{EXE_HASH}", with_hash_asset=True) -> dict:
    assets = [
        {
            "name": "PhotoImporter.exe",
            "size": len(EXE_BYTES),
            "digest": digest,
            "browser_download_url": DOWNLOAD_BASE + "PhotoImporter.exe",
        }
    ]
    if with_hash_asset:
        assets.append(
            {
                "name": "PhotoImporter.exe.sha256",
                "size": 82,
                "browser_download_url": DOWNLOAD_BASE + "PhotoImporter.exe.sha256",
            }
        )
    return {
        "tag_name": tag,
        "body": "変更点の説明",
        "html_url": f"https://github.com/{updater.GITHUB_REPO}/releases/tag/{tag}",
        "assets": assets,
    }


def fake_urlopen(responses: dict):
    """URLごとに決まった内容（bytes）または例外を返す urlopen の代役を作る"""

    def urlopen(request, timeout=None):
        result = responses[request.full_url]
        if isinstance(result, Exception):
            raise result
        return io.BytesIO(result)

    return urlopen


class VersionTest(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(updater.parse_version("1.10"), (1, 10))
        self.assertEqual(updater.parse_version("1.0.0"), (1,))
        self.assertIsNone(updater.parse_version("v1.2.3-beta"))
        self.assertIsNone(updater.parse_version(""))
        self.assertIsNone(updater.parse_version("latest"))

    def test_is_newer(self):
        self.assertTrue(updater.is_newer("v1.0.1", "1.0.0"))
        self.assertTrue(updater.is_newer("1.10.0", "1.9.9"))
        self.assertTrue(updater.is_newer("2", "1.9.9"))
        self.assertFalse(updater.is_newer("1.0", "1.0.0"))
        self.assertFalse(updater.is_newer("1.0.0", "1.0.0"))
        self.assertFalse(updater.is_newer("0.9.9", "1.0.0"))
        self.assertFalse(updater.is_newer("v2.0.0-rc1", "1.0.0"))


class ParseReleaseTest(unittest.TestCase):
    def test_normal_release(self):
        release = updater.parse_release(make_release_json())
        self.assertEqual(release.version, "1.2.0")
        self.assertEqual(release.asset_url, DOWNLOAD_BASE + "PhotoImporter.exe")
        self.assertEqual(release.asset_size, len(EXE_BYTES))
        self.assertEqual(release.sha256, EXE_HASH)
        self.assertEqual(release.hash_url, DOWNLOAD_BASE + "PhotoImporter.exe.sha256")
        self.assertEqual(release.notes, "変更点の説明")

    def test_release_without_exe_is_ignored(self):
        data = make_release_json()
        data["assets"] = [a for a in data["assets"] if a["name"] != "PhotoImporter.exe"]
        self.assertIsNone(updater.parse_release(data))

    def test_download_url_outside_this_repository_is_rejected(self):
        for url in (
            "https://example.com/PhotoImporter.exe",
            "http://github.com/windex7/sony-alpha7-image-importer/releases/download/v1.2.0/PhotoImporter.exe",
            "https://github.com/someone-else/repo/releases/download/v1.2.0/PhotoImporter.exe",
        ):
            data = make_release_json()
            data["assets"][0]["browser_download_url"] = url
            self.assertIsNone(updater.parse_release(data), url)

    def test_unreadable_tag_is_ignored(self):
        self.assertIsNone(updater.parse_release(make_release_json(tag="nightly")))

    def test_invalid_digest_becomes_empty(self):
        release = updater.parse_release(make_release_json(digest="sha256:xyz"))
        self.assertEqual(release.sha256, "")


class CheckForUpdateTest(unittest.TestCase):
    def check(self, response, current="1.0.0"):
        urlopen = fake_urlopen({updater.LATEST_RELEASE_URL: response})
        with mock.patch("updater.urllib.request.urlopen", urlopen):
            return updater.check_for_update(current)

    def test_newer_release_is_returned(self):
        release = self.check(json.dumps(make_release_json()).encode())
        self.assertEqual(release.version, "1.2.0")

    def test_same_or_older_release_returns_none(self):
        body = json.dumps(make_release_json()).encode()
        self.assertIsNone(self.check(body, current="1.2.0"))
        self.assertIsNone(self.check(body, current="1.3.0"))

    def test_failures_return_none(self):
        not_found = urllib.error.HTTPError(updater.LATEST_RELEASE_URL, 404, "Not Found", {}, None)
        for response in (
            urllib.error.URLError("offline"),
            not_found,
            TimeoutError("timed out"),
            b"not json",
            b"[]",
            json.dumps({"tag_name": "v9.0.0", "assets": "broken"}).encode(),
            json.dumps({"tag_name": "v9.0.0", "assets": [{"name": "PhotoImporter.exe", "size": {}}]}).encode(),
        ):
            self.assertIsNone(self.check(response), response)

    def test_request_sends_user_agent(self):
        seen = []

        def urlopen(request, timeout=None):
            seen.append((request.get_header("User-agent"), timeout))
            return io.BytesIO(json.dumps(make_release_json()).encode())

        with mock.patch("updater.urllib.request.urlopen", urlopen):
            updater.check_for_update("1.0.0")
        self.assertEqual(seen, [(updater.USER_AGENT, updater.CHECK_TIMEOUT)])


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.target = self.folder / "PhotoImporter.exe"
        self.target.write_bytes(b"old exe")
        self.new_path = self.folder / "PhotoImporter.exe.new"

    def download(self, release, responses, on_progress=None):
        with mock.patch("updater.urllib.request.urlopen", fake_urlopen(responses)):
            return updater.download_update(release, self.target, on_progress)

    def test_download_and_verify_with_api_digest(self):
        release = updater.parse_release(make_release_json())
        progress = []
        path = self.download(
            release,
            {release.asset_url: EXE_BYTES},
            lambda received, total: progress.append((received, total)),
        )
        self.assertEqual(path, self.new_path)
        self.assertEqual(path.read_bytes(), EXE_BYTES)
        self.assertEqual(progress[-1], (len(EXE_BYTES), len(EXE_BYTES)))
        self.assertGreater(len(progress), 1)
        self.assertEqual(self.target.read_bytes(), b"old exe")

    def test_falls_back_to_sha256_file(self):
        release = updater.parse_release(make_release_json(digest=None))
        self.assertEqual(release.sha256, "")
        hash_file = f"{EXE_HASH.upper()}  PhotoImporter.exe\r\n".encode()
        path = self.download(
            release, {release.asset_url: EXE_BYTES, release.hash_url: hash_file}
        )
        self.assertEqual(path.read_bytes(), EXE_BYTES)

    def test_hash_mismatch_is_rejected_and_file_removed(self):
        release = updater.parse_release(make_release_json())
        with self.assertRaisesRegex(updater.UpdateError, "ハッシュ値が一致しません"):
            self.download(release, {release.asset_url: EXE_BYTES + b"tampered"})
        self.assertFalse(self.new_path.exists())

    def test_release_without_any_hash_is_rejected(self):
        release = updater.parse_release(make_release_json(digest=None, with_hash_asset=False))
        with self.assertRaisesRegex(updater.UpdateError, "ハッシュ値がない"):
            self.download(release, {release.asset_url: EXE_BYTES})
        self.assertFalse(self.new_path.exists())

    def test_network_error_is_reported_and_file_removed(self):
        release = updater.parse_release(make_release_json())
        with self.assertRaisesRegex(updater.UpdateError, "ダウンロードに失敗"):
            self.download(release, {release.asset_url: urllib.error.URLError("reset")})
        self.assertFalse(self.new_path.exists())

    def test_too_large_download_is_rejected(self):
        release = updater.parse_release(make_release_json())
        with mock.patch("updater.MAX_DOWNLOAD_SIZE", 1024):
            with self.assertRaisesRegex(updater.UpdateError, "大きすぎます"):
                self.download(release, {release.asset_url: EXE_BYTES})
        self.assertFalse(self.new_path.exists())


class ApplyUpdateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.target = self.folder / "PhotoImporter.exe"
        self.target.write_bytes(b"old exe")
        self.new_file = self.folder / "PhotoImporter.exe.new"
        self.new_file.write_bytes(b"new exe")
        self.old_file = self.folder / "PhotoImporter.exe.old"

    def test_swap(self):
        updater.apply_update(self.new_file, self.target)
        self.assertEqual(self.target.read_bytes(), b"new exe")
        self.assertEqual(self.old_file.read_bytes(), b"old exe")
        self.assertFalse(self.new_file.exists())

    def test_swap_replaces_stale_old_file(self):
        self.old_file.write_bytes(b"older exe")
        updater.apply_update(self.new_file, self.target)
        self.assertEqual(self.old_file.read_bytes(), b"old exe")

    def test_rollback_when_new_file_cannot_be_placed(self):
        real_replace = updater.os.replace

        def failing_replace(src, dst):
            if Path(src) == self.new_file:
                raise PermissionError("locked")
            return real_replace(src, dst)

        with mock.patch("updater.os.replace", failing_replace):
            with self.assertRaisesRegex(updater.UpdateError, "配置できませんでした"):
                updater.apply_update(self.new_file, self.target)
        self.assertEqual(self.target.read_bytes(), b"old exe")
        self.assertFalse(self.old_file.exists())

    def test_cleanup_leftovers(self):
        self.old_file.write_bytes(b"older exe")
        updater.cleanup_leftovers(self.target)
        self.assertFalse(self.old_file.exists())
        self.assertFalse(self.new_file.exists())
        self.assertEqual(self.target.read_bytes(), b"old exe")
        updater.cleanup_leftovers(self.target)  # 何もなくてもエラーにならない


if __name__ == "__main__":
    unittest.main()
