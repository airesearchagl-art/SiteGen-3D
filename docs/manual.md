# SiteGen 3D — ユーザーマニュアル

> **対象バージョン:** v1.0 以降  
> **最終更新:** 2026-04-27

---

## 1. 概要

**SiteGen 3D** は、Google Maps Photorealistic 3D Tiles API を利用して、任意の座標から建築設計（SketchUp 等）に最適化された **3D 地盤・周辺建物モデル** を自動生成するコマンドラインツールです。

```
取得座標 (緯度/経度)
    ↓ Google Maps Photorealistic 3D Tiles API
    ↓ WGS84 → ENU 座標変換
    ↓ GLB 最適化（Planar 間引き・マージ）
output/site_model.glb  ← SketchUp に直接インポート可能
```

---

## 2. 主な特徴

| 特徴 | 説明 |
|---|---|
| **建築レベルの精度** | WGS84 楕円体高に基づき、敷地中心の標高を `Z = 0` に自動オフセット。ENU 変換精度 < 1 μm |
| **データ最適化** | 面法線クラスタリングによる Planar 間引き。擁壁・法面のエッジを維持しつつ軽量化 |
| **安全設計（Dry-run）** | 課金が発生する前にタイル数を確認できる Dry-run モードを搭載 |
| **上限制御** | `--max-tiles` でダウンロード枚数に上限を設定し、意図しない高額課金を防止 |
| **進捗表示** | ダウンロード・変換の進捗をリアルタイムで表示 |

---

## 3. セットアップ

### 3-1. 動作環境

- Python **3.10 以降**
- Google Cloud アカウント（Map Tiles API の有効化が必要）

### 3-2. 依存ライブラリのインストール

```bash
pip install -r requirements.txt
```

### 3-3. API キーの設定

[Google Cloud Console](https://console.cloud.google.com/) で **Map Tiles API** を有効化し、API キーを発行します。

取得したキーは `.env` ファイルに記述します。

```bash
# .env ファイルを作成（リポジトリに含まれる .env.example をコピー）
cp .env.example .env
```

`.env` を開き、以下のように記述してください。

```plaintext
GOOGLE_MAPS_API_KEY=your_api_key_here
```

> **注意:** `.env` は `.gitignore` に含まれています。API キーをリポジトリにコミットしないでください。

---

## 4. 使用方法

### 4-1. 基本コマンド

```bash
python main.py --lat <緯度> --lon <経度> --radius <半径m> [オプション]
```

**実行例（東京駅周辺 300m を取得）:**

```bash
# Step 1: まず Dry-run でタイル数を確認（課金なし）
python main.py --lat 35.6812 --lon 139.7671 --radius 300 --dry-run

# Step 2: 問題なければ実際に取得・統合 GLB を生成
python main.py --lat 35.6812 --lon 139.7671 --radius 300 \
               --max-lod 6 --merge
```

### 4-2. 用途別の推奨オプション

| 用途 | 推奨オプション |
|---|---|
| **初期検討**（軽量・広域） | `--max-lod 5 --decimate-angle 10 --merge` |
| **詳細検討**（高密度・法面重視） | `--max-lod 7 --decimate-angle 3 --merge --max-tiles 100` |

### 4-3. オプション一覧

| 引数 | 説明 | 推奨値 |
|---|---|---|
| `--lat` | 中心緯度（必須） | — |
| `--lon` | 中心経度（必須） | — |
| `--radius` | 取得半径 [m] | `200` 〜 `500` |
| `--max-lod` | 詳細度（LOD）。数値が高いほど高精細になるが課金も増加 | `6` |
| `--decimate-angle` | Planar 間引きの角度閾値 [°]。大きいほど軽量化される（`0` で無効） | `5` |
| `--max-tiles` | 最大タイル取得枚数の上限。課金の安全弁として機能する | `50` |
| `--dry-run` | タイル数のカウントのみ行い、実際のダウンロード・課金は発生しない | **実行前に必ず使用** |
| `--merge` | 全タイルを単一 GLB ファイルに統合して出力する | SketchUp 取り込み時に推奨 |
| `--output` | 出力ディレクトリのパス | `./output` |
| `--api-key` | Google Maps Platform API キー（`.env` で設定済みの場合は省略可） | — |

---

## 5. 出力ファイル

```
output/
├── tiles/              # ダウンロードした生 GLB タイル
│   ├── tile_0000_lod5.glb
│   └── ...
├── enu/                # ENU 変換・最適化済みの個別 GLB（--merge なし時）
│   └── ...
└── scene_enu.glb       # 統合 GLB（--merge 指定時）← SketchUp へインポート
```

あわせて `output/origin.json` に取得時の原点情報が保存されます。

```json
{
  "lat": 35.6812,
  "lon": 139.7671,
  "height_m": 12.4
}
```

---

## 6. SketchUp への取り込み

1. `output/scene_enu.glb`（または `scene_enu.glb`）を SketchUp にインポートします。
2. モデルは **メートル単位**、指定した座標が **原点 (0, 0, 0)** として配置されます。

> **海抜標高が必要な場合:**  
> `output/origin.json` の `height_m` の値だけ、モデルを Z 軸方向に移動させてください。  
> 例: `height_m: 12.4` の場合、モデルを `+12.4 m` 上方向に移動すると海抜高が一致します。

---

## 7. よくあるトラブル

| 症状 | 原因と対処 |
|---|---|
| `APIキーが無効` エラー | `.env` の記述ミス、または Google Cloud Console で Map Tiles API が未有効化 |
| タイル数が 0 で終了する | 半径が小さすぎるか、`--max-lod` が低すぎる。`--radius 500 --max-lod 6` を試す |
| SketchUp でスケールがおかしい | GLB インポート時の単位を「メートル」に設定する |
| 課金が予想より大きい | 次回から必ず `--dry-run` でタイル数を確認してから実行する |

---

## 8. ライセンスと利用規約

- 本ツールのコードは **MIT License** で配布されています。
- Google Photorealistic 3D Tiles の取得データは **Google Maps Platform 利用規約** に従います。
  - オフラインキャッシュの永続保存・第三者への再配布は**禁止**されています。
  - 本ツールは**建築設計・研究目的**での利用を前提としています。
