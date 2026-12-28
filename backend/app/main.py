from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import uuid
import threading
import io
import tempfile
import os
import random
import torch
import torchaudio
from demucs.pretrained import get_model
from demucs.apply import apply_model
from collections import Counter
from typing import Dict
from pydub import AudioSegment
import urllib.parse
from . import key_analysis  # 耳に近いキーの判定（曲全体。歌声の転調・一時的な外れ音を含む）
import subprocess
import time

try:
  import essentia.standard as es
  ESSENTIA_AVAILABLE = True
except ModuleNotFoundError:
  ESSENTIA_AVAILABLE = False

app = FastAPI()

class MixRequest(BaseModel):
    volumes: Dict[str, float]

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)

ALLOWED_EXTENSIONS = {'wav', 'mp3', 'flac', 'm4a', 'ogg', 'mp4'}
AUDIO_EXTENSIONS = {'mp3', 'flac', 'm4a', 'ogg', 'mp4'}
MEDIA_TYPES = {'mp3': 'audio/mpeg', 'wav': 'audio/wav', 'flac': 'audio/flac', 'm4a': 'audio/mp4', 'ogg': 'audio/ogg', 'mp4': 'video/mp4'}
FORMAT_MAP = {'mp3': ('mp3', ['-q:a', '2']), 'flac': ('flac', ['-compression_level', '5']), 'm4a': ('m4a', []), 'ogg': ('ogg', []), 'mp4': ('mp4', [])}
processing_status = {}
# 分離中のジョブのキャンセル要求。job_id ごとの Event がセットされたら、分離処理は次の確認地点で止まる
cancel_events: Dict[str, threading.Event] = {}
demucs_model = None
device = 'cuda' if torch.cuda.is_available() else 'cpu'

def normalize_audio(audio, max_threshold=0.99):
  max_val = audio.abs().max()
  return audio * (max_threshold / max_val) if max_val > max_threshold else audio

def load_demucs_model():
  global demucs_model
  if demucs_model is None:
    print(f"Loading Demucs model on {device}...")
    demucs_model = get_model('htdemucs_6s')
    demucs_model.to(device)
    print("Demucs model loaded successfully!")

def get_audio_info(temp_file_path):
  # キーは分離したあとに key_analysis で判定する（Essentia の KeyExtractor は使わない）。ここではテンポと長さだけ
  if not ESSENTIA_AVAILABLE:
    return {'key': '取得できませんでした', 'tempo': '取得できませんでした', 'duration': '取得できませんでした'}
  try:
    loader = es.MonoLoader(filename=temp_file_path)
    audio = loader()
    key, scale = None, None
    bpm, _, _, _, _ = es.RhythmExtractor2013(method="multifeature")(audio)
    percival_bpm = es.PercivalBpmEstimator()(audio)
    candidates = [b for base_bpm in [bpm, percival_bpm] 
      for b in [base_bpm, base_bpm * 2, base_bpm / 2, base_bpm * 1.5, base_bpm / 1.5] 
      if 60 <= b <= 300]
    if candidates:
      bpm = Counter([round(b) for b in candidates]).most_common(1)[0][0]
    return {'key': '取得できませんでした', 'tempo': round(float(bpm), 1), 'duration': round(len(audio) / 44100.0, 1)}
  except Exception as e:
    print(f"Error getting audio info: {e}")
    return {'key': '取得できませんでした', 'tempo': '取得できませんでした', 'duration': '取得できませんでした'}

def load_waveform(temp_file, original_ext):
  if original_ext.lower() in AUDIO_EXTENSIONS:
    audio = AudioSegment.from_file(temp_file)
    wav_buffer = io.BytesIO()
    audio.export(wav_buffer, format='wav')
    wav_buffer.seek(0)
    return torchaudio.load(wav_buffer, backend='soundfile')
  return torchaudio.load(temp_file, backend='soundfile')

class JobCancelled(Exception):
  pass

class CancellablePool:
  """Demucs の apply_model は曲を約8秒ずつに区切り、区切りごとの計算を pool に依頼する。
  区切りの計算を始める前にキャンセルを確認することで、一番時間のかかる分離の途中でも数秒以内に止められるようにする。
  （demucs.utils.DummyPoolExecutor と同じく、result() が呼ばれた時点でその場で計算する）"""
  class _Result:
    def __init__(self, cancel_event, func, args, kwargs):
      self.cancel_event = cancel_event
      self.func = func
      self.args = args
      self.kwargs = kwargs

    def result(self):
      if self.cancel_event.is_set():
        raise JobCancelled()
      return self.func(*self.args, **self.kwargs)

  def __init__(self, cancel_event):
    self.cancel_event = cancel_event

  def submit(self, func, *args, **kwargs):
    return CancellablePool._Result(self.cancel_event, func, args, kwargs)

def remove_file(path):
  if path and os.path.exists(path):
    try:
      os.unlink(path)
    except Exception:
      pass

def progress_counter(job_id, stop_event):
  for progress in range(11, 88):
    if stop_event.is_set():
      break
    if job_id in processing_status:
      processing_status[job_id]['progress'] = progress
    time.sleep(1.5)

def demucs_separation(audio_data, job_id, original_ext):
  temp_file = None
  stop_event = threading.Event()
  progress_thread = None
  cancel_event = cancel_events[job_id]
  cancelled = False

  def check_cancelled():
    if cancel_event.is_set():
      raise JobCancelled()

  try:
    processing_status[job_id]['status'] = 'processing'
    if demucs_model is None:
      load_demucs_model()
    suffix = f'.{original_ext}' if original_ext else '.wav'
    # 0-2%: 音楽ファイルをサーバーに書き込み中
    processing_status[job_id]['progress'] = 0
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
      processing_status[job_id]['progress'] = 1
      tmp.write(audio_data)
      temp_file = tmp.name
      processing_status[job_id]['progress'] = 2
    if original_ext.lower() == 'mp4':
      processing_status[job_id]['original_video_path'] = temp_file
    check_cancelled()
    # 3%: 音楽ファイルをサーバーに書き込み完了
    processing_status[job_id]['progress'] = 3
    # 4-5%: 音楽ファイル情報（Key、BPM、曲の長さ）取得中
    processing_status[job_id]['progress'] = 4
    info = get_audio_info(temp_file)  # Essentiaで音楽ファイルの情報（Key、BPM、曲の長さ）取得
    processing_status[job_id]['progress'] = 5
    check_cancelled()
    # 6%: 音楽ファイル情報（Key、BPM、曲の長さ）取得完了
    processing_status[job_id]['progress'] = 6
    # 7-9%: 音楽ファイル読み込み、ステレオ・サンプルレート変換中
    processing_status[job_id]['progress'] = 7
    waveform, sr = load_waveform(temp_file, original_ext) # torchaudioで音楽ファイルを読み込み（AI分離用）
    processing_status[job_id]['progress'] = 8
    if waveform.shape[0] == 1:
      waveform = torch.cat([waveform, waveform], dim=0) # モノラルならステレオに変換
    # 読み込んだ音楽のサンプルレートがDemucsモデルの要求と違う場合、ResampleでDemucsモデルが要求するサンプリングレートに変換する
    if sr != demucs_model.samplerate:
      waveform = torchaudio.transforms.Resample(sr, demucs_model.samplerate)(waveform)
      sr = demucs_model.samplerate
    processing_status[job_id]['progress'] = 9
    check_cancelled()
    # 10%: 音楽ファイル読み込み、ステレオ・サンプルレート変換完了
    processing_status[job_id]['progress'] = 10
    # 11-87%: 音楽ファイル分離処理中（progress_counterで処理）
    progress_thread = threading.Thread(target=progress_counter, args=(job_id, stop_event), daemon=True)
    progress_thread.start()
    waveform = normalize_audio(waveform, 1.0).to(device)
    # 分離は毎回同じずらし方（同じ乱数）で動かす。同じ曲からは必ず同じ音が出て、キーと外れ音の判定も必ず同じになる
    # （2026-12-07: Demucs は分離のたびに曲を少しずらして処理するため、同じ曲でも歌声が少しずつ違い、境目すれすれの外れ音が出たり消えたりした）
    random.seed(0)
    torch.manual_seed(0)
    with torch.no_grad():
      sources = apply_model(demucs_model, waveform[None], device=device, pool=CancellablePool(cancel_event))[0]
    t_after_sep = time.time()
    check_cancelled()
    # 歌声だけのキーの判定に使う歌声の高さの読み取りを、すぐ別の処理で始める（トラックの保存・今の判定と同時に進めて、表示までの時間を延ばさない）
    vocal_job = key_analysis.start_vocal_pitch(sources[demucs_model.sources.index('vocals')].cpu().numpy(), sr)
    # 曲の区切りに使う All-In-One も、すぐ別の処理で始める（1 モデルで 3〜4 分の曲 10〜30 秒。キーの判定と同時に進める。2026-12-13、12-18 に 8 モデル→1 モデル）
    a1_job = key_analysis.start_allin1({name: sources[i] for i, name in enumerate(demucs_model.sources)}, sr)
    tracks = {}

    def save_tracks():
      for i, name in enumerate(demucs_model.sources):
        buffer = io.BytesIO()
        # 分離された各トラック（vocals, guitar, bass, drums, piano, other）をWAV形式（PCM 16bit）でメモリ上のバッファに保存
        torchaudio.save(buffer, normalize_audio(sources[i].cpu()), sr, format='wav', encoding='PCM_S', bits_per_sample=16, backend='soundfile')
        tracks[name] = buffer.getvalue()
    # トラックの保存は、キーの判定と同時に進める（どちらも相手の結果を使わない。歌声だけの判定を足した分の時間を取り戻すため。2026-12-11）
    save_thread = threading.Thread(target=save_tracks, daemon=True)
    save_thread.start()
    stop_event.set()
    progress_thread.join(timeout=1)
    # 88-89%: キーの判定中（曲全体。歌声の転調・一時的な外れ音を含む）
    processing_status[job_id]['progress'] = 88
    check_cancelled()
    key_state = None
    try:
      M, kres = key_analysis.judge_key({name: sources[i] for i, name in enumerate(demucs_model.sources)}, sr, pitch_job=vocal_job, a1_job=a1_job)
      info['key'] = kres['label']
      info['key_detail'] = key_analysis.detail(kres)
      key_state = True
    except Exception as e:
      print(f"Job {job_id}: キーの判定に失敗: {e}")
    save_thread.join()
    # 外れ音を流す範囲（画面の「0:53〜0:57の範囲内」）と、範囲を流すときのバーの図のデータ。
    # 図のバーは、外れ音の判定で読んだ歌声（M）そのものから作る（判定の音と必ず同じにするため）
    if key_state and kres.get('accidentals'):
      try:
        key_analysis.add_ranges(info['key_detail'], M)
      except Exception as e:
        print(f"Job {job_id}: 外れ音の範囲を作れませんでした: {e}")
    print(f"Job {job_id}: 分離の後にかかった時間 {time.time() - t_after_sep:.1f}秒", flush=True)
    processing_status[job_id]['progress'] = 89
    # 90%: 音楽ファイル分離処理完了
    processing_status[job_id]['progress'] = 90
    time.sleep(0.5)  # フロントエンドが90%を確実にキャッチできるように少し待つ
    check_cancelled()
    processing_status[job_id].update({'status': 'completed', 'progress': 100, 'tracks': tracks, 'audio_info': info, 'sample_rate': sr,
                                      })
  except JobCancelled:
    print(f"Job {job_id}: Cancelled")
    cancelled = True
    stop_event.set()
    progress_thread and progress_thread.join(timeout=1)
    # キャンセルされたジョブの結果は使われないので、記録ごと消す
    processing_status.pop(job_id, None)
  except Exception as e:
    print(f"Job {job_id}: Error during separation: {str(e)}")
    stop_event.set()
    progress_thread and progress_thread.join(timeout=1)
    processing_status[job_id] = {'status': 'error', 'error': str(e), 'progress': 0}
  finally:
    cancel_events.pop(job_id, None)
    # mp4 は「保存」で元の動画と合成するため一時ファイルを残すが、キャンセル時は不要なので消す
    if original_ext.lower() != 'mp4' or cancelled:
      remove_file(temp_file)

@app.post("/phrases")
def phrases(vocals: UploadFile = File(...), bass: UploadFile = File(...), places: str = Form(...), others: list[UploadFile] = File(default=[])):
  """前に分離して保存した曲（範囲・図のデータがない・版が古い）の、外れ音を流す範囲と図のデータを作る。
  vocals・bass: 画面が保存している歌声・ベースの WAV そのまま（分離の直後と同じバイト列から同じ処理で作る）、
  places: [[始まり, 長さ, 音名の番号, キーの根音], ...] の JSON。others: ほかのトラック（ドラムなど。図のバーを拍に合わせるのに使う）。{"ranges": [...], "views": [...], "version": 版} を返す"""
  import json as _json
  try:
    got = key_analysis.range_views(vocals.file.read(), bass.file.read(), _json.loads(places), [o.file.read() for o in others])
    return {"ranges": [g["range"] for g in got], "views": [{k: v for k, v in g.items() if k != "range"} for g in got], "version": key_analysis.PHRASE_VERSION}
  except Exception as e:
    print("外れ音の範囲を作れませんでした:", e, flush=True)
    raise HTTPException(status_code=400, detail="外れ音の範囲を作れませんでした")


@app.get("/key_detail/{job_id}")
def key_detail(job_id: str):
  if job_id not in processing_status or 'audio_info' not in processing_status[job_id]:
    raise HTTPException(status_code=404, detail="Job not found")
  return processing_status[job_id]['audio_info'].get('key_detail') or {}

@app.post("/upload")
async def upload_file(file: UploadFile = File(...)):
  if not file.filename:
    raise HTTPException(status_code=400, detail="No file selected")
  ext = file.filename.rsplit('.', 1)[1].lower() if '.' in file.filename else ''
  if ext not in ALLOWED_EXTENSIONS:
    raise HTTPException(status_code=400, detail="Invalid file type")
  job_id = str(uuid.uuid4())
  processing_status[job_id] = {'filename': file.filename, 'status': 'processing', 'progress': 0, 'original_ext': ext}
  cancel_events[job_id] = threading.Event()
  thread = threading.Thread(target=demucs_separation, args=(await file.read(), job_id, ext))
  thread.daemon = False
  thread.start()
  return {'job_id': job_id, 'filename': file.filename, 'status': 'uploaded', 'message': 'Processing started'}

@app.get("/status/{job_id}")
def status(job_id: str):
  if job_id not in processing_status:
    raise HTTPException(status_code=404, detail="Job not found")
  status_data = processing_status[job_id].copy()
  if 'tracks' in status_data:
    status_data['tracks_available'] = list(status_data['tracks'].keys())
    del status_data['tracks']
  status_data.pop('key_state', None)   # 歌詞の合わせ直し用に残している測定結果（画面には要らず、JSON にもできない）
  return status_data

@app.get("/download/{job_id}/{track}")
def download(job_id: str, track: str):
  if job_id not in processing_status or processing_status[job_id]['status'] != 'completed':
    raise HTTPException(status_code=404 if job_id not in processing_status else 400, detail="Job not found" if job_id not in processing_status else "Processing not completed")
  if 'tracks' not in processing_status[job_id] or track not in processing_status[job_id]['tracks']:
    raise HTTPException(status_code=404, detail="Track not found")
  # フロントエンドにWAVファイルを返す：Content-Typeを'audio/wav'に設定し、ファイル名を'{track}.wav'として指定
  return Response(content=processing_status[job_id]['tracks'][track], media_type='audio/wav', headers={"Content-Disposition": f'attachment; filename="{track}.wav"'})

def generate_filename(volumes, base_name, ext):
  active_tracks = [track for track, volume in volumes.items() if volume > 0]
  if all(v == 1.0 for v in volumes.values()):
    return f"{base_name}.{ext}"
  if len(active_tracks) == 1:
    return f"{base_name} [{active_tracks[0]}].{ext}"
  if volumes.get('vocals', 0) == 0 and any(v > 0 for k, v in volumes.items() if k != 'vocals'):
    return f"{base_name} [instrumental].{ext}"
  return f"{base_name} [mixed].{ext}"

def create_response(content, ext, filename):
  return Response(content=content, media_type=MEDIA_TYPES.get(ext.lower(), 'audio/wav'), headers={"Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(filename.encode('utf-8'))}"})

def combine_video_audio(video_path, audio_path, output_path):
  try:
    subprocess.run(['ffmpeg', '-i', video_path, '-i', audio_path, '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-map', '0:v:0', '-map', '1:a:0', '-shortest', '-y', output_path], check=True, capture_output=True)
    return True
  except Exception as e:
    print(f"Error combining video and audio: {e}")
    return False

@app.post("/mix/{job_id}")
async def mix_tracks(job_id: str, request: MixRequest):
  if job_id not in processing_status or processing_status[job_id]['status'] != 'completed':
    raise HTTPException(status_code=404 if job_id not in processing_status else 400, detail="Job not found" if job_id not in processing_status else "Processing not completed")
  volumes = request.volumes
  sr = processing_status[job_id]['sample_rate']
  mixed_audio = None
  for track_name, track_data in processing_status[job_id]['tracks'].items():
    waveform, _ = torchaudio.load(io.BytesIO(track_data), backend='soundfile')
    waveform = waveform * volumes.get(track_name, 1.0)
    mixed_audio = waveform if mixed_audio is None else mixed_audio + waveform
  buffer = io.BytesIO()
  torchaudio.save(buffer, normalize_audio(mixed_audio), sr, format='wav', encoding='PCM_S', bits_per_sample=16, backend='soundfile')
  wav_data = buffer.getvalue()
  original_ext = processing_status[job_id].get('original_ext', 'wav')
  base_name = processing_status[job_id]['filename'].rsplit('.', 1)[0] if '.' in processing_status[job_id]['filename'] else processing_status[job_id]['filename']
  if original_ext.lower() == 'mp4' and 'original_video_path' in processing_status[job_id]:
    original_video_path = processing_status[job_id]['original_video_path']
    if os.path.exists(original_video_path):
      try:
        with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as audio_tmp:
          audio_tmp.write(wav_data)
          audio_tmp_path = audio_tmp.name
        with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False) as output_tmp:
          output_path = output_tmp.name
        if combine_video_audio(original_video_path, audio_tmp_path, output_path):
          with open(output_path, 'rb') as f:
            mp4_data = f.read()
          try:
            os.unlink(audio_tmp_path)
            os.unlink(output_path)
          except Exception:
            pass
          return create_response(mp4_data, 'mp4', generate_filename(volumes, base_name, 'mp4'))
        try:
          os.unlink(audio_tmp_path)
          os.unlink(output_path)
        except Exception:
          pass
      except Exception as e:
        print(f"Error processing mp4 with video: {e}")
  if original_ext.lower() == 'wav':
    return create_response(wav_data, 'wav', generate_filename(volumes, base_name, 'wav'))
  try:
    audio = AudioSegment.from_wav(io.BytesIO(wav_data))
    output_buffer = io.BytesIO()
    if original_ext.lower() in FORMAT_MAP:
      fmt, params = FORMAT_MAP[original_ext.lower()]
      audio.export(output_buffer, format=fmt, bitrate='128k' if fmt != 'flac' else None, parameters=params if params else None)
      return create_response(output_buffer.getvalue(), original_ext, generate_filename(volumes, base_name, original_ext))
  except Exception as e:
    print(f"Error converting mixed audio to {original_ext}: {e}")
  return create_response(wav_data, 'wav', generate_filename(volumes, base_name, 'wav'))

@app.get("/health")
def health():
  return {'status': 'healthy', 'device': device, 'model_loaded': demucs_model is not None}

@app.delete("/clear/{job_id}")
def clear_job(job_id: str):
  if job_id in processing_status:
    if 'original_video_path' in processing_status[job_id]:
      try:
        os.unlink(processing_status[job_id]['original_video_path'])
      except Exception:
        pass
    del processing_status[job_id]
    return {'message': 'Job cleared'}
  raise HTTPException(status_code=404, detail="Job not found")

@app.post("/cancel/{job_id}")
def cancel_job(job_id: str):
  if job_id not in processing_status:
    raise HTTPException(status_code=404, detail="Job not found")
  cancel_event = cancel_events.get(job_id)
  if cancel_event is not None:
    # 分離中：止まるまでの数秒間も /status で「キャンセル済み」と分かるようにしておく（後片付けは分離処理側で行う）
    cancel_event.set()
    processing_status[job_id]['status'] = 'cancelled'
  else:
    # 分離は終わっているが、結果のダウンロード前にキャンセルされた：結果は使われないので削除する
    remove_file(processing_status[job_id].get('original_video_path'))
    del processing_status[job_id]
  return {'message': 'Job cancelled'}

@app.on_event("startup")
async def startup_event():
  load_demucs_model()
  key_analysis.preload_syllables()