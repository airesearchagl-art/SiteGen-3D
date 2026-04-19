# SiteGen 3D

**Google Photorealistic 3D Tiles → 建築用 ENU 座標変換ツール**

Google Maps Tile API から指定した緯度経度を中心とする半径 N メートルの 3D タイルを取得し、建築設計で使用するメートル単位の直交座標系 (ENU) へ変換して glTF 2.0 形式で保存する Python ツールです。

---

## 機能

| 機能 | 詳細 |
|------|------|
| **座標変換** | WGS84 厳密計算による ECEF → ENU 変換 (精度 < 1μm) |
| **課金安全装置** | `--dry-run` でタイル数確認のみ (課金なし)、`--max-tiles` で上限制御 |
| **LOD制御** | `--max-lod` でタイルツリー探索深さを制御 (建築用: 5〜7 推奨) |
| **GLB最適化** | Planar間引き・重複頂点削除・マテリアル統合で SketchUp に持ち込みやすい形式に変換 |
| **進捗表示** | tqdm でダウンロード・変換進捗をリアルタイム表示 |

---

## 座標系

```
出力 GLB の座標単位: メートル [m]
(0, 0, 0) = 指定した緯度経度・楕円体高の地点
X = East (東)
Y = North (北)
Z = Up (上)
```

---

## セットアップ

### 1. 依存パッケージのインストール

```bash
pip install -r requirements.txt
```

### 2. Google Maps Platform API キーの設定

[Google Cloud Console](https://console.cloud.google.com/) で **Map Tiles API** を有効化し、APIキーを発行してください。

```bash
# 環境変数で設定 (推奨)
set GOOGLE_MAPS_API_KEY=your_api_key_here  # Windows
export GOOGLE_MAPS_API_KEY=your_api_key_here  # Linux/Mac

# または .env ファイルを作成
cp .env.example .env
# .env を編集して APIキーを記入
```

---

## 使い方

### ドライラン (課金なし・タイル数確認のみ)

```bash
python main.py --lat 35.6812 --lon 139.7671 --radius 500 \
               --max-lod 6 --dry-run --api-key YOUR_KEY
```

### 実際の取得・変換

```bash
# 東京駅周辺500m、個別 GLB として保存
python main.py --lat 35.6812 --lon 139.7671 --radius 500 \
               --max-tiles 30 --max-lod 6 \
               --api-key YOUR_KEY --output ./output

# 単一 GLB に統合して出力 (SketchUp 推奨)
python main.py --lat 35.6812 --lon 139.7671 --radius 500 \
               --max-tiles 30 --max-lod 6 \
               --merge --api-key YOUR_KEY --output ./output
```

### 全オプション

```
📍 中心座標 (必須):
  --lat 度           中心緯度 [度]
  --lon 度           中心経度 [度]

📐 取得範囲:
  --radius メートル  取得半径 [m] (デフォルト: 500)
  --height-origin m  ENU原点の楕円体高 [m] (デフォルト: 0.0)

🔒 課金安全装置:
  --max-tiles 枚     最大タイル取得数 (デフォルト: 50)
  --dry-run          タイル数カウントのみ (課金なし)
  --yes, -y          確認プロンプトをスキップ

🔑 API認証:
  --api-key KEY      Google Maps Platform APIキー

💾 出力設定:
  --output DIR       出力ディレクトリ (デフォルト: ./output)
  --merge            全タイルを単一 GLB に統合

🎚️ LOD・品質設定:
  --max-lod 深さ     タイルツリーの最大探索深さ (デフォルト: 6)
  --decimate-angle 度 Planar間引きの角度閾値 (デフォルト: 5.0、0で無効)
```

---

## 出力ファイル構成

```
output/
├── tiles/            # ダウンロードした生 GLB タイル
│   ├── tile_0000_lod5.glb
│   ├── tile_0001_lod5.glb
│   └── ...
├── enu/              # ENU変換・最適化済み個別 GLB (--merge なし時)
│   ├── tile_0000_lod5_enu.glb
│   └── ...
└── scene_enu.glb     # 統合 GLB (--merge 時)
```

---

## モジュール構成

```
SiteGen 3D/
├── main.py              エントリーポイント (CLI・課金安全装置)
├── coord_transform.py   座標変換エンジン (LLH / ECEF / ENU)
├── tile_fetcher.py      タイル取得 (BFS走査・AOIフィルタ・非同期DL)
├── glb_processor.py     GLB最適化 (ENU変換・間引き・マージ)
├── tests/
│   └── test_coord_transform.py  ユニットテスト (33ケース)
├── requirements.txt
└── pyproject.toml
```

---

## テスト実行

APIキーなしで全テスト通過可能です。

```bash
python -m pytest tests/ -v
```

---

## 座標変換の精度

| 変換 | 精度 |
|------|------|
| LLH → ECEF → LLH 往復 | 緯度経度 < 1e-7°, 高度 < 1mm |
| ECEF → ENU → ECEF 往復 | < 1μm |
| 真東100mの ENU 変換 | 誤差 < 0.2m (楕円体近似) |

---

## ⚠️ 利用規約に関する注意

Google Photorealistic 3D Tiles は Google Maps Platform の利用規約に従います。
取得したデータの**オフラインキャッシュの永続化・第三者への再配布は禁止**されています。
本ツールは**建築設計・研究目的**での使用を前提としています。

---

## ライセンス

MIT License
