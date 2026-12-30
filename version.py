"""アプリケーションのバージョン番号

リリース手順:
  1. 下の __version__ を上げてコミットする
  2. 同じ番号のタグを付ける        git tag v1.2.3
  3. コミットとタグをプッシュする  git push origin main v1.2.3
  → GitHub Actions が exe をビルドしてリリースに添付する（.github/workflows/release.yml）

タグ名は "v" + __version__ と一致させること（一致しないとリリースのビルドは失敗する）。
"""

__version__ = "1.0.0"
