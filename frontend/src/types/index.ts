export interface AudioTrack {
  id: string;
  name: string;
  color: string;
  volume: number;
  waveform: number[];
  audioBuffer?: AudioBuffer;
}

// 分離ジョブ（アップロード〜分離〜ダウンロード）の進捗。表示中の曲とは独立していて、別の曲を聴いている間も裏で進む
export interface ProcessingStatus {
  status: 'idle' | 'uploading' | 'processing' | 'error';
  progress: number;
  message: string;
  jobId?: string;
  fileName?: string;
  error?: string;
}

// 画面上部に一時的に出すお知らせ（分離完了など）
export interface Notice {
  kind: 'success' | 'error';
  message: string;
  // true のとき「開く」ボタンを出し、分離が完了した曲を開けるようにする
  canOpenCompletedSong?: boolean;
}

// 一時的な外れ音の 1 か所（外れた音の始まりの秒数と長さ）
export interface AccidentalPlace {
  start: number;
  dur: number;
  text?: string;
  phrase?: [number, number]; // 流す範囲（外れ音の 3 秒前〜外れ音が終わって 1 秒後）の始まりと終わりの秒数
  phrase_v?: number; // 範囲と図のデータの作り方の版（古い版なら作り直す）
  // 範囲を流すときのカラオケのバーのような図のデータ（外れ音の判定と同じ読み方で読んだ歌の音 [始まり, 長さ, MIDI の番号] と、外れ音の高さ）
  view?: { bars: [number, number, number][]; midi: number | null; red?: ([number, number] | [number, number, number])[] };
}

export interface Accidental {
  note: string; // 例: "F"、"B♭"
  places: AccidentalPlace[];
}

// キーの判定の詳しい結果（曲全体。歌声の転調・一時的な外れ音を含む）
export interface KeyDetail {
  label: string; // 例: "G♭ MINOR + G MINOR + F, B♭"
  accidentals: Accidental[];
  // 転調（例: name "D MAJOR"、start 204。画面には「3:24から転調」と出す）
  modulations?: { name: string; text?: string; start: number; end: number; back?: number | null }[]; // back: 転調が終わったあと、次に歌い始める時刻
  key?: { name?: string }; // 曲全体のキー（例: "A♭ MAJOR"）
  sections?: [number, number, string, number?][]; // 区切り（始まり、終わり、名前、何番目か）
  // 歌声と楽器を合わせた判定のキー（外れ音はこのキーと比べている）の音階の根音（0=C … 11=B。長調の主音）と、その転調
  combined?: { scale_root?: number; modulations?: { start: number; end: number; scale_root?: number }[] };
  scale_root?: number; // 曲全体のキーの音階の根音
  // 歌声が検出できなかった（インストの曲）。キーは出さない
  no_vocals?: boolean;
  // 歌声の音が 1 つの音階にまとまらず、キーを決められない所（例: text "2:31〜2:51：歌声の音が1つの音階にまとまらず、キーを決められません"）
  undetermined?: { start: number; end: number; text?: string }[];
}

export interface AudioInfo {
  key: string;
  tempo: number;
  duration: number;
  key_detail?: KeyDetail;
}

export interface UploadResponse {
  job_id: string;
  filename: string;
  status: string;
}

export interface StatusResponse {
  status: 'processing' | 'completed' | 'error' | 'cancelled';
  progress: number;
  audio_info?: AudioInfo;
  output_dir?: string;
  error?: string;
}

// ブラウザに保存した曲の情報（音声データは含まない）。曲一覧の表示にも使う
export interface SavedSong {
  id: string; // バックエンドの job_id をそのまま使う
  fileName: string;
  fileSize: number;
  createdAt: number;
  audioInfo: AudioInfo | null;
  volumes: { [trackId: string]: number };
  // 曲を開くたびに音声を解析し直さなくて済むよう、波形と曲の長さも保存する（古い保存データには無い）
  waveforms?: { [trackId: string]: number[] };
  duration?: number;
  // ブラウザに保存した音声データの合計サイズ（バイト）
  storedSize?: number;
}

export interface AppState {
  // ブラウザに保存されている曲の一覧（新しい順）
  songs: SavedSong[];
  // 現在表示している曲のID（= job_id）。アップロード画面のときは null
  currentSongId: string | null;
  // 分離した曲をブラウザに保存できなかったときに画面に出すメッセージ
  saveError: string | null;
  notice: Notice | null;
  // 保存済みの曲を読み込んでいる最中か（この間にアップロード画面が一瞬表示されるのを防ぐ）
  isRestoring: boolean;
  currentFile: File | null;
  // リロード後は File オブジェクトを復元できないため、表示用のファイル名は別に持つ
  currentFileName: string | null;
  processingStatus: ProcessingStatus;
  audioInfo: AudioInfo | null;
  tracks: AudioTrack[];
  isPlaying: boolean;
  currentTime: number;
  duration: number;
  dragPosition: number | null;
  isDragging: boolean;
  // 再生速度（1 = 等倍）。曲を切り替えても引き継ぐ
  playbackRate: number;
  // 波形のズーム倍率（1 = 曲全体を表示）と、表示範囲の左端（曲全体を 0〜1 とした位置）
  zoom: number;
  viewStart: number;
}