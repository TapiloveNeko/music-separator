---
title: Music Separator
emoji: 🎵
colorFrom: blue
colorTo: purple
sdk: docker
app_port: 7860
pinned: false
---
↑Hugging Faceにアップロードするための特有の記述

# バックエンド開発ガイド

楽器分離アプリのバックエンド（Python + FastAPI + Demucs）です。

## 起動方法

> **Docker Composeについて**  
> 本プロジェクトでは Essentia や Demucs など重いネイティブ依存を含むため、Docker Desktop 上ではビルド・起動・アップロード処理が著しく遅くなり、Essentia の解析結果も安定しない。  
> Docker Compose は完全下位互換（精度低下・ビルド遅延・アップロード遅延）であるため、使用は避け、ローカル仮想環境 + `uvicorn` で起動することとする。

### ローカル開発（Dockerなし）

> **Python のバージョンについて**  
> `torch==2.1.0` / `numpy==1.24.3` は Python 3.11 までしか対応していないため、**Python 3.11** を使用する（本番の `Dockerfile` も 3.11。scikit-learn 1.9.1 が 3.11 以上を必要とする）。macOS 標準の `python3` は 3.9 のため使わない。

#### 初回セットアップ（`backend` フォルダで実行）

1. Python 3.11 をインストール（そのMacで初回のみ）
   ```bash
   brew install python@3.11
   ```

2. 古い venv があれば削除
   ```bash
   rm -rf venv
   ```
   **なぜ削除するのか**  
   venv は作成した場所のパスを内部に記録するため、フォルダを移動・コピーすると動かなくなる（`bad interpreter` などのエラーが出る）。また、別バージョンの Python で作った venv に上書きすると中身が混ざる。venv は `requirements.txt` からいつでも作り直せるので、消して作り直すのが確実。

   > これは venv の仕様で、このプロジェクト固有の問題ではない。一覧ファイル（`requirements.txt`）だけを管理して環境はその場で作り直すのが一般的な運用で、JavaScript の `node_modules/` も同じ考え方。

3. Python 3.11 で venv を作成
   ```bash
   python3.11 -m venv venv
   ```

4. venv を有効化
   ```bash
   source venv/bin/activate
   python --version   # 3.11.x と表示されればOK
   ```

5. ライブラリをインストール（torch を含むため数分かかる）
   ```bash
   pip install --upgrade pip
   pip install -r requirements.txt
   ```

   歌詞の聞き取り専用の環境も作る（外れ音の歌詞の場所を出すため。分離の環境と transformers の版がぶつかるので分けている。初回の聞き取りでモデルを数 GB ダウンロードする）
   ```bash
   python3.11 -m venv asr_venv
   asr_venv/bin/pip install -r requirements-asr.txt
   ```

6. 起動
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port 7860 --reload
   ```
   http://localhost:7860/health が応答すれば完了。

#### 2回目以降の起動

```bash
cd backend
source venv/bin/activate

# サーバー起動（開発用）
uvicorn app.main:app --host 0.0.0.0 --port 7860 --reload

# サーバー起動（本番用）
gunicorn -k uvicorn.workers.UvicornWorker app.main:app --bind 0.0.0.0:7860
```

#### プロジェクトのフォルダを移動・コピーした場合

venv は作成時の絶対パスを内部に記録しているため、フォルダを移動・コピーすると動かなくなる（`bad interpreter: No such file or directory` などのエラーが出る）。その場合は上記「初回セットアップ」の手順 2〜5 を実行して venv を作り直す。

- 同じMac内での移動：手順 1（Python のインストール）は不要
- 別のMacへの移動：手順 1 から実行する（Homebrew・FFmpeg が未導入ならそれらも必要）

venv は `requirements.txt` からいつでも再作成できる使い捨てのフォルダなので、Git には含めない。

### Docker Composeを非推奨とする理由
- Essentia の Linux/ARM 向け wheel が存在せず、Docker Desktop 上では毎回ソースビルド（5 分以上）となる。
- Demucs/Essentia の推論は macOS ネイティブ実行に比べ 2 倍以上遅く、アップロード後のトラック読込も常に遅延する。
- Essentia の解析結果がコンテナ環境では安定せず、キー/BPM が崩れるケースが確認された。
- 以上より Docker Compose はローカル開発における完全下位互換と判断し、使用を廃止した。

### コマンドの確認方法

#### uvicorn の確認
```bash
cd backend
source venv/bin/activate
uvicorn app.main:app --host 0.0.0.0 --port 7860 --reload
```

#### gunicorn の確認
```bash
cd backend
source venv/bin/activate
gunicorn -k uvicorn.workers.UvicornWorker app.main:app --bind 0.0.0.0:7860
```

## 使用技術

- **楽器分離**: Demucs（AI音源分離モデル）
- **Webサーバー**: FastAPI + Uvicorn/Gunicorn
- **音響処理**: torch + torchaudio
- **キー推定**: `app/key_analysis.py`（耳に近い判定。Essentia の KeyExtractor は使わない）。分離した歌声・ベース・伴奏から、曲全体のキーを判定し、歌声の転調と一時的な外れ音も含めて「G♭ MINOR + G MINOR + F, B♭」のように表す。曲の構成（`app/sections.py`）が分かるときは、曲全体の長調・短調をサビで決め、同じ音階のまま長調・短調だけが逆の区切りも出す（例: ゴールデンタイムラバーは「A♭ MAJOR + F MINOR」＝A メロだけ F マイナー）。外れ音は主旋律と同じくらいの大きさ（3dB 以内）の声だけ（間奏の掛け声などは数えない）。Demucs は分けるたびに曲をランダムに少しずらすので、分けた歌声がわずかに変わっても判定が変わらないことを、8 曲 × 4 通りの分離で確かめてある（2026-12-06）。外れ音の歌詞の場所は、画面の「!」を押して選んだ方法で裏で調べる（「歌詞を入れる」: 入れた歌詞に 1 音ずつの時刻を合わせる。約 2 分で、自動より正確。`POST /lyrics/{job_id}`）。「自動で調べる」は、歌声を息つぎで区切り、外れ音を含む区間とその 1 つ前の区間だけを（曲全体だと 7〜10 分かかったため。2〜4 分）3 種類の音声認識（Whisper large-v3-turbo・Whisper large-v3・Qwen3-ASR。`app/asr_worker.py` を `asr_venv` で動かす）で聞き取った候補から、区間ごとに歌声の発音に一番合うものを選び（Claude は使わない）、行を歌声の息つぎで区切り直して、歌詞の 1 音ずつの時刻を合わせて「0:56の「〜というの」の「うの」」（時刻は外れた音そのもの）のように場所を出す（画面のキーの横の ! にカーソルを当てると出る）。歌詞を調べている間は、外れた音の時刻と、曲の構成のどこか（`app/sections.py`。歌のメロディと伴奏の繰り返しから Aメロ・Bメロ・サビ・Cメロ・ラスサビと 1番・2番を推定）を「0:56の1番のBメロ」のように出す（分離の完了と同時。メロディの繰り返しがない曲は時刻だけ）。`app/kj/` は曲生成アプリ（music-generator/worker）の keyjudge.py・lyricmora.py・align.py・yomi.py の写しなので、直すときは両方そろえる
- **BPM推定**: Essentia RhythmExtractor（librosa fallback）

## API エンドポイント

| メソッド | エンドポイント | 説明 |
|---------|---------------|------|
| GET | `/health` | ヘルスチェック |
| POST | `/upload` | 音楽ファイルをアップロード |
| GET | `/status/{job_id}` | 処理状況を取得 |
| GET | `/download/{job_id}/{track}` | 分離されたトラックをダウンロード |
| POST | `/mix/{job_id}` | トラックをミックスしてダウンロード |
| DELETE | `/clear/{job_id}` | ジョブを削除 |

## Demucsモデル

### htdemucs_6s（デフォルト）
- **分離トラック**: vocals, guitar, bass, drums, piano, other（6トラック）
- **特徴**: guitar/pianoを個別に抽出可能、標準速度

### htdemucs_ft（高品質）
- **分離トラック**: vocals, bass, drums, other（4トラック）
- **特徴**: より高品質だが処理時間が約4倍

モデル切り替えは `app/main.py` の `get_model()` を編集してください。

## ディレクトリ構造

```
backend/
├── app/
│   ├── __init__.py
│   └── main.py         # FastAPI アプリケーション
├── requirements.txt    # Python 依存関係
└── README.md          # このファイル
```

## 本番環境へのデプロイ

### FFmpegのインストール（必須）

本アプリケーションは `pydub` を使用しており、MP3、FLAC、M4A、OGG、MP4などのフォーマットを処理するために **FFmpeg** が必要です。

本番環境で以下のエラーが発生した場合：
```
[Errno 2] No such file or directory: 'ffprobe'
```

これはFFmpegがインストールされていないことを意味します。**`backend/Dockerfile`を本番環境にアップロードするだけで解決します。**（DockerfileにはFFmpegのインストールが含まれています）

## トラブルシューティング

### メモリ不足
- Demucsは大きなメモリを消費します（最低8GB推奨）
- より軽いモデル（htdemucs_6s）を使用

### 処理が遅い
- GPU環境を使用すると大幅に高速化（約4〜10倍）
- CPU環境では1曲あたり3〜5分かかります

### CORSエラー
- `app/main.py` でCORSが有効になっているか確認
- フロントエンドのAPI URL設定を確認

### `[Errno 2] No such file or directory: 'ffprobe'` エラー
- **原因**: FFmpegがインストールされていない
- **対処**: `backend/Dockerfile`を本番環境にアップロードしてください

### 進捗が 0% のまま動かない（`load() got an unexpected keyword argument 'backend'`）
- Torch 2.0 系では `torchaudio.load(..., backend='soundfile')` が使えず例外になり、ジョブが即 `error` に落ちます。
- 兆候: `uvicorn` の標準出力に `load() got an unexpected keyword argument 'backend'` が出る。UI はエラーを拾えず 0% で止まる。
- 対処: `app/main.py` の入出力を `soundfile` で行うよう修正済み。もし同様の変更が失われた場合は `torchaudio.load/save(..., backend='soundfile')` の代わりに `soundfile.read/write` を使うよう戻してください。