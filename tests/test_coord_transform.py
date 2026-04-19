"""
tests/test_coord_transform.py
==============================
coord_transform.py のユニットテスト。

テスト対象:
    1. WGS84定数の確認
    2. LLH → ECEF 変換 (既知座標との照合)
    3. ECEF → ENU 変換 (原点チェック・方向チェック)
    4. 往復変換の精度 (LLH → ECEF → LLH, ECEF → ENU → ECEF)
    5. バッチ変換の整合性 (単点変換との一致)
    6. ENUTransformer クラスの統合テスト
    7. approximate_aoi_bbox ユーティリティのテスト

APIキーなしで全テスト通過可能。
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from coord_transform import (
    WGS84_A,
    WGS84_B,
    WGS84_E2,
    WGS84_F,
    ECEFPoint,
    ENUPoint,
    ENUTransformer,
    LLH,
    approximate_aoi_bbox,
    build_enu_rotation_matrix,
    ecef_batch_to_enu,
    ecef_to_llh,
    llh_to_ecef,
)

# ---------------------------------------------------------------------------
# フィクスチャ
# ---------------------------------------------------------------------------
@pytest.fixture
def tokyo_station() -> LLH:
    """東京駅 (35.6812°N, 139.7671°E, h=0m)"""
    return LLH(lat_deg=35.6812, lon_deg=139.7671, height_m=0.0)


@pytest.fixture
def transformer_tokyo(tokyo_station: LLH) -> ENUTransformer:
    """東京駅を原点とするENUTransformer"""
    return ENUTransformer(tokyo_station)


# ---------------------------------------------------------------------------
# 1. WGS84 定数の確認
# ---------------------------------------------------------------------------
class TestWGS84Constants:
    def test_semi_major_axis(self) -> None:
        """長半径は6378137.0 mであること"""
        assert WGS84_A == pytest.approx(6_378_137.0, abs=1e-6)

    def test_flattening(self) -> None:
        """扁平率は 1/298.257223563 であること"""
        assert WGS84_F == pytest.approx(1.0 / 298.257223563, rel=1e-10)

    def test_semi_minor_axis(self) -> None:
        """短半径 b = a*(1-f) の整合性"""
        b_expected = WGS84_A * (1.0 - WGS84_F)
        assert WGS84_B == pytest.approx(b_expected, rel=1e-12)

    def test_first_eccentricity_squared(self) -> None:
        """第一離心率の二乗 e² = 1 - (b/a)² の整合性"""
        e2_expected = 1.0 - (WGS84_B / WGS84_A) ** 2
        assert WGS84_E2 == pytest.approx(e2_expected, rel=1e-12)

    def test_e2_range(self) -> None:
        """e² は 0 < e² < 1 の範囲内であること (楕円体の必要条件)"""
        assert 0.0 < WGS84_E2 < 1.0


# ---------------------------------------------------------------------------
# 2. LLH → ECEF 変換
# ---------------------------------------------------------------------------
class TestLLHtoECEF:
    def test_equator_prime_meridian(self) -> None:
        """
        赤道上・本初子午線 (lat=0, lon=0, h=0) は X軸上にあること。
        X = WGS84_A, Y = 0, Z = 0
        """
        result = llh_to_ecef(LLH(0.0, 0.0, 0.0))
        assert result.x == pytest.approx(WGS84_A, rel=1e-9)
        assert result.y == pytest.approx(0.0, abs=1e-3)
        assert result.z == pytest.approx(0.0, abs=1e-3)

    def test_north_pole(self) -> None:
        """
        北極点 (lat=90, lon=0, h=0) は Z軸上にあること。
        X ≈ 0, Y ≈ 0, Z = WGS84_B
        """
        result = llh_to_ecef(LLH(90.0, 0.0, 0.0))
        assert result.x == pytest.approx(0.0, abs=1e-3)
        assert result.y == pytest.approx(0.0, abs=1e-3)
        assert result.z == pytest.approx(WGS84_B, rel=1e-9)

    def test_equator_90deg_east(self) -> None:
        """赤道上・東経90度 は Y軸上にあること。"""
        result = llh_to_ecef(LLH(0.0, 90.0, 0.0))
        assert result.x == pytest.approx(0.0, abs=1e-3)
        assert result.y == pytest.approx(WGS84_A, rel=1e-9)
        assert result.z == pytest.approx(0.0, abs=1e-3)

    def test_height_increases_radius(self) -> None:
        """高度100mを加えると、ECEFの距離が約100m増えること"""
        p0 = llh_to_ecef(LLH(35.0, 135.0, 0.0))
        p1 = llh_to_ecef(LLH(35.0, 135.0, 100.0))
        r0 = math.sqrt(p0.x**2 + p0.y**2 + p0.z**2)
        r1 = math.sqrt(p1.x**2 + p1.y**2 + p1.z**2)
        assert (r1 - r0) == pytest.approx(100.0, abs=1e-3)

    def test_tokyo_station_ecef_range(self) -> None:
        """東京駅のECEF座標が地球半径の妥当な範囲内にあること"""
        result = llh_to_ecef(LLH(35.6812, 139.7671, 0.0))
        radius = math.sqrt(result.x**2 + result.y**2 + result.z**2)
        # 地球半径: 6356752 ~ 6378137 m の範囲内
        assert WGS84_B <= radius <= WGS84_A + 1.0

    def test_negative_longitude(self) -> None:
        """負の経度 (西経) でもエラーなく変換できること"""
        result = llh_to_ecef(LLH(40.7128, -74.0060, 0.0))  # ニューヨーク
        assert result.x == pytest.approx(1334062.0, abs=500.0)


# ---------------------------------------------------------------------------
# 3. rotation_matrix の検証
# ---------------------------------------------------------------------------
class TestRotationMatrix:
    def test_orthogonality(self) -> None:
        """回転行列は直交行列 (R @ R^T = I) であること"""
        lat = math.radians(35.6812)
        lon = math.radians(139.7671)
        R = build_enu_rotation_matrix(lat, lon)
        I = R @ R.T
        assert I == pytest.approx(np.eye(3), abs=1e-12)

    def test_determinant(self) -> None:
        """行列式は +1 であること (回転行列の条件)"""
        lat = math.radians(35.6812)
        lon = math.radians(139.7671)
        R = build_enu_rotation_matrix(lat, lon)
        det = np.linalg.det(R)
        assert det == pytest.approx(1.0, abs=1e-12)


# ---------------------------------------------------------------------------
# 4. ECEF → ENU 変換 (ENUTransformer)
# ---------------------------------------------------------------------------
class TestENUTransformer:
    def test_origin_maps_to_zero(self, transformer_tokyo: ENUTransformer, tokyo_station: LLH) -> None:
        """
        原点（東京駅）自身をENU変換すると (0,0,0) になること
        """
        origin_ecef = llh_to_ecef(tokyo_station)
        enu = transformer_tokyo.ecef_to_enu(origin_ecef)
        np.testing.assert_allclose(enu, [0.0, 0.0, 0.0], atol=1e-5)

    def test_east_direction(self, transformer_tokyo: ENUTransformer, tokyo_station: LLH) -> None:
        """
        原点から真東100mの点をENU変換するとE≈100m, N≈0, U≈0 になること
        """
        # 真東: 経度を増やす
        cos_lat = math.cos(tokyo_station.lat_rad)
        delta_lon = 100.0 / (WGS84_A * cos_lat)  # ラジアン
        east_point = LLH(
            lat_deg=tokyo_station.lat_deg,
            lon_deg=tokyo_station.lon_deg + math.degrees(delta_lon),
            height_m=0.0,
        )
        ecef_east = llh_to_ecef(east_point)
        enu = transformer_tokyo.ecef_to_enu(ecef_east)
        # E ≈ 100m, N ≈ 0, U ≈ 0
        # 球面近似での delta_lon 計算と楕円体の実距離との差: ~0.11m 程度
        assert enu[0] == pytest.approx(100.0, abs=0.2)
        assert enu[1] == pytest.approx(0.0, abs=0.2)
        assert abs(enu[2]) < 0.5  # U成分は小さいこと

    def test_north_direction(self, transformer_tokyo: ENUTransformer, tokyo_station: LLH) -> None:
        """
        原点から真北100mの点をENU変換するとE≈0, N≈100m, U≈0 になること
        """
        delta_lat = 100.0 / 111_320.0  # 度
        north_point = LLH(
            lat_deg=tokyo_station.lat_deg + delta_lat,
            lon_deg=tokyo_station.lon_deg,
            height_m=0.0,
        )
        ecef_north = llh_to_ecef(north_point)
        enu = transformer_tokyo.ecef_to_enu(ecef_north)
        assert enu[0] == pytest.approx(0.0, abs=0.5)
        assert enu[1] == pytest.approx(100.0, abs=0.5)
        assert abs(enu[2]) < 0.5

    def test_up_direction(self, transformer_tokyo: ENUTransformer, tokyo_station: LLH) -> None:
        """
        原点から高度100m上の点をENU変換するとE≈0, N≈0, U≈100m になること
        """
        up_point = LLH(
            lat_deg=tokyo_station.lat_deg,
            lon_deg=tokyo_station.lon_deg,
            height_m=100.0,
        )
        ecef_up = llh_to_ecef(up_point)
        enu = transformer_tokyo.ecef_to_enu(ecef_up)
        assert abs(enu[0]) < 0.01
        assert abs(enu[1]) < 0.01
        assert enu[2] == pytest.approx(100.0, abs=0.01)

    def test_llh_to_enu_convenience(self, transformer_tokyo: ENUTransformer, tokyo_station: LLH) -> None:
        """llh_to_enu() の便利メソッドが ecef パスと同じ結果を返すこと"""
        test_llh = LLH(35.69, 139.77, 10.0)
        # 直接
        enu_direct = transformer_tokyo.llh_to_enu(test_llh)
        # 経由
        ecef = llh_to_ecef(test_llh)
        enu_via_ecef = transformer_tokyo.ecef_to_enu(ecef)
        np.testing.assert_allclose(enu_direct, enu_via_ecef, atol=1e-8)


# ---------------------------------------------------------------------------
# 5. 往復変換の精度
# ---------------------------------------------------------------------------
class TestRoundTrip:
    def test_llh_ecef_llh_roundtrip(self) -> None:
        """
        LLH → ECEF → LLH の往復変換で元の値が復元できること。
        緯度・経度は1e-8度以内、高度は1mm以内の精度。
        """
        test_points = [
            LLH(0.0, 0.0, 0.0),          # 赤道・本初子午線
            LLH(35.6812, 139.7671, 0.0),  # 東京
            LLH(40.7128, -74.0060, 10.0), # ニューヨーク
            LLH(-33.8688, 151.2093, 5.0), # シドニー
            LLH(89.9, 0.0, 0.0),          # 北極点近傍
            LLH(-89.9, 180.0, 0.0),       # 南極点近傍
        ]
        for original in test_points:
            ecef = llh_to_ecef(original)
            restored = ecef_to_llh(ecef)
            assert restored.lat_deg == pytest.approx(original.lat_deg, abs=1e-7), \
                f"緯度復元エラー at {original}"
            assert restored.lon_deg == pytest.approx(original.lon_deg, abs=1e-7), \
                f"経度復元エラー at {original}"
            assert restored.height_m == pytest.approx(original.height_m, abs=1e-3), \
                f"高度復元エラー at {original}"

    def test_ecef_enu_ecef_roundtrip(self, transformer_tokyo: ENUTransformer) -> None:
        """
        ENU → ECEF → ENU の往復変換誤差が1mm以内であること
        (ENUオフセットをECEFへ変換し、再びENUへ戻すと元の値になること)
        """
        rng = np.random.default_rng(42)
        enu_offsets = rng.uniform(-500.0, 500.0, (100, 3))  # ENU [m]

        # ENU → ECEF (バッチ)
        ecef_points = transformer_tokyo.batch_enu_to_ecef(enu_offsets)

        # ECEF → ENU (バッチ、逆変換)
        enu_restored = transformer_tokyo.batch_ecef_to_enu(ecef_points)

        # 元の ENU オフセットと一致するか
        np.testing.assert_allclose(enu_restored, enu_offsets, atol=1e-6)

    def test_enu_ecef_enu_roundtrip(self, transformer_tokyo: ENUTransformer) -> None:
        """ECEF → ENU → ECEF の往復変換誤差が1mm以内であること"""
        # 東京駅付近の既知 ECEF 複数点
        test_enu = np.array([
            [100.0, 0.0, 0.0],
            [0.0, 200.0, 0.0],
            [0.0, 0.0, 50.0],
            [-300.0, 400.0, 10.0],
        ], dtype=np.float64)
        # ENU → ECEF に変換
        ecef_points = transformer_tokyo.batch_enu_to_ecef(test_enu)
        # ECEF → ENU に戻す
        enu_restored = transformer_tokyo.batch_ecef_to_enu(ecef_points)
        # 元の ENU 値と一致するか
        np.testing.assert_allclose(enu_restored, test_enu, atol=1e-6)


# ---------------------------------------------------------------------------
# 6. バッチ変換の整合性
# ---------------------------------------------------------------------------
class TestBatchTransform:
    def test_batch_matches_single(self, transformer_tokyo: ENUTransformer) -> None:
        """
        バッチ変換結果が単点変換を繰り返した結果と一致すること
        """
        rng = np.random.default_rng(123)
        n = 50
        test_points_enu = rng.uniform(-1000.0, 1000.0, (n, 3))

        # バッチ変換 (ENU → ECEF → ENU)
        ecef_batch = transformer_tokyo.batch_enu_to_ecef(test_points_enu)
        enu_from_batch = transformer_tokyo.batch_ecef_to_enu(ecef_batch)

        # 単点変換
        enu_single = np.zeros((n, 3))
        for i, ecef_pt in enumerate(ecef_batch):
            enu_single[i] = transformer_tokyo.ecef_to_enu(ecef_pt)

        np.testing.assert_allclose(enu_from_batch, enu_single, atol=1e-8)

    def test_batch_shape_validation(self, transformer_tokyo: ENUTransformer) -> None:
        """不正な形状の入力でValueErrorが発生すること"""
        with pytest.raises(ValueError):
            transformer_tokyo.batch_ecef_to_enu(np.zeros((10,)))  # 1D は NG

        with pytest.raises(ValueError):
            transformer_tokyo.batch_ecef_to_enu(np.zeros((10, 4)))  # (N,4) は NG


# ---------------------------------------------------------------------------
# 7. approximate_aoi_bbox のテスト
# ---------------------------------------------------------------------------
class TestApproximateAOIBBox:
    def test_output_shape(self) -> None:
        """返り値が4要素のタプルであること"""
        result = approximate_aoi_bbox(35.6812, 139.7671, 500.0)
        assert len(result) == 4

    def test_bbox_ordering(self) -> None:
        """min_lat < max_lat かつ min_lon < max_lon であること"""
        min_lat, min_lon, max_lat, max_lon = approximate_aoi_bbox(35.0, 139.0, 1000.0)
        assert min_lat < max_lat
        assert min_lon < max_lon

    def test_center_inside_bbox(self) -> None:
        """中心座標がBBox内に含まれること"""
        lat, lon = 35.6812, 139.7671
        min_lat, min_lon, max_lat, max_lon = approximate_aoi_bbox(lat, lon, 500.0)
        assert min_lat < lat < max_lat
        assert min_lon < lon < max_lon

    def test_radius_approx_size(self) -> None:
        """半径500mに対するBBoxの半辺が約500m相当であること (±20%誤差許容)"""
        lat, lon = 35.0, 135.0
        radius_m = 500.0
        min_lat, min_lon, max_lat, max_lon = approximate_aoi_bbox(lat, lon, radius_m)

        # 緯度方向の半辺をメートルに換算
        half_height_m = (max_lat - lat) * 111_320.0
        assert half_height_m == pytest.approx(radius_m, rel=0.2)

        # 経度方向の半辺をメートルに換算
        cos_lat = math.cos(math.radians(lat))
        half_width_m = (max_lon - lon) * 111_320.0 * cos_lat
        assert half_width_m == pytest.approx(radius_m, rel=0.2)

    def test_zero_radius(self) -> None:
        """半径0mではmin==maxになること"""
        min_lat, min_lon, max_lat, max_lon = approximate_aoi_bbox(35.0, 135.0, 0.0)
        assert min_lat == pytest.approx(max_lat, abs=1e-12)
        assert min_lon == pytest.approx(max_lon, abs=1e-12)


# ---------------------------------------------------------------------------
# 8. エッジケース・例外処理
# ---------------------------------------------------------------------------
class TestEdgeCases:
    def test_ecef_point_as_array(self) -> None:
        """ECEFPoint.as_array() が正しい numpy 配列を返すこと"""
        p = ECEFPoint(1.0, 2.0, 3.0)
        arr = p.as_array()
        assert arr.dtype == np.float64
        np.testing.assert_array_equal(arr, [1.0, 2.0, 3.0])

    def test_ecef_point_from_array(self) -> None:
        """ECEFPoint.from_array() が正しく逆変換されること"""
        arr = np.array([1.0, 2.0, 3.0])
        p = ECEFPoint.from_array(arr)
        assert p.x == 1.0
        assert p.y == 2.0
        assert p.z == 3.0

    def test_transformer_repr(self, transformer_tokyo: ENUTransformer) -> None:
        """__repr__ がエラーなく文字列を返すこと"""
        s = repr(transformer_tokyo)
        assert "ENUTransformer" in s
        assert "35.6812" in s

    def test_transformer_origin_info(self, transformer_tokyo: ENUTransformer) -> None:
        """origin_info() がエラーなく文字列を返すこと"""
        info = transformer_tokyo.origin_info()
        assert "ENU原点" in info
        assert "ECEF" in info

    def test_different_origins_give_different_results(self) -> None:
        """異なる原点では異なるENU座標になること"""
        point_llh = LLH(35.70, 139.77, 0.0)
        ecef = llh_to_ecef(point_llh)

        t1 = ENUTransformer(LLH(35.68, 139.76, 0.0))
        t2 = ENUTransformer(LLH(35.70, 139.80, 0.0))

        enu1 = t1.ecef_to_enu(ecef)
        enu2 = t2.ecef_to_enu(ecef)

        assert not np.allclose(enu1, enu2)
