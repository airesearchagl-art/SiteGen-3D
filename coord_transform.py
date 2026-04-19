"""
coord_transform.py
==================
WGS84楕円体を用いた厳密な測地座標変換エンジン。

変換フロー:
    LLH (緯度・経度・高度)
        ↕
    ECEF (地球中心地球固定座標)
        ↕
    ENU (東-北-上 局所直交座標系、メートル単位)

建築設計用途: 指定した緯度経度高度を原点(0,0,0)とする
メートル単位の直交座標系を生成する。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Union

import numpy as np
import numpy.typing as npt

# ---------------------------------------------------------------------------
# WGS84 定数
# ---------------------------------------------------------------------------
WGS84_A: float = 6_378_137.0          # 長半径 [m]
WGS84_F: float = 1.0 / 298.257223563  # 扁平率
WGS84_B: float = WGS84_A * (1.0 - WGS84_F)          # 短半径 [m]
WGS84_E2: float = 1.0 - (WGS84_B / WGS84_A) ** 2   # 第一離心率の二乗
WGS84_EP2: float = (WGS84_A / WGS84_B) ** 2 - 1.0  # 第二離心率の二乗

# ---------------------------------------------------------------------------
# 型エイリアス
# ---------------------------------------------------------------------------
Vector3 = npt.NDArray[np.float64]   # shape (3,)
Matrix3 = npt.NDArray[np.float64]   # shape (3, 3)


# ---------------------------------------------------------------------------
# データクラス
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LLH:
    """測地座標 (Latitude/Longitude/Height)"""
    lat_deg: float  # 緯度 [度]
    lon_deg: float  # 経度 [度]
    height_m: float = 0.0  # 楕円体高 [m]

    @property
    def lat_rad(self) -> float:
        return math.radians(self.lat_deg)

    @property
    def lon_rad(self) -> float:
        return math.radians(self.lon_deg)


@dataclass
class ECEFPoint:
    """ECEF座標 (Earth-Centered, Earth-Fixed)"""
    x: float  # [m]
    y: float  # [m]
    z: float  # [m]

    def as_array(self) -> Vector3:
        return np.array([self.x, self.y, self.z], dtype=np.float64)

    @classmethod
    def from_array(cls, arr: Vector3) -> "ECEFPoint":
        return cls(float(arr[0]), float(arr[1]), float(arr[2]))


@dataclass
class ENUPoint:
    """ENU座標 (East-North-Up)、プロジェクト原点基準 [m]"""
    east: float   # 東方向 [m]
    north: float  # 北方向 [m]
    up: float     # 上方向 [m]

    def as_array(self) -> Vector3:
        return np.array([self.east, self.north, self.up], dtype=np.float64)


# ---------------------------------------------------------------------------
# 基本変換関数
# ---------------------------------------------------------------------------
def llh_to_ecef(llh: LLH) -> ECEFPoint:
    """
    測地座標 (LLH) → ECEF座標

    WGS84楕円体上の卯酉線曲率半径Nを用いた厳密な計算。

    Args:
        llh: 緯度・経度・高度 (度単位)

    Returns:
        ECEF座標 [m]
    """
    phi = llh.lat_rad
    lam = llh.lon_rad
    h = llh.height_m

    sin_phi = math.sin(phi)
    cos_phi = math.cos(phi)
    sin_lam = math.sin(lam)
    cos_lam = math.cos(lam)

    # 卯酉線曲率半径 N
    N = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_phi ** 2)

    x = (N + h) * cos_phi * cos_lam
    y = (N + h) * cos_phi * sin_lam
    z = (N * (1.0 - WGS84_E2) + h) * sin_phi

    return ECEFPoint(x, y, z)


def build_enu_rotation_matrix(lat_rad: float, lon_rad: float) -> Matrix3:
    """
    ECEF → ENU への回転行列を生成する。

    ENU = R @ (P_ecef - P0_ecef) という形で使用する。

    行列定義 (Wikipedia: Local tangent plane coordinates):
        [ -sinλ        cosλ        0    ]
        [ -sinφ cosλ  -sinφ sinλ   cosφ ]
        [  cosφ cosλ   cosφ sinλ   sinφ ]

    Args:
        lat_rad: 原点の測地緯度 [rad]
        lon_rad: 原点の経度 [rad]

    Returns:
        3x3 回転行列 (dtype=float64)
    """
    sin_lat = math.sin(lat_rad)
    cos_lat = math.cos(lat_rad)
    sin_lon = math.sin(lon_rad)
    cos_lon = math.cos(lon_rad)

    R = np.array([
        [-sin_lon,              cos_lon,              0.0     ],
        [-sin_lat * cos_lon,   -sin_lat * sin_lon,    cos_lat ],
        [ cos_lat * cos_lon,    cos_lat * sin_lon,    sin_lat ],
    ], dtype=np.float64)

    return R


def ecef_to_enu_raw(
    point_ecef: Vector3,
    origin_ecef: Vector3,
    rotation_matrix: Matrix3,
) -> Vector3:
    """
    ECEF座標ベクトル → ENU座標ベクトル (ローレベル)

    Args:
        point_ecef:      変換対象点のECEF座標 shape(3,) [m]
        origin_ecef:     ENU原点のECEF座標 shape(3,) [m]
        rotation_matrix: build_enu_rotation_matrix() で生成した回転行列

    Returns:
        ENU座標 shape(3,) [m]
    """
    delta = point_ecef - origin_ecef
    return rotation_matrix @ delta


def ecef_batch_to_enu(
    points_ecef: npt.NDArray[np.float64],  # shape (N, 3)
    origin_ecef: Vector3,
    rotation_matrix: Matrix3,
) -> npt.NDArray[np.float64]:              # shape (N, 3)
    """
    ECEF座標の配列を一括でENUへ変換する (vectorized)。

    Args:
        points_ecef:     N点のECEF座標 shape(N, 3) [m]
        origin_ecef:     ENU原点のECEF座標 shape(3,) [m]
        rotation_matrix: 回転行列 shape(3, 3)

    Returns:
        ENU座標配列 shape(N, 3) [m]
    """
    delta = points_ecef - origin_ecef[np.newaxis, :]  # shape (N, 3)
    # (3, 3) @ (3, N) → (3, N) → transpose → (N, 3)
    return (rotation_matrix @ delta.T).T


def enu_to_ecef_raw(
    point_enu: Vector3,
    origin_ecef: Vector3,
    rotation_matrix: Matrix3,
) -> Vector3:
    """
    ENU座標 → ECEF座標 (逆変換)

    回転行列は直交行列なので逆行列 = 転置行列。

    Args:
        point_enu:       ENU座標 shape(3,) [m]
        origin_ecef:     ENU原点のECEF座標 shape(3,) [m]
        rotation_matrix: build_enu_rotation_matrix() で生成した回転行列

    Returns:
        ECEF座標 shape(3,) [m]
    """
    return rotation_matrix.T @ point_enu + origin_ecef


def ecef_to_llh(ecef: ECEFPoint, max_iter: int = 10, tol: float = 1e-10) -> LLH:
    """
    ECEF座標 → 測地座標 (Bowring法 / 反復計算)

    Args:
        ecef:     ECEF座標 [m]
        max_iter: 反復の最大回数
        tol:      収束判定 [m]

    Returns:
        測地座標 (度単位)
    """
    x, y, z = ecef.x, ecef.y, ecef.z
    lam = math.atan2(y, x)
    p = math.sqrt(x ** 2 + y ** 2)

    # 初期値 (球面近似)
    phi = math.atan2(z, p * (1.0 - WGS84_E2))
    h_prev = 0.0

    for _ in range(max_iter):
        sin_phi = math.sin(phi)
        N = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_phi ** 2)
        h = p / (math.cos(phi) + 1e-300) - N  # ゼロ除算防止
        phi_new = math.atan2(z + WGS84_E2 * N * sin_phi, p)

        if abs(h - h_prev) < tol and abs(phi_new - phi) < tol / WGS84_A:
            phi = phi_new
            break
        phi = phi_new
        h_prev = h

    return LLH(
        lat_deg=math.degrees(phi),
        lon_deg=math.degrees(lam),
        height_m=h,
    )


# ---------------------------------------------------------------------------
# ENUTransformer クラス (メインAPI)
# ---------------------------------------------------------------------------
class ENUTransformer:
    """
    プロジェクト原点を固定した ECEF ↔ ENU 変換器。

    建築設計用途で「特定の敷地を原点(0,0,0)」とする
    メートル単位の直交座標系を提供する。

    使用例::

        from coord_transform import ENUTransformer, LLH

        # 東京駅を原点に設定
        origin = LLH(lat_deg=35.6812, lon_deg=139.7671, height_m=0.0)
        transformer = ENUTransformer(origin)

        # ECEF → ENU (単点)
        ecef_vec = np.array([3954482.6, 3354609.3, 3700513.8])
        enu = transformer.ecef_to_enu(ecef_vec)
        print(f"E={enu[0]:.3f} N={enu[1]:.3f} U={enu[2]:.3f} [m]")

        # ENU → ECEF (逆変換)
        ecef_restored = transformer.enu_to_ecef(enu)

        # 大量点の一括変換 (shape: N×3)
        pts_ecef = np.random.rand(10000, 3) * 1e6
        pts_enu  = transformer.batch_ecef_to_enu(pts_ecef)
    """

    def __init__(self, origin: LLH) -> None:
        """
        Args:
            origin: ENU座標系の原点 (緯度・経度・高度)
        """
        self.origin: LLH = origin
        self.origin_ecef: ECEFPoint = llh_to_ecef(origin)
        self._origin_vec: Vector3 = self.origin_ecef.as_array()
        self._R: Matrix3 = build_enu_rotation_matrix(
            origin.lat_rad, origin.lon_rad
        )
        self._R_inv: Matrix3 = self._R.T  # 直交行列: 逆行列 = 転置

    # ---- 単点変換 ----------------------------------------------------

    def ecef_to_enu(self, ecef_xyz: Union[Vector3, ECEFPoint]) -> Vector3:
        """
        ECEF → ENU (単点)

        Args:
            ecef_xyz: ECEF座標 (shape(3,) Arrayまたは ECEFPoint)

        Returns:
            ENU座標 [m] shape(3,)  [East, North, Up]
        """
        vec = ecef_xyz.as_array() if isinstance(ecef_xyz, ECEFPoint) else np.asarray(ecef_xyz, dtype=np.float64)
        return ecef_to_enu_raw(vec, self._origin_vec, self._R)

    def enu_to_ecef(self, enu_xyz: Union[Vector3, ENUPoint]) -> Vector3:
        """
        ENU → ECEF (単点・逆変換)

        Args:
            enu_xyz: ENU座標 (shape(3,) Arrayまたは ENUPoint)

        Returns:
            ECEF座標 [m] shape(3,)
        """
        vec = enu_xyz.as_array() if isinstance(enu_xyz, ENUPoint) else np.asarray(enu_xyz, dtype=np.float64)
        return enu_to_ecef_raw(vec, self._origin_vec, self._R)

    def llh_to_enu(self, llh: LLH) -> Vector3:
        """
        LLH → ENU (測地座標を直接ENUへ変換する便利メソッド)

        Args:
            llh: 変換対象の測地座標

        Returns:
            ENU座標 [m] shape(3,)
        """
        ecef = llh_to_ecef(llh)
        return self.ecef_to_enu(ecef)

    def enu_to_llh(self, enu_xyz: Union[Vector3, ENUPoint]) -> LLH:
        """
        ENU → LLH (逆変換チェーン)
        """
        ecef_vec = self.enu_to_ecef(enu_xyz)
        return ecef_to_llh(ECEFPoint.from_array(ecef_vec))

    # ---- バッチ変換 --------------------------------------------------

    def batch_ecef_to_enu(
        self,
        points: npt.NDArray[np.float64],  # shape (N, 3)
    ) -> npt.NDArray[np.float64]:          # shape (N, 3)
        """
        ECEF → ENU の一括変換 (高速vectorized処理)

        GLBメッシュの全頂点を一度に変換する際に使用する。

        Args:
            points: ECEF座標配列 shape(N, 3) [m]

        Returns:
            ENU座標配列 shape(N, 3) [m] 列順=[East, North, Up]
        """
        pts = np.asarray(points, dtype=np.float64)
        if pts.ndim != 2 or pts.shape[1] != 3:
            raise ValueError(f"入力は shape(N, 3) の配列が必要です。got: {pts.shape}")
        return ecef_batch_to_enu(pts, self._origin_vec, self._R)

    def batch_enu_to_ecef(
        self,
        points: npt.NDArray[np.float64],  # shape (N, 3)
    ) -> npt.NDArray[np.float64]:          # shape (N, 3)
        """
        ENU → ECEF の一括変換 (逆変換)

        ENU = R @ (ECEF - origin)  の逆変換:
        ECEF = R^T @ ENU + origin
        """
        pts = np.asarray(points, dtype=np.float64)
        if pts.ndim != 2 or pts.shape[1] != 3:
            raise ValueError(f"入力は shape(N, 3) の配列が必要です。got: {pts.shape}")
        # R^T @ ENU + origin: shape(3,3) @ shape(3,N) → shape(3,N) → shape(N,3) + origin
        return (self._R_inv @ pts.T).T + self._origin_vec[np.newaxis, :]

    # ---- ユーティリティ ---------------------------------------------

    def origin_info(self) -> str:
        """原点情報の文字列表現"""
        o = self.origin
        oe = self.origin_ecef
        return (
            f"ENU原点: lat={o.lat_deg:.6f}°, lon={o.lon_deg:.6f}°, h={o.height_m:.2f}m\n"
            f"  ECEF: X={oe.x:.3f}, Y={oe.y:.3f}, Z={oe.z:.3f} [m]"
        )

    def __repr__(self) -> str:
        return (
            f"ENUTransformer(lat={self.origin.lat_deg}, "
            f"lon={self.origin.lon_deg}, h={self.origin.height_m})"
        )


# ---------------------------------------------------------------------------
# ユーティリティ関数
# ---------------------------------------------------------------------------
def approximate_aoi_bbox(
    center_lat_deg: float,
    center_lon_deg: float,
    radius_m: float,
) -> tuple[float, float, float, float]:
    """
    中心点と半径からAOI (Area of Interest) の矩形近似を計算する。

    球面地球近似 (局所的な使用に十分な精度)。

    Args:
        center_lat_deg: 中心緯度 [度]
        center_lon_deg: 中心経度 [度]
        radius_m:       半径 [m]

    Returns:
        (min_lat, min_lon, max_lat, max_lon) [度]
    """
    # 纬度方向: 1度 ≈ 111,320 m (ほぼ一定)
    delta_lat = radius_m / 111_320.0

    # 経度方向: 緯度によって変化
    cos_lat = math.cos(math.radians(center_lat_deg))
    delta_lon = radius_m / (111_320.0 * cos_lat + 1e-10)

    return (
        center_lat_deg - delta_lat,
        center_lon_deg - delta_lon,
        center_lat_deg + delta_lat,
        center_lon_deg + delta_lon,
    )
