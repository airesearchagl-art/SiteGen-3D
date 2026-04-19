"""
main.py
=======
Google 3D Tiles → ENU 変換ツール エントリーポイント。

課金安全装置:
  - --max-tiles: 課金上限となるタイル取得数の天井 (デフォルト50)
  - --dry-run  : タイル数カウントのみ実行し、実際のダウンロードは行わない
  - 対話確認  : --dry-run なしでも取得前に確認プロンプトを表示

使用例:
    # ドライラン (課金なし・タイル数確認のみ)
    python main.py --lat 35.6812 --lon 139.7671 --dry-run

    # 実際の取得 (上限20タイルで確認プロンプト付き)
    python main.py --lat 35.6812 --lon 139.7671 --radius 500 --max-tiles 20 \\
                   --api-key YOUR_KEY --output ./output
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Optional

# dotenv が存在する場合のみロード (必須ではない)
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


# ---------------------------------------------------------------------------
# 定数
# ---------------------------------------------------------------------------
DEFAULT_RADIUS_M: float = 500.0
DEFAULT_MAX_TILES: int = 50
DEFAULT_OUTPUT_DIR: str = "./output"
GOOGLE_3D_TILES_ROOT: str = "https://tile.googleapis.com/v1/3dtiles/root.json"


# ---------------------------------------------------------------------------
# CLI 引数定義
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    """CLI引数パーサーを構築する"""
    parser = argparse.ArgumentParser(
        prog="sitegen3d",
        description=(
            "Google Photorealistic 3D Tiles を取得し、"
            "指定した緯度経度を原点とするENU座標に変換してglTFで保存するツール。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使用例:
  # ドライラン (課金なし・タイル数確認のみ)
  python main.py --lat 35.6812 --lon 139.7671 --dry-run

  # 東京駅周辺500mを取得 (上限20タイル)
  python main.py --lat 35.6812 --lon 139.7671 --radius 500 --max-tiles 20 --api-key YOUR_KEY

  # 環境変数からAPIキーを読み込み
  set GOOGLE_MAPS_API_KEY=YOUR_KEY
  python main.py --lat 35.6812 --lon 139.7671 --dry-run
""",
    )

    # --- 必須: 中心座標 ---
    coord_group = parser.add_argument_group("📍 中心座標 (必須)")
    coord_group.add_argument(
        "--lat",
        type=float,
        required=True,
        metavar="度",
        help="中心緯度 [度] 例: 35.6812",
    )
    coord_group.add_argument(
        "--lon",
        type=float,
        required=True,
        metavar="度",
        help="中心経度 [度] 例: 139.7671",
    )

    # --- オプション: 取得範囲 ---
    range_group = parser.add_argument_group("📐 取得範囲")
    range_group.add_argument(
        "--radius",
        type=float,
        default=DEFAULT_RADIUS_M,
        metavar="メートル",
        help=f"取得半径 [m] (デフォルト: {DEFAULT_RADIUS_M})",
    )
    range_group.add_argument(
        "--height-origin",
        type=float,
        default=0.0,
        metavar="メートル",
        help="ENU原点の楕円体高 [m] (デフォルト: 0.0)",
    )

    # --- 課金安全装置 ---
    safety_group = parser.add_argument_group("🔒 課金安全装置")
    safety_group.add_argument(
        "--max-tiles",
        type=int,
        default=DEFAULT_MAX_TILES,
        metavar="枚",
        help=(
            f"取得する最大タイル枚数 (デフォルト: {DEFAULT_MAX_TILES}。"
            "超過する場合はエラー終了)"
        ),
    )
    safety_group.add_argument(
        "--dry-run",
        action="store_true",
        help="タイル数カウントのみ実行し、実際のダウンロードは行わない (無料)",
    )
    safety_group.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="取得前の確認プロンプトをスキップする",
    )

    # --- API認証 ---
    auth_group = parser.add_argument_group("🔑 API認証")
    auth_group.add_argument(
        "--api-key",
        type=str,
        default=None,
        metavar="KEY",
        help="Google Maps Platform APIキー (未指定時は環境変数 GOOGLE_MAPS_API_KEY を使用)",
    )

    # --- 出力設定 ---
    output_group = parser.add_argument_group("💾 出力設定")
    output_group.add_argument(
        "--output",
        type=Path,
        default=Path(DEFAULT_OUTPUT_DIR),
        metavar="ディレクトリ",
        help=f"出力ディレクトリ (デフォルト: {DEFAULT_OUTPUT_DIR})",
    )
    output_group.add_argument(
        "--merge",
        action="store_true",
        help="全タイルを単一の GLB ファイルに統合して出力する",
    )

    # --- LOD・品質設定 ---
    lod_group = parser.add_argument_group("🎚️  LOD・品質設定")
    lod_group.add_argument(
        "--max-lod",
        type=int,
        default=6,
        metavar="深さ",
        help=(
            "タイルツリーの最大探索深さ (デフォルト: 6)。"
            "大きいほど高精度・高コスト。建築用途: 5〜7 が目安"
        ),
    )
    lod_group.add_argument(
        "--decimate-angle",
        type=float,
        default=5.0,
        metavar="度",
        help=(
            "Planar間引きの法線角度閾値 [度] (デフォルト: 5.0)。"
            "0 で間引き無効。建築地盤用途: 2〜8 が目安"
        ),
    )

    return parser


# ---------------------------------------------------------------------------
# 課金安全装置ロジック
# ---------------------------------------------------------------------------
def resolve_api_key(cli_key: Optional[str]) -> Optional[str]:
    """
    APIキーをCLI引数 → 環境変数の優先順で解決する。

    Args:
        cli_key: --api-key で指定された値 (None の場合は環境変数を参照)

    Returns:
        APIキー文字列。取得できない場合は None
    """
    if cli_key:
        return cli_key
    env_key = os.environ.get("GOOGLE_MAPS_API_KEY")
    return env_key if env_key else None


def validate_args(args: argparse.Namespace) -> list[str]:
    """
    引数の妥当性チェックを行い、エラーメッセージのリストを返す。

    Args:
        args: パース済み引数

    Returns:
        エラーメッセージのリスト (空リストなら問題なし)
    """
    errors: list[str] = []

    if not (-90.0 <= args.lat <= 90.0):
        errors.append(f"緯度 (--lat) は -90〜90 の範囲で指定してください。指定値: {args.lat}")

    if not (-180.0 <= args.lon <= 180.0):
        errors.append(f"経度 (--lon) は -180〜180 の範囲で指定してください。指定値: {args.lon}")

    if args.radius <= 0:
        errors.append(f"半径 (--radius) は正の値を指定してください。指定値: {args.radius}")

    if args.max_tiles <= 0:
        errors.append(f"最大タイル数 (--max-tiles) は1以上を指定してください。指定値: {args.max_tiles}")

    return errors


def print_banner() -> None:
    """起動バナーを表示する"""
    print(
        "\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "   SiteGen 3D  ─  Google 3D Tiles → ENU 変換ツール\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    )


def print_config_summary(args: argparse.Namespace, api_key: Optional[str]) -> None:
    """
    実行設定のサマリーを表示する。

    Args:
        args:    パース済み引数
        api_key: 解決済みAPIキー (None の場合は未設定)
    """
    key_status = (
        f"{'*' * 8}{api_key[-4:]}" if api_key else "❌ 未設定 (dry-run以外では必須)"
    )
    mode_label = "🔍 DRY-RUN (ダウンロードなし)" if args.dry_run else "🌐 通常実行 (課金発生)"

    print(f"  モード       : {mode_label}")
    print(f"  中心座標     : 緯度 {args.lat:.6f}°, 経度 {args.lon:.6f}°")
    print(f"  取得半径     : {args.radius:.0f} m")
    print(f"  ENU原点高度  : {args.height_origin:.2f} m (楕円体高)")
    print(f"  最大タイル数 : {args.max_tiles} 枚")
    print(f"  出力先       : {args.output.resolve()}")
    print(f"  APIキー      : {key_status}")
    if args.merge:
        print("  出力形式     : 単一GLB統合 (--merge)")
    print()


def confirm_download(tile_count: int, max_tiles: int, yes: bool) -> bool:
    """
    ダウンロード実行前のユーザー確認を行う (課金安全装置コア)。

    Args:
        tile_count: 取得予定のタイル数
        max_tiles:  設定された上限
        yes:        True なら確認をスキップ

    Returns:
        True: 実行許可 / False: キャンセル
    """
    print(f"┌─────────────────────────────────────────────┐")
    print(f"│  📊 取得予定タイル数: {tile_count:>4} 枚               │")
    print(f"│  🔒 設定上限タイル数: {max_tiles:>4} 枚               │")
    print(f"└─────────────────────────────────────────────┘")

    # 上限チェック
    if tile_count > max_tiles:
        print(
            f"\n⛔ エラー: 取得予定タイル数 ({tile_count}) が上限 ({max_tiles}) を超えています。\n"
            f"  --max-tiles を増やすか、--radius を小さくしてください。",
            file=sys.stderr,
        )
        return False

    if yes:
        print(f"✅ {tile_count} 枚のタイルをダウンロードします (--yes フラグにより自動承認)。")
        return True

    # 対話確認
    print(f"\n  ⚠️  {tile_count} 枚のタイルをダウンロードします。")
    print("  Google Maps Platform API の課金が発生します。")
    print("  続行しますか? [y/N]: ", end="", flush=True)

    try:
        user_input = input().strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("\nキャンセルしました。")
        return False

    if user_input in ("y", "yes"):
        return True

    print("キャンセルしました。")
    return False


# ---------------------------------------------------------------------------
# メイン処理
# ---------------------------------------------------------------------------
def main(argv: Optional[list[str]] = None) -> int:
    """
    エントリーポイント。

    フロー:
        1. CLI 引数パース・バリデーション
        2. ENU 変換器初期化
        3. TileFetcher で AOI 内タイル数をカウント (JSON走査のみ・課金なし)
        4. dry-run ならここで終了
        5. ユーザー確認 (--yes で省略可)
        6. GLB 一括ダウンロード
        7. ENU 変換・最適化 (--merge で単一 GLB 統合)

    Returns:
        終了コード (0: 成功, 1: エラー)
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    print_banner()

    # --- 引数バリデーション ---
    errors = validate_args(args)
    if errors:
        for e in errors:
            print(f"❌ {e}", file=sys.stderr)
        return 1

    # --- APIキー解決 ---
    api_key = resolve_api_key(args.api_key)

    # dry-run 以外は APIキーが必須
    if not args.dry_run and api_key is None:
        print(
            "❌ APIキーが設定されていません。\n"
            "  --api-key フラグか 環境変数 GOOGLE_MAPS_API_KEY を設定してください。\n"
            "  (タイル数確認のみなら --dry-run を使用してください)",
            file=sys.stderr,
        )
        return 1

    # dry-run でも APIキーは必要 (root.json の JSON 走査に使う)
    if args.dry_run and api_key is None:
        print(
            "❌ --dry-run でも APIキーが必要です (タイルツリーの JSON 走査に使用)。\n"
            "  --api-key または 環境変数 GOOGLE_MAPS_API_KEY を設定してください。",
            file=sys.stderr,
        )
        return 1

    # --- 設定サマリー表示 ---
    print_config_summary(args, api_key)

    # --- ENU 変換器の初期化 ---
    from coord_transform import ENUTransformer, LLH
    origin = LLH(
        lat_deg=args.lat,
        lon_deg=args.lon,
        height_m=args.height_origin,
    )
    transformer = ENUTransformer(origin)
    print(transformer.origin_info())
    print()

    # --- TileFetcher 初期化 ---
    from tile_fetcher import TileFetcher
    fetcher = TileFetcher(
        api_key=api_key,
        max_tiles=args.max_tiles,
        max_lod=args.max_lod,
    )

    # --- タイル数カウント (課金なし: JSON 走査のみ) ---
    try:
        tile_count = fetcher.count_tiles(
            lat=args.lat,
            lon=args.lon,
            radius_m=args.radius,
        )
    except Exception as exc:
        print(f"❌ タイル数カウント中にエラーが発生しました: {exc}", file=sys.stderr)
        return 1

    # --- dry-run 終了 ---
    if args.dry_run:
        print()
        print(f"✅ DRY-RUN 完了")
        print(f"   取得予定タイル数 : {tile_count} 枚")
        print(f"   LOD上限          : {args.max_lod}")
        print(f"   タイル上限       : {args.max_tiles} 枚")
        print(f"   実際に取得するには --dry-run を外して実行してください。")
        return 0

    # --- 課金確認 ---
    if not confirm_download(tile_count, args.max_tiles, args.yes):
        return 0

    # --- 出力ディレクトリ作成 ---
    glb_dir = args.output / "tiles"
    glb_dir.mkdir(parents=True, exist_ok=True)

    # --- GLB ダウンロード ---
    try:
        downloaded = fetcher.download(
            lat=args.lat,
            lon=args.lon,
            radius_m=args.radius,
            output_dir=glb_dir,
        )
    except Exception as exc:
        print(f"❌ ダウンロード中にエラーが発生しました: {exc}", file=sys.stderr)
        return 1

    if not downloaded:
        print("⚠️  ダウンロードされたタイルがありません。処理を終了します。")
        return 0

    print(f"\n📦 {len(downloaded)} タイルのダウンロードが完了しました。")
    print()

    # --- ENU 変換 & 最適化 ---
    from glb_processor import GLBProcessor, ProcessorConfig
    decimate_on = args.decimate_angle > 0.0
    cfg = ProcessorConfig(
        decimate=decimate_on,
        decimate_angle_deg=args.decimate_angle,
        z_offset_m=origin.height_m,
    )
    processor = GLBProcessor(transformer=transformer, config=cfg)

    if args.merge:
        # --- 統合モード: 全タイルを1ファイルに結合 ---
        merged_path = args.output / "scene_enu.glb"
        try:
            processor.merge_and_export(
                glb_paths=downloaded,
                output_path=merged_path,
            )
            print(f"\n🎉 完了: {merged_path}")
        except Exception as exc:
            print(f"❌ GLBマージ中にエラーが発生しました: {exc}", file=sys.stderr)
            return 1
    else:
        # --- 個別モード: タイルごとに ENU 変換して保存 ---
        enu_dir = args.output / "enu"
        enu_dir.mkdir(exist_ok=True)
        saved: list[Path] = []
        for glb_path in downloaded:
            out = enu_dir / glb_path.name.replace(".glb", "_enu.glb")
            try:
                processor.process_file(glb_path, out)
                saved.append(out)
            except Exception as exc:
                print(f"  ⚠️  {glb_path.name} 変換エラー: {exc}")

        print(f"\n🎉 完了: {len(saved)} ファイルを {enu_dir} に保存しました。")

    return 0


if __name__ == "__main__":
    sys.exit(main())
