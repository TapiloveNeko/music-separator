import axios from 'axios';
import { UploadResponse, StatusResponse, AccidentalPlace } from '../types';
import { API_CONFIG } from '../config/api';

const api = axios.create({
  baseURL: API_CONFIG.BASE_URL,
  timeout: API_CONFIG.TIMEOUT,
});

export const uploadFile = async (file: File, signal?: AbortSignal): Promise<UploadResponse> => {
  const formData = new FormData();
  formData.append('file', file);
  
  const response = await api.post('/upload', formData, {
    headers: {
      'Content-Type': 'multipart/form-data',
    },
    signal,
  });
  
  return response.data;
};

export const getStatus = async (jobId: string): Promise<StatusResponse> => {
  const response = await api.get(`/status/${jobId}`);
  return response.data;
};

// 前に分離して保存した曲の、外れ音を流す範囲と、範囲を流すときの図のデータを作る。
// vocals・bass は保存している歌声・ベースの WAV そのまま（分離の直後と同じ結果にするため）、places は [始まり, 長さ, 音名の番号, キーの根音] の並び
// others は残りのトラック（ドラムなど）。図のバーを拍（1 小節を 8 等分した刻み）に合わせるのに使う
export const requestPhrases = async (vocals: Blob, bass: Blob, places: [number, number, number, number][], others: Blob[] = []): Promise<{
  ranges: [number, number][]; views: NonNullable<AccidentalPlace['view']>[]; version: number;
}> => {
  const formData = new FormData();
  formData.append('vocals', vocals, 'vocals.wav');
  formData.append('bass', bass, 'bass.wav');
  formData.append('places', JSON.stringify(places));
  others.forEach((b, i) => formData.append('others', b, `other${i}.wav`));
  const response = await api.post('/phrases', formData, { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 1800000 });
  return response.data;
};

// サーバーが返した理由（detail）を取り出す。なければ null
export const serverMessage = (error: unknown): string | null => {
  const d = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof d === 'string' ? d : null;
};

export const downloadTrack = async (jobId: string, track: string): Promise<Blob> => {
  const response = await api.get(`/download/${jobId}/${track}`, {
    responseType: 'blob',
  });
  return response.data;
};

export const mixTracks = async (jobId: string, volumes: { [key: string]: number }): Promise<{ blob: Blob; filename: string }> => {
  const response = await api.post(`/mix/${jobId}`, { volumes }, {
    responseType: 'blob',
  });
  
  const contentDisposition = response.headers['content-disposition'] || '';
  const filenameMatch = contentDisposition.match(/filename\*=UTF-8''(.+?)(?:;|$)/) || 
                        contentDisposition.match(/filename=["']?([^"';]+)["']?/);
  const filename = filenameMatch ? decodeURIComponent(filenameMatch[1]) : 'mixed.wav';
  
  return { blob: response.data, filename };
};

// 分離をキャンセルする。サーバーは分離の区切り（数秒ごと）で処理を止め、途中のデータを削除する
export const cancelJob = async (jobId: string): Promise<void> => {
  await api.post(`/cancel/${jobId}`);
};

// アップロードを途中で中止した場合
export const isCanceledRequest = (error: unknown): boolean => axios.isCancel(error);

// サーバーが再起動してジョブが消えた場合などに 404 が返る
export const isNotFoundError = (error: unknown): boolean =>
  axios.isAxiosError(error) && error.response?.status === 404;

export const healthCheck = async (): Promise<boolean> => {
  try {
    const response = await api.get('/health');
    return response.status === 200;
  } catch {
    return false;
  }
};