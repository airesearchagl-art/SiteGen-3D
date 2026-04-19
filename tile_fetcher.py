"""
tile_fetcher.py
===============
Google Photorealistic 3D Tiles API からタイルを取得するモジュール。

設計原則:
    1. count_tiles() と download() を分離 → main.py の課金安全装置と連携
    2. max_lod で再帰深さを制限 → 課金・サイズの暴走防止
    3. AOI (Area of Interest) フィルタで半径外タイルをスキップ
    4. tqdm + エリア情報でどこを取得中か CLI に表示
    5. asyncio + aiohttp で並列ダウンロードして I/O 効率化

Google 3D Tiles ツリー構造:
    root.json
      └─ content.uri  →  tileset_XXXX.json  (子タイルセット)
            └─ content.uri  →  mesh_YYYY.glb (リーフ: 実ジオメトリ)

セッション管理:
    root.json の URL パラメータに含まれる session トークンを
    全後続リクエストに引き継ぐ必要がある。
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import aiohttp
import requests
from tqdm import tqdm

from coord_transform import LLH, approximate_aoi_bbox

# ---------------------------------------------------------------------------
# 定数
# ---------------------------------------------------------------------------
GOOGLE_3D_TILES_ROOT = "https://tile.googleapis.com/v1/3dtiles/root.json"

# tileset.json のコンテンツタイプ
_JSON_CONTENT_TYPES = {"application/json", "application/json; charset=utf-8"}

# バインディングボリューム種別
_BV_REGION = "region"
_BV_BOX = "box"
_BV_SPHERE = "sphere"

# セッションパラメータ名 (Google独自)
_SESSION_PARAM = "session"


# ---------------------------------------------------------------------------
# データクラス
# ---------------------------------------------------------------------------
@dataclass
class TileInfo:
    """取得対象タイルの情報"""
    url: str                   # .glb / tileset.json の完全URL
    lod: int                   # このタイルのLOD深さ (root=0)
    bbox_rad: Optional[tuple[float, float, float, float]] = None
    # (west, south, east, north) [rad] ─ region型のみ


@dataclass
class FetchResult:
    """タイル取得の集計結果"""
    tile_infos: list[TileInfo] = field(default_factory=list)
    session: str = ""


# ---------------------------------------------------------------------------
# ユーティリティ
# ---------------------------------------------------------------------------
def _inject_params(url: str, extra: dict[str, str]) -> str:
    """
    URL のクエリパラメータに extra を追加/上書きして返す。
    既存の key は上書きしない (key が extra になければ保持)。
    """
    parsed = urlparse(url)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    for k, v in extra.items():
        qs[k] = [v]
    new_query = urlencode({k: v[0] for k, v in qs.items()})
    return urlunparse(parsed._replace(query=new_query))


def _extract_session(url: str) -> str:
    """URL から session パラメータを抽出する。なければ空文字。"""
    qs = parse_qs(urlparse(url).query)
    return qs.get(_SESSION_PARAM, [""])[0]


def _region_intersects_aoi(
    region: list[float],
    aoi_rad: tuple[float, float, float, float],
) -> bool:
    """
    3D Tiles の boundingVolume.region と AOI の交差判定。

    Args:
        region:  [west, south, east, north, minH, maxH] [rad]
        aoi_rad: (west, south, east, north) [rad]

    Returns:
        True: 交差あり
    """
    t_w, t_s, t_e, t_n = region[0], region[1], region[2], region[3]
    a_w, a_s, a_e, a_n = aoi_rad
    return t_w <= a_e and t_e >= a_w and t_s <= a_n and t_n >= a_s


def _box_center_intersects_aoi(
    box: list[float],
    aoi_rad: tuple[float, float, float, float],
    margin_rad: float = 0.005,  # ~500m の余裕
) -> bool:
    """
    boundingVolume.box の中心 ECEF を粗いラジアン座標に変換して AOI 判定する。

    box: [cx, cy, cz, ...halfAxes×9] (ECEF [m])
    完全な OBB 判定は重いので、中心点の緯度経度が AOI+margin 内かで近似する。
    """
    cx, cy, cz = box[0], box[1], box[2]
    # ECEF → 緯度経度 (atan2 による簡易計算)
    lon_rad = math.atan2(cy, cx)
    p = math.sqrt(cx ** 2 + cy ** 2)
    lat_rad = math.atan2(cz, p)

    a_w, a_s, a_e, a_n = aoi_rad
    return (
        a_w - margin_rad <= lon_rad <= a_e + margin_rad
        and a_s - margin_rad <= lat_rad <= a_n + margin_rad
    )


def _sphere_intersects_aoi(
    sphere: list[float],
    aoi_rad: tuple[float, float, float, float],
    margin_rad: float = 0.005,
) -> bool:
    """
    boundingVolume.sphere の中心を AOI と照合する (近似)。
    sphere: [cx, cy, cz, radius]
    """
    return _box_center_intersects_aoi(sphere, aoi_rad, margin_rad)


def _tile_intersects_aoi(
    tile_node: dict,
    aoi_rad: tuple[float, float, float, float],
) -> bool:
    """タイルノードの boundingVolume が AOI と交差するか判定する。"""
    bv = tile_node.get("boundingVolume", {})
    if _BV_REGION in bv:
        return _region_intersects_aoi(bv[_BV_REGION], aoi_rad)
    if _BV_BOX in bv:
        return _box_center_intersects_aoi(bv[_BV_BOX], aoi_rad)
    if _BV_SPHERE in bv:
        return _sphere_intersects_aoi(bv[_BV_SPHERE], aoi_rad)
    # 不明な形式は通過させる
    return True


# ---------------------------------------------------------------------------
# TileFetcher
# ---------------------------------------------------------------------------
class TileFetcher:
    """
    Google 3D Tiles API のタイルツリーを走査・取得するクラス。

    使用例::

        fetcher = TileFetcher(api_key="YOUR_KEY", max_tiles=30, max_lod=5)
        count   = fetcher.count_tiles(lat=35.68, lon=139.77, radius_m=500)
        print(f"取得予定: {count} タイル")

        paths = fetcher.download(
            lat=35.68, lon=139.77, radius_m=500, output_dir=Path("./output")
        )
    """

    def __init__(
        self,
        api_key: str,
        max_tiles: int = 50,
        max_lod: int = 6,
        concurrency: int = 8,
        timeout_sec: int = 30,
    ) -> None:
        """
        Args:
            api_key:      Google Maps Platform API キー
            max_tiles:    取得する GLB の上限枚数
            max_lod:      タイルツリーの最大探索深さ (root=0)
                          数値が大きいほど高精度・高コスト
                          建築用途: 5〜7 が目安
            concurrency:  GLB 並列ダウンロード数
            timeout_sec:  リクエストタイムアウト [秒]
        """
        self.api_key = api_key
        self.max_tiles = max_tiles
        self.max_lod = max_lod
        self.concurrency = concurrency
        self.timeout_sec = timeout_sec
        self._session_token: str = ""

    # ------------------------------------------------------------------
    # 公開 API
    # ------------------------------------------------------------------

    def count_tiles(
        self,
        lat: float,
        lon: float,
        radius_m: float,
    ) -> int:
        """
        実際にダウンロードせず、対象タイル数だけをカウントして返す (課金なし)。

        root.json と tileset.json の JSON 走査のみ行う。
        GLB バイナリは取得しない。

        Args:
            lat:      中心緯度 [度]
            lon:      中心経度 [度]
            radius_m: 取得半径 [m]

        Returns:
            対象 GLB タイルの推定枚数
        """
        aoi_rad = self._build_aoi_rad(lat, lon, radius_m)
        result = self._traverse_tree(aoi_rad, dry_run=True)
        self._session_token = result.session
        return len(result.tile_infos)

    def download(
        self,
        lat: float,
        lon: float,
        radius_m: float,
        output_dir: Path,
    ) -> list[Path]:
        """
        対象タイルの GLB を全てダウンロードして output_dir に保存する。

        count_tiles() → main.py でユーザー確認 → download() の順で呼ぶ想定。

        Args:
            lat:        中心緯度 [度]
            lon:        中心経度 [度]
            radius_m:   取得半径 [m]
            output_dir: 出力ディレクトリ (存在しない場合は作成)

        Returns:
            保存した .glb ファイルパスのリスト
        """
        output_dir.mkdir(parents=True, exist_ok=True)
        aoi_rad = self._build_aoi_rad(lat, lon, radius_m)

        # タイルリスト収集 (セッショントークンが未取得なら走査も実施)
        result = self._traverse_tree(aoi_rad, dry_run=False)
        self._session_token = result.session
        tile_infos = result.tile_infos[: self.max_tiles]

        if not tile_infos:
            print("⚠️  対象範囲内にダウンロード可能なタイルが見つかりませんでした。")
            return []

        # 非同期一括ダウンロード
        saved = asyncio.run(
            self._download_all(tile_infos, output_dir)
        )
        return saved

    # ------------------------------------------------------------------
    # ツリー走査
    # ------------------------------------------------------------------

    def _build_aoi_rad(
        self,
        lat: float,
        lon: float,
        radius_m: float,
    ) -> tuple[float, float, float, float]:
        """AOI をラジアン単位の (west, south, east, north) タプルで返す。"""
        min_lat, min_lon, max_lat, max_lon = approximate_aoi_bbox(lat, lon, radius_m)
        return (
            math.radians(min_lon),
            math.radians(min_lat),
            math.radians(max_lon),
            math.radians(max_lat),
        )

    def _fetch_json(self, url: str) -> dict:
        """
        URL から JSON を同期取得する (ツリー走査用)。
        api_key と session を自動付与する。
        """
        params: dict[str, str] = {"key": self.api_key}
        if self._session_token:
            params[_SESSION_PARAM] = self._session_token

        resp = requests.get(url, params=params, timeout=self.timeout_sec)
        resp.raise_for_status()

        # セッショントークンを URL から抽出して保持
        if not self._session_token:
            # レスポンス内の URL に session が埋め込まれている場合がある
            token = _extract_session(resp.url)
            if token:
                self._session_token = token

        return resp.json()

    def _traverse_tree(
        self,
        aoi_rad: tuple[float, float, float, float],
        dry_run: bool = True,
    ) -> FetchResult:
        """
        タイルツリーを BFS で走査し、AOI 内・max_lod 以下のリーフ GLB を収集する。

        Args:
            aoi_rad: (west, south, east, north) [rad]
            dry_run: True なら GLB URL 収集のみ (JSON走査は実施)

        Returns:
            FetchResult: tile_infos, session
        """
        print("🔍 root.json を取得中...")
        root_data = self._fetch_json(GOOGLE_3D_TILES_ROOT)
        session = self._session_token

        result = FetchResult(session=session)
        # BFS キュー: (tile_node_dict, base_url, current_lod)
        queue: list[tuple[dict, str, int]] = []

        root_tile = root_data.get("root", {})
        if root_tile:
            queue.append((root_tile, GOOGLE_3D_TILES_ROOT, 0))

        # tqdm でツリー走査の進行を表示
        with tqdm(
            desc="🌳 タイルツリー走査",
            unit="node",
            dynamic_ncols=True,
            colour="cyan",
        ) as pbar:
            while queue:
                node, base_url, lod = queue.pop(0)
                pbar.update(1)

                # AOI フィルタ
                if not _tile_intersects_aoi(node, aoi_rad):
                    continue

                # content.uri が存在する場合: GLB or 子 tileset.json
                content = node.get("content") or node.get("contents", [{}])[0]
                uri = content.get("uri", "")

                if uri:
                    # 絶対 URL に解決
                    tile_url = self._resolve_url(uri, base_url)

                    if uri.endswith(".glb") or ".glb?" in uri:
                        # リーフタイル (GLB 本体)
                        if len(result.tile_infos) < self.max_tiles:
                            bv = node.get("boundingVolume", {})
                            bbox = None
                            if _BV_REGION in bv:
                                r = bv[_BV_REGION]
                                bbox = (r[0], r[1], r[2], r[3])
                            result.tile_infos.append(
                                TileInfo(url=tile_url, lod=lod, bbox_rad=bbox)
                            )
                            pbar.set_postfix({"GLB": len(result.tile_infos)})

                    elif lod < self.max_lod:
                        # 子タイルセット JSON → 再帰的に展開
                        try:
                            child_data = self._fetch_json(tile_url)
                            child_root = child_data.get("root", {})
                            if child_root:
                                queue.append((child_root, tile_url, lod + 1))
                        except Exception as exc:
                            tqdm.write(f"  ⚠️  子タイルセット取得エラー: {exc}")

                # children が存在する場合: ツリーを続けて展開
                children = node.get("children", [])
                if children and lod < self.max_lod:
                    for child in children:
                        queue.append((child, base_url, lod + 1))

        print(
            f"✅ 走査完了: {len(result.tile_infos)} タイルが AOI 内で見つかりました。"
            f" (LOD上限={self.max_lod}, タイル上限={self.max_tiles})"
        )
        return result

    @staticmethod
    def _resolve_url(uri: str, base_url: str) -> str:
        """
        相対 URI を base_url を基準に絶対 URL へ解決する。
        """
        if uri.startswith("http://") or uri.startswith("https://"):
            return uri
        # base_url のパス部分を取得してディレクトリを計算
        parsed = urlparse(base_url)
        base_dir = parsed.path.rsplit("/", 1)[0]
        new_path = f"{base_dir}/{uri.lstrip('/')}"
        return urlunparse(parsed._replace(path=new_path, query=""))

    # ------------------------------------------------------------------
    # 非同期ダウンロード
    # ------------------------------------------------------------------

    async def _download_all(
        self,
        tile_infos: list[TileInfo],
        output_dir: Path,
    ) -> list[Path]:
        """
        semaphore で並列数を制限しながら全 GLB を非同期ダウンロードする。

        進捗は tqdm でファイル数と受信バイト数を表示する。
        """
        semaphore = asyncio.Semaphore(self.concurrency)
        connector = aiohttp.TCPConnector(limit=self.concurrency)
        timeout = aiohttp.ClientTimeout(total=self.timeout_sec * 3)

        saved: list[Path] = []
        errors: list[str] = []

        async with aiohttp.ClientSession(
            connector=connector, timeout=timeout
        ) as http_session:
            tasks = [
                self._download_one(
                    info, idx, output_dir, http_session, semaphore
                )
                for idx, info in enumerate(tile_infos)
            ]

            with tqdm(
                total=len(tasks),
                desc="📥 GLB ダウンロード",
                unit="tile",
                dynamic_ncols=True,
                colour="green",
            ) as pbar:
                for coro in asyncio.as_completed(tasks):
                    result = await coro
                    if result is not None:
                        saved.append(result)
                        pbar.set_postfix(
                            {"saved": len(saved), "err": len(errors)}
                        )
                    else:
                        errors.append("failed")
                    pbar.update(1)

        if errors:
            print(f"  ⚠️  {len(errors)} タイルのダウンロードに失敗しました。")
        return saved

    async def _download_one(
        self,
        info: TileInfo,
        idx: int,
        output_dir: Path,
        http_session: aiohttp.ClientSession,
        semaphore: asyncio.Semaphore,
    ) -> Optional[Path]:
        """
        単一 GLB タイルをダウンロードして保存する。

        ファイル名: tile_{idx:04d}_lod{lod}.glb
        """
        url = _inject_params(
            info.url,
            {"key": self.api_key, _SESSION_PARAM: self._session_token},
        )
        file_name = f"tile_{idx:04d}_lod{info.lod}.glb"
        out_path = output_dir / file_name

        async with semaphore:
            try:
                async with http_session.get(url) as resp:
                    resp.raise_for_status()
                    content = await resp.read()

                # 取得した内容が JSON (エラーレスポンス等) の場合はスキップ
                if content[:4] != b"glTF":
                    tqdm.write(f"  ⚠️  非 GLB レスポンス: {file_name} ({len(content)} B)")
                    return None

                out_path.write_bytes(content)
                tqdm.write(
                    f"  ✅ {file_name}  {len(content)/1024:.1f} KB  LOD={info.lod}"
                )
                return out_path

            except Exception as exc:
                tqdm.write(f"  ❌ {file_name} 失敗: {exc}")
                return None
