# Mac で動かしているのと同じ Python 3.11（部品の scikit-learn 1.9.1 が 3.11 以上を必要とする）
FROM python:3.11-slim-bookworm

# FFmpeg: pydubでMP3/FLAC/M4A/OGG/MP4を処理するために必要（ffprobeも含まれる）
# git・build-essential: All-In-One の部品（madmom・NATTEN）を組み立てるために必要
RUN apt-get update && apt-get install -y \
    ffmpeg git build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 判定に使うモデルの置き場所（Hugging Face Spaces では root ではないユーザーで動くため、下で誰でも読み書きできるようにする）
ENV HF_HOME=/models/hf TORCH_HOME=/models/torch NUMBA_CACHE_DIR=/tmp/numba MPLCONFIGDIR=/tmp/mpl

# 依存関係をインストール（torch は GPU なし用。GPU 用は数 GB 大きく、CPU で動かすので使わない）
COPY requirements.txt .
RUN pip install --no-cache-dir torch==2.1.0 torchaudio==2.1.0 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements.txt

# 曲の区切りの推定（All-In-One）。部品の版がアプリと違うので、別の環境 /app/a1venv に入れる（app/a1_run.py・key_analysis.py の A1_PY）
# NATTEN_N_WORKERS=1: 決めないと「見えている CPU の数の 1/4」を同時に動かし、CPU の多い Hugging Face の組み立て機で 25 分以上進まなかった
RUN python -m venv a1venv && export PATH=/app/a1venv/bin:$PATH \
    && pip install --no-cache-dir torch==2.1.0 torchaudio==2.1.0 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir numpy==1.26.4 cython==3.3.2 mido==1.3.3 scipy==1.17.1 "setuptools<70" wheel packaging cmake==3.27.9 soundfile==0.14.0 \
    && NATTEN_N_WORKERS=1 pip install --no-cache-dir --no-build-isolation natten==0.15.1 \
    && pip install --no-cache-dir --no-build-isolation git+https://github.com/CPJKU/madmom@27f032e8947204902c675e5e341a3faf5dc86dae \
    && pip install --no-cache-dir --no-deps allin1==1.1.0 \
    && pip install --no-cache-dir demucs==4.0.1 huggingface_hub==2.7.0 omegaconf==2.3.1 hydra-core==1.3.8 matplotlib==3.11.2 librosa==0.11.0 scikit-learn==1.9.1 \
    && python -c "import allin1, natten, madmom"

# モデルを先にダウンロードしておく（起動のたびに取り直さないため。1 つでも取れなければ、ここで組み立てを止める）
RUN python -c "from demucs.pretrained import get_model; get_model('htdemucs_6s')" \
    && python -c "from huggingface_hub import hf_hub_download; hf_hub_download('lj1995/VoiceConversionWebUI', 'rmvpe.pt', local_dir='/models')" \
    && python -c "from beat_this.inference import Audio2Beats; Audio2Beats(checkpoint_path='final0', device='cpu', dbn=False)" \
    && python -c "import torchaudio; b = torchaudio.pipelines.MMS_FA; b.get_model(); b.get_tokenizer(); b.get_aligner()" \
    && python -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')" \
    && a1venv/bin/python -c "from allin1.models import load_pretrained_model; load_pretrained_model('harmonix-fold0', device='cpu')" \
    && chmod -R a+rwX /models

# アプリケーションコードをコピー
COPY app/ ./app/

# ポート7860を公開
EXPOSE 7860

# Hugging Face の無料の構成は CPU 2 つ。決めないと、部品が「見えている CPU の数」だけ同時に動こうとして、かえって遅くなる
ENV OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 NUMBA_NUM_THREADS=2 SYL_THREADS=2 PYTHONUNBUFFERED=1

# アプリケーションを起動
# --timeout 0: 初期設定では、30 秒返事がないと処理ごと強制終了される。キーの判定中は CPU を使い切って返事が遅れるので、止めないようにする（Mac の uvicorn と同じ動き）
CMD ["gunicorn", "-k", "uvicorn.workers.UvicornWorker", "app.main:app", "--bind", "0.0.0.0:7860", "--timeout", "0"]
