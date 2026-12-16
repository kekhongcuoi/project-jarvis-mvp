import './style.css';
import type { AvatarAdapter } from './avatar';

interface Reply<T> { ok: boolean; data: T; code?: string; message?: string }
interface Message { role: 'user' | 'assistant'; content: string }
interface Settings {
  presence: 'hybrid' | 'tray' | 'overlay'; avatar: 'none' | '2d' | '3d';
  endpoint: string; model: string; stt_model: string;
  observation: 'off' | 'observe_only' | 'assist'; observation_excluded_apps: string;
}
interface EditorApproval {
  token: string; action: string; text: string; window: string;
  scope?: { mode: 'delegated_scoped'; application: string; duration_seconds: number };
}
interface Observation {
  capture_id: string;
  native_editor: boolean;
  active_window: { title: string; executable: string; dpi: number };
  monitor_id: string; screen_width: number; screen_height: number;
  image: { mime: string; base64: string };
  uia_status: 'available' | 'limited' | 'unavailable';
  controls: Array<{ type: string; name: string; enabled: boolean; focused: boolean }>;
}
interface Health { backend: string; tools_enabled: boolean }
interface Ollama { state: string; message: string; model: string }
interface ChatEvent {
  version: number; id: string; sequence: number;
  event: 'accepted' | 'delta' | 'completed' | 'cancelled' | 'error';
  text?: string; answer?: string; message?: string;
}
interface NativeChannel<T> { onmessage: (message: T) => void; }
interface Memory { id: number; content: string }
interface Task { id: string; status: string; results: Array<{ name: string; result: unknown }> }

declare global {
  interface Window {
    __TAURI__?: { core: { invoke<T>(command: string, args?: Record<string, unknown>): Promise<T>; Channel: { new<T>(callback?: (value: T) => void): NativeChannel<T> } } };
  }
}

function element<T extends HTMLElement>(id: string): T {
  const node = document.getElementById(id);
  if (!node) throw new Error(`Missing element: ${id}`);
  return node as T;
}

async function native<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  if (!window.__TAURI__) throw new Error('Mở JARVIS bằng ứng dụng desktop.');
  return window.__TAURI__.core.invoke<T>(command, args);
}

async function api<T>(route: string, body?: object): Promise<T> {
  const result = await native<Reply<T>>('backend_request', {
    method: body === undefined ? 'GET' : 'POST', route, body: body ?? null,
  });
  if (!result.ok) throw new Error(result.message ?? result.code ?? 'Yêu cầu thất bại.');
  return result.data;
}

const messages = element<HTMLElement>('messages');
const prompt = element<HTMLTextAreaElement>('prompt');
const status = element<HTMLElement>('status');
const feedback = element<HTMLElement>('feedback');
const settings = element<HTMLDialogElement>('settings');
const settingsFeedback = element<HTMLElement>('settings-feedback');
const send = element<HTMLButtonElement>('send');
const presence = element<HTMLSelectElement>('presence');
const avatarMode = element<HTMLSelectElement>('avatar-mode');
const modelView = element<HTMLElement>('avatar-view');
const avatarPanel = element<HTMLElement>('avatar-panel');
const avatarFile = element<HTMLInputElement>('avatar-file');
const isOverlay = new URLSearchParams(location.search).has('overlay');
const microphone = element<HTMLSelectElement>('microphone');
const startup = element<HTMLInputElement>('startup');
const record = element<HTMLButtonElement>('record');
const cancelVoice = element<HTMLButtonElement>('cancel-voice');
const stopSpeech = element<HTMLButtonElement>('stop-speech');
const cancelChat = element<HTMLButtonElement>('cancel-chat');
const speak = element<HTMLInputElement>('speak');
const observationPanel = element('observation-panel');
const observationEnabled = element<HTMLInputElement>('observation-enabled');
const observationExclusions = element<HTMLInputElement>('observation-exclusions');
const observeWindow = element<HTMLButtonElement>('observe-window');
const observationStatus = element('observation-status');
const observationImage = element<HTMLImageElement>('observation-image');
const observationControls = element('observation-controls');
const clearObservation = element<HTMLButtonElement>('clear-observation');
let observationRevision = 0;
const editorEnabled = element<HTMLInputElement>('editor-enabled');
const editorForm = element('editor-input-form');
const editorAction = element<HTMLSelectElement>('editor-action');
const editorText = element<HTMLInputElement>('editor-text');
const editorApproval = element<HTMLDialogElement>('editor-approval');
const editorResult = element('editor-result');
const stopEditorAction = element<HTMLButtonElement>('stop-editor-action');
let editorCapture: string | null = null;
let editorRevision = 0;
let editorPending = false;
let editorAllowed = false;
let observingWindow = false;
let editorActivity: 'reviewing' | 'acting' | null = null;
let editorWorkflowId: string | null = null;

let modelLoaded: AvatarAdapter | null = null;
let avatarRequest = 0;
let pendingChat = false;
let activeChat: string | null = null;
let backendReady = false;
let toolsAvailable = false;
let importingMemories = false;
let memoryListRevision = 0;
let poll: number | undefined;
let voiceGeneration = 0;
let recording: MediaRecorder | null = null;
let transcribing = false;
let audioStream: MediaStream | undefined;
let audioTimer: number | undefined;

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function report(error: unknown): void {
  feedback.textContent = messageOf(error);
}

function viewState(label: string, state: string): void {
  status.textContent = label;
  modelView.dataset.state = state;
  if (modelView.firstElementChild instanceof HTMLElement) modelView.firstElementChild.dataset.state = state;
}

function renderComputerAvatarState(): void {
  const activity = editorActivity ?? (editorWorkflowId ? 'acting' : observingWindow ? 'observing' : '');
  modelView.dataset.computerState = activity;
  if (modelView.firstElementChild instanceof HTMLElement) {
    modelView.firstElementChild.dataset.computerState = activity;
  }
}

function message(role: Message['role'], text: string): HTMLElement {
  const item = document.createElement('div');
  item.className = `message ${role}`;
  item.textContent = text;
  messages.append(item);
  messages.scrollTop = messages.scrollHeight;
  return item;
}

function renderHistory(history: Message[]): void {
  messages.replaceChildren();
  if (!history.length) {
    const placeholder = document.createElement('p');
    placeholder.className = 'placeholder';
    placeholder.textContent = 'Bạn muốn JARVIS giúp gì?';
    messages.append(placeholder);
  }
  for (const item of history) message(item.role, item.content);
}

function applyAvatarPreference(mode: Settings['avatar']): void {
  if (avatarMode.value === mode) return;
  avatarMode.value = mode;
  configureAvatar(mode);
}

function configureAvatar(mode: Settings['avatar']): void {
  avatarRequest++;
  modelLoaded?.dispose();
  modelLoaded = null;
  modelView.replaceChildren();
  avatarFile.value = '';
  avatarFile.accept = mode === '3d' ? '.vrm' : 'image/png,image/jpeg,image/webp';
  avatarPanel.hidden = mode === 'none';
}

async function refreshOllama(): Promise<void> {
  const info = await api<Ollama>('/ollama');
  element('model').textContent = info.model || 'Ollama';
  element('ollama-message').textContent = info.message;
  if (!pendingChat && !recording && !transcribing) {
    viewState(info.state === 'ready' ? 'Sẵn sàng' : 'Ollama chưa sẵn sàng', 'idle');
  }
}

async function connect(): Promise<void> {
  try {
    viewState('Đang kết nối', 'idle');
    const health = await api<Health>('/health');
    backendReady = health.backend === 'ready';
    toolsAvailable = health.tools_enabled;
    const [history, prefs] = await Promise.all([api<Message[]>('/history'), api<Settings>('/settings')]);
    renderHistory(history);
    presence.value = prefs.presence;
    element<HTMLInputElement>('ollama-endpoint').value = prefs.endpoint;
    element<HTMLInputElement>('ollama-model').value = prefs.model;
    element<HTMLInputElement>('whisper-path').value = prefs.stt_model;
    applyAvatarPreference(prefs.avatar);
    setObservationSettings(prefs);
    element<HTMLButtonElement>('diagnostics').disabled = !toolsAvailable;
    element<HTMLInputElement>('memory').disabled = !toolsAvailable;
    element<HTMLInputElement>('memory-export').disabled = !toolsAvailable;
    element<HTMLButtonElement>('import-memories').disabled = !toolsAvailable || importingMemories;
    element<HTMLInputElement>('workflow-goal').disabled = !toolsAvailable;
    element<HTMLInputElement>('tool-argument').disabled = !toolsAvailable;
    if (!isOverlay && toolsAvailable) await Promise.all([loadMemories(), loadTasks()]);
    await refreshOllama();
    feedback.textContent = '';
  } catch (error) {
    backendReady = false;
    resetObservation();
    observeWindow.disabled = true;
    viewState('Backend ngoại tuyến', 'error');
    report(error);
  }
  send.disabled = !backendReady;
}

function readLocally(text: string): void {
  if (!speak.checked || !('speechSynthesis' in window)) return;
  const voices = speechSynthesis.getVoices().filter(voice => voice.localService);
  const language = /[ăâđêôơư]|[àáằắèéìíòóùúỳý]/iu.test(text) ? 'vi' : 'en';
  const voice = voices.find(item => item.lang.toLowerCase().startsWith(language));
  if (!voice) {
    feedback.textContent = `Chưa có giọng đọc local cho ${language === 'vi' ? 'tiếng Việt' : 'tiếng Anh'}.`;
    return;
  }
  speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text.slice(0, 12_000));
  utterance.voice = voice;
  utterance.lang = voice.lang;
  utterance.onstart = () => { stopSpeech.hidden = false; viewState('Đang đọc', 'speaking'); };
  const clear = () => { stopSpeech.hidden = true; if (!pendingChat) viewState('Sẵn sàng', 'idle'); };
  utterance.onboundary = () => {
    modelView.dataset.speechBoundary = String(performance.now());
    if (modelView.firstElementChild instanceof HTMLElement) {
      modelView.firstElementChild.dataset.speechBoundary = modelView.dataset.speechBoundary;
    }
  };
  utterance.onend = clear;
  utterance.onerror = clear;
  speechSynthesis.speak(utterance);
}

async function submitChat(event: SubmitEvent): Promise<void> {
  event.preventDefault();
  const text = prompt.value.trim();
  if (!text || pendingChat || !backendReady) return;
  pendingChat = true;
  send.disabled = true;
  stopSpeech.click();
  feedback.textContent = '';
  prompt.value = '';
  messages.querySelector('.placeholder')?.remove();
  message('user', text);
  viewState('Đang xử lý', 'thinking');
  try {
    const core = window.__TAURI__?.core;
    if (!core) throw new Error('Mở JARVIS bằng ứng dụng desktop.');
    const id = crypto.randomUUID();
    activeChat = id;
    const output = message('assistant', '');
    let failure = '';
    let sequence = 0;
    const events = new core.Channel<ChatEvent>(event => {
      if (event.version !== 1 || event.id !== id || event.sequence <= sequence) return;
      sequence = event.sequence;
      if (event.event === 'accepted') {
        cancelChat.hidden = false;
        cancelChat.disabled = false;
      } else if (event.event === 'delta') {
        output.textContent += event.text ?? '';
        messages.scrollTop = messages.scrollHeight;
      } else if (event.event === 'completed') {
        output.textContent = event.answer ?? '';
        viewState('Sẵn sàng', 'idle');
        if (event.answer) readLocally(event.answer);
      } else if (event.event === 'cancelled') {
        viewState('Đã hủy', 'idle');
        void api<Message[]>('/history').then(renderHistory).catch(report);
      } else if (event.event === 'error') {
        failure = event.message ?? 'Ollama không thể hoàn tất câu trả lời.';
      }
    });
    await native('stream_chat', { id, text, events });
    if (failure) throw new Error(failure);
  } catch (error) {
    report(error);
    prompt.value = text;
    try { renderHistory(await api<Message[]>('/history')); } catch { backendReady = false; }
    viewState(backendReady ? 'Yêu cầu lỗi' : 'Backend ngoại tuyến', 'error');
  } finally {
    pendingChat = false;
    activeChat = null;
    cancelChat.hidden = true;
    send.disabled = !backendReady;
    prompt.focus();
  }
}

async function loadMemories(before?: number): Promise<void> {
  const revision = ++memoryListRevision;
  const host = element('memories');
  const older = element<HTMLButtonElement>('older-memories');
  older.disabled = true;
  let records: Memory[];
  try {
    records = before === undefined
      ? await api<Memory[]>('/memories')
      : await api<Memory[]>('/memories/page', { before });
  } finally {
    if (revision === memoryListRevision) older.disabled = false;
  }
  if (revision !== memoryListRevision) return;
  if (before === undefined) host.replaceChildren();
  for (const item of records) {
    const row = document.createElement('div');
    row.className = 'record';
    const content = document.createElement('p');
    content.textContent = item.content;
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.textContent = 'Xóa';
    remove.onclick = () => void requestRemoval(item.id).catch(report);
    row.append(content, remove);
    host.append(row);
  }
  older.hidden = records.length < 50;
  older.onclick = () => {
    const last = records.at(-1);
    if (last) void loadMemories(last.id).catch(report);
  };
}

async function importMemories(): Promise<void> {
  const input = element<HTMLInputElement>('memory-export');
  const button = element<HTMLButtonElement>('import-memories');
  const status = element('memory-import-feedback');
  const file = input.files?.[0];
  if (!file || !toolsAvailable || importingMemories) return;
  if (file.size > 1024 * 1024) {
    status.textContent = 'Tệp ghi nhớ vượt quá 1 MiB.';
    return;
  }
  importingMemories = true;
  input.disabled = true;
  button.disabled = true;
  try {
    let document: unknown;
    try {
      document = JSON.parse(await file.text()) as unknown;
    } catch {
      throw new Error('Không đọc được tệp JSON đã xuất từ JARVIS CLI.');
    }
    if (document === null || typeof document !== 'object' || Array.isArray(document)) {
      throw new Error('Tệp ghi nhớ phải chứa một đối tượng JSON.');
    }
    const result = await api<{ imported: number; skipped: number }>('/memories/import', document);
    status.textContent = `Đã nhập ${result.imported} ghi nhớ. Bỏ qua ${result.skipped} mục đã nhập trước đó.`;
    input.value = '';
    await loadMemories().catch(report);
  } catch (error) {
    status.textContent = messageOf(error);
  } finally {
    importingMemories = false;
    input.disabled = !toolsAvailable;
    button.disabled = !toolsAvailable;
  }
}

async function requestRemoval(id: number): Promise<void> {
  const dialog = element<HTMLDialogElement>('approval');
  if (dialog.open) return;
  const approval = await api<{ id: number; token: string; content: string }>('/approvals/memory', { id });
  element('approval-text').textContent = `#${approval.id} · ${approval.content}`;
  dialog.returnValue = 'cancel';
  dialog.showModal();
  await new Promise<void>(resolve => dialog.addEventListener('close', () => resolve(), { once: true }));
  await api('/approvals/respond', { token: approval.token, approved: dialog.returnValue === 'approve' });
  await loadMemories();
}

function taskResult(value: unknown): string {
  if (typeof value === 'string') return value;
  if (typeof value === 'object' && value) {
    if ('message' in value) return String(value.message);
    if ('state' in value && value.state === 'verified' && 'action' in value) {
      const action = String(value.action);
      if (action === 'ensure_end' && 'moved' in value) {
        return value.moved ? 'Đã đưa con trỏ về cuối' : 'Con trỏ đã ở cuối, bỏ qua bước di chuyển';
      }
      return `Đã xác minh · ${editorLabels[action] ?? action}`;
    }
    if ('state' in value && value.state === 'failed' && 'code' in value) {
      const explanations: Record<string, string> = {
        focus_lost: 'Ô soạn thảo mất focus',
        target_changed: 'Cửa sổ đích đã thay đổi',
        editor_changed: 'Ô soạn thảo không còn khả dụng',
        verification_failed: 'Không xác minh được kết quả',
        editor_denied: 'Quyền điều khiển đã thay đổi',
        workflow_timeout: 'Đã hết thời gian thực thi',
      };
      const code = String(value.code);
      return `Dừng tại bước lỗi · ${explanations[code] ?? code}`;
    }
  }
  return '';
}

async function loadTasks(): Promise<void> {
  const workflowId = editorWorkflowId;
  const history = await api<Task[]>('/tasks');
  if (workflowId && workflowId === editorWorkflowId &&
      !history.some(task => task.id === workflowId && task.status === 'running')) {
    editorWorkflowId = null;
    renderComputerAvatarState();
  }
  const host = element('tasks');
  host.replaceChildren();
  for (const task of history.slice(0, 4)) {
    const row = document.createElement('div');
    row.className = 'record';
    const label: Record<string, string> = {
      running: 'Đang chạy', cancelled: 'Đã hủy', completed: 'Hoàn tất', failed: 'Có lỗi', interrupted: 'Bị gián đoạn',
    };
    row.textContent = [label[task.status] ?? task.status, ...task.results.map(item => taskResult(item.result)).filter(Boolean)].join('\n');
    if (task.status === 'running') {
      const stop = document.createElement('button');
      stop.type = 'button';
      stop.textContent = 'Dừng';
      stop.onclick = () => void api('/tasks/cancel', { id: task.id }).then(loadTasks).catch(report);
      row.append(stop);
    }
    host.append(row);
  }
  window.clearTimeout(poll);
  if (history.some(task => task.status === 'running')) {
    poll = window.setTimeout(() => void loadTasks().catch(report), 750);
  }
}

async function listMicrophones(): Promise<void> {
  if (!navigator.mediaDevices?.enumerateDevices) return;
  const current = microphone.value;
  const devices = (await navigator.mediaDevices.enumerateDevices()).filter(device => device.kind === 'audioinput');
  microphone.replaceChildren(new Option('Thiết bị mặc định', ''));
  devices.forEach((device, index) => microphone.add(new Option(device.label || `Micro ${index + 1}`, device.deviceId)));
  microphone.value = current || '';
}

function releaseCapture(): void {
  window.clearTimeout(audioTimer);
  if (recording?.state === 'recording') recording.stop();
  recording = null;
  audioStream?.getTracks().forEach(track => track.stop());
  audioStream = undefined;
  record.textContent = 'Micro';
  record.disabled = false;
  cancelVoice.hidden = true;
}

async function asBase64(audio: Blob): Promise<string> {
  const reader = new FileReader();
  return await new Promise((resolve, reject) => {
    reader.onerror = reject;
    reader.onload = () => resolve(String(reader.result).split(',')[1] ?? '');
    reader.readAsDataURL(audio);
  });
}

async function startCapture(): Promise<void> {
  if (transcribing) return;
  if (recording) { releaseCapture(); return; }
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder?.isTypeSupported('audio/webm;codecs=opus')) {
    throw new Error('Trình hiển thị này chưa hỗ trợ thu âm WebM.');
  }
  const generation = ++voiceGeneration;
  stopSpeech.click();
  record.disabled = true;
  cancelVoice.hidden = false;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: microphone.value ? { deviceId: { exact: microphone.value } } : true,
    });
    if (generation !== voiceGeneration || document.hidden) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    audioStream = stream;
    const recorder = new MediaRecorder(stream, { mimeType: 'audio/webm;codecs=opus', audioBitsPerSecond: 64000 });
    recording = recorder;
    const chunks: Blob[] = [];
    recorder.ondataavailable = ({ data }) => { if (data.size) chunks.push(data); };
    recorder.onerror = () => { voiceGeneration++; releaseCapture(); report('Không thể thu âm trên thiết bị này.'); };
    recorder.onstop = () => {
      if (generation !== voiceGeneration || !chunks.length) return;
      transcribing = true;
      record.disabled = true;
      cancelVoice.hidden = false;
      viewState('Đang nhận dạng', 'transcribing');
      void asBase64(new Blob(chunks, { type: 'audio/webm' }))
        .then(audio => api<{ text: string }>('/voice/transcribe', { audio }))
        .then(result => {
          if (generation !== voiceGeneration) return;
          if (result.text) { prompt.value = result.text; prompt.focus(); }
          else { feedback.textContent = 'Không tìm thấy lời nói trong bản thu.'; }
          viewState('Sẵn sàng', 'idle');
        })
        .catch(error => { if (generation === voiceGeneration) { report(error); viewState('Voice chưa sẵn sàng', 'error'); } })
        .finally(() => {
          transcribing = false;
          record.disabled = false;
          cancelVoice.hidden = true;
        });
    };
    recorder.start();
    audioTimer = window.setTimeout(releaseCapture, 15_000);
    record.textContent = 'Kết thúc thu';
    viewState('Đang nghe', 'listening');
    await listMicrophones();
  } catch (error) {
    releaseCapture();
    throw error;
  } finally {
    if (!transcribing) record.disabled = false;
  }
}

element('chat-form').addEventListener('submit', event => void submitChat(event as SubmitEvent));
prompt.addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    element<HTMLFormElement>('chat-form').requestSubmit();
  }
});
cancelChat.onclick = () => {
  if (!activeChat) return;
  cancelChat.disabled = true;
  void api('/chat/cancel', { id: activeChat }).then(() => {
    if (pendingChat) viewState('Đang dừng', 'idle');
  }).catch(report);
};
element('reconnect').onclick = () => void connect();
element('overlay').onclick = () => void native('set_overlay', { visible: true }).catch(report);
element('open-main').onclick = () => void native('open_main').catch(report);
element('settings-button').onclick = () => {
  settings.showModal();
  element('settings-button').setAttribute('aria-expanded', 'true');
  settingsFeedback.textContent = '';
  void listMicrophones().catch(() => { settingsFeedback.textContent = 'Danh sách micro chưa sẵn sàng.'; });
  void native<boolean>('startup_status').then(value => { startup.checked = value; }).catch(() => {});
};
settings.onclose = () => element('settings-button').setAttribute('aria-expanded', 'false');
element('provider-form').addEventListener('submit', event => {
  event.preventDefault();
  const endpoint = element<HTMLInputElement>('ollama-endpoint').value;
  const model = element<HTMLInputElement>('ollama-model').value;
  void api<Settings>('/settings', { endpoint, model }).then(refreshOllama)
    .then(() => { settingsFeedback.textContent = 'Đã lưu kết nối Ollama.'; })
    .catch(error => { settingsFeedback.textContent = messageOf(error); });
});
element('voice-settings').addEventListener('submit', event => {
  event.preventDefault();
  const input = element<HTMLInputElement>('whisper-path');
  void api<Settings>('/settings', { stt_model: input.value }).then(prefs => {
    input.value = prefs.stt_model;
    settingsFeedback.textContent = 'Đã lưu thư mục model giọng nói.';
  }).catch(error => { settingsFeedback.textContent = messageOf(error); });
});
presence.onchange = () => {
  void api<Settings>('/settings', { presence: presence.value }).then(async prefs => {
    await native('set_overlay', { visible: prefs.presence === 'overlay' });
    if (prefs.presence === 'tray') settingsFeedback.textContent = 'Đóng cửa sổ để ẩn JARVIS về khay hệ thống.';
  }).catch(error => { settingsFeedback.textContent = messageOf(error); });
};
avatarMode.onchange = () => {
  void api<Settings>('/settings', { avatar: avatarMode.value }).then(prefs => configureAvatar(prefs.avatar))
    .catch(error => { settingsFeedback.textContent = messageOf(error); });
};
avatarFile.onchange = () => {
  const file = avatarFile.files?.[0];
  if (!file) return;
  if (file.size > 32 * 1024 * 1024) { report('Chọn tệp avatar dưới 32 MB.'); return; }
  const generation = ++avatarRequest;
  modelLoaded?.dispose();
  modelLoaded = null;
  const staging = document.createElement('div');
  staging.className = 'avatar-view';
  staging.dataset.state = modelView.dataset.state;
  void import('./avatar').then(adapter => avatarMode.value === '3d'
    ? adapter.vrmAvatar(file, staging) : adapter.imageAvatar(file, staging)).then(avatar => {
    if (generation !== avatarRequest) { avatar.dispose(); return; }
    staging.dataset.state = modelView.dataset.state;
    staging.dataset.computerState = modelView.dataset.computerState;
    modelView.replaceChildren(staging);
    modelLoaded = avatar;
  }).catch(error => { if (generation === avatarRequest) report(error); });
};
startup.onchange = () => {
  const wanted = startup.checked;
  void native('set_startup', { enabled: wanted }).catch(error => {
    startup.checked = !wanted;
    settingsFeedback.textContent = messageOf(error);
  });
};
function resetObservation(): void {
  observationRevision++;
  observingWindow = false;
  renderComputerAvatarState();
  editorCapture = null;
  editorForm.hidden = true;
  observationStatus.textContent = '';
  observationImage.removeAttribute('src');
  observationImage.hidden = true;
  observationControls.replaceChildren();
  clearObservation.hidden = true;
  observeWindow.disabled = !backendReady || observationPanel.hidden;
}

function setObservationSettings(prefs: Settings): void {
  observationEnabled.checked = prefs.observation !== 'off';
  editorEnabled.checked = prefs.observation === 'assist';
  editorAllowed = editorEnabled.checked;
  stopEditorAction.hidden = isOverlay || !toolsAvailable || !editorAllowed;
  observationExclusions.value = prefs.observation_excluded_apps;
  observationPanel.hidden = isOverlay || !toolsAvailable || !observationEnabled.checked;
  resetObservation();
}

element('observation-settings').hidden = isOverlay;
editorEnabled.onchange = () => { if (editorEnabled.checked) observationEnabled.checked = true; };
element('observation-settings').addEventListener('submit', event => {
  event.preventDefault();
  resetObservation();
  void api<Settings>('/settings', {
    observation: !observationEnabled.checked ? 'off' : editorEnabled.checked ? 'assist' : 'observe_only',
    observation_excluded_apps: observationExclusions.value,
  }).then(prefs => {
    setObservationSettings(prefs);
    settingsFeedback.textContent = 'Đã lưu quyền quan sát.';
  }).catch(error => { settingsFeedback.textContent = messageOf(error); });
});

clearObservation.onclick = resetObservation;
element('observation-form').addEventListener('submit', event => {
  event.preventDefault();
  const executable = element<HTMLInputElement>('observation-app').value.trim();
  if (!executable || observeWindow.disabled) return;
  resetObservation();
  const revision = observationRevision;
  observeWindow.disabled = true;
  clearObservation.hidden = false;
  clearObservation.textContent = 'Hủy quan sát';
  observationStatus.textContent = 'Chuyển sang cửa sổ đã chọn trong 3 giây. JARVIS sẽ chụp một lần.';
  window.setTimeout(() => {
    if (revision !== observationRevision) return;
    observingWindow = true;
    renderComputerAvatarState();
    observationStatus.textContent = 'Đang quan sát cửa sổ…';
    clearObservation.textContent = 'Bỏ qua kết quả';
    void api<{ result: Observation }>('/tools', { name: 'observe_window', argument: executable })
      .then(({ result }) => {
        if (revision !== observationRevision) return;
        const target = result.active_window;
        editorCapture = editorAllowed && result.native_editor && target.executable === 'notepad.exe'
          ? result.capture_id : null;
        editorForm.hidden = !editorCapture;
        const details = result.uia_status === 'unavailable' ? ' · UI Automation không khả dụng'
          : result.uia_status === 'limited' ? ' · Danh sách điều khiển được giới hạn' : '';
        observationStatus.textContent = `${target.title || target.executable} · ${result.monitor_id} · ${result.screen_width} × ${result.screen_height}${details}`;
        if (result.image.mime === 'image/jpeg') {
          observationImage.src = `data:image/jpeg;base64,${result.image.base64}`;
          observationImage.hidden = false;
        }
        for (const control of result.controls) {
          const item = document.createElement('li');
          item.textContent = [control.type, control.name, control.focused ? 'đang chọn' : '',
            control.enabled ? '' : 'bị vô hiệu hóa'].filter(Boolean).join(' · ');
          observationControls.append(item);
        }
        window.setTimeout(() => {
          if (revision === observationRevision) resetObservation();
        }, 60000);
      }).catch(error => {
        if (revision === observationRevision) observationStatus.textContent = messageOf(error);
      }).finally(() => {
        if (revision !== observationRevision) return;
        observeWindow.disabled = false;
        observingWindow = false;
        renderComputerAvatarState();
        clearObservation.textContent = 'Xóa bản xem trước';
      });
  }, 3000);
});
const editorLabels: Record<string, string> = {
  click: 'Bấm một lần vào ô soạn thảo',
  press_end: 'Đưa con trỏ về cuối văn bản',
  type_text: 'Thêm văn bản vào cuối',
  append_note: 'Chuyển con trỏ đến cuối, xác minh, rồi thêm văn bản',
  delegated_append: 'Chỉ di chuyển con trỏ nếu cần, rồi thêm đoạn văn bản đã duyệt',
};

function actionNeedsText(action: string): boolean {
  return action === 'type_text' || action === 'append_note' || action === 'delegated_append';
}

editorAction.onchange = () => { editorText.hidden = !actionNeedsText(editorAction.value); };
stopEditorAction.onclick = () => {
  editorRevision++;
  editorPending = false;
  editorActivity = null;
  editorWorkflowId = null;
  renderComputerAvatarState();
  editorCapture = null;
  editorForm.hidden = true;
  editorText.value = '';
  if (editorApproval.open) editorApproval.close('cancel');
  void api('/computer-use/stop', {}).then(() => {
    editorResult.textContent = 'Đã yêu cầu dừng. Hãy quan sát lại trước khi tiếp tục.';
  }).catch(error => { editorResult.textContent = messageOf(error); });
};

editorForm.addEventListener('submit', event => {
  event.preventDefault();
  if (!editorCapture || !editorAllowed || editorPending) return;
  const action = editorAction.value;
  const text = actionNeedsText(action) ? editorText.value : '';
  const capture = editorCapture;
  const revision = ++editorRevision;
  editorPending = true;
  editorResult.textContent = '';
  void (async () => {
    const approved = await api<EditorApproval>('/approvals/editor', { capture_id: capture, action, text });
    if (revision !== editorRevision) return;
    element('editor-approval-target').textContent = approved.scope
      ? `${approved.window} · ${approved.scope.application} · tối đa ${approved.scope.duration_seconds} giây`
      : approved.window;
    element('editor-approval-preview').textContent =
      `${editorLabels[approved.action] ?? ''}${actionNeedsText(approved.action) ? ` · ${approved.text}` : ''}`;
    element('editor-approval-impact').textContent = actionNeedsText(approved.action)
      ? 'Sửa văn bản đang mở. Có thể hoàn tác trong Notepad. JARVIS sẽ không lưu tệp.'
      : 'Chỉ thay đổi vị trí con trỏ hoặc vùng chọn trong Notepad.';
    editorApproval.returnValue = 'cancel';
    editorActivity = 'reviewing';
    renderComputerAvatarState();
    editorApproval.showModal();
    await new Promise<void>(resolve => editorApproval.addEventListener('close', () => resolve(), { once: true }));
    element('editor-approval-preview').textContent = '';
    if (revision !== editorRevision) return;
    if (editorApproval.returnValue !== 'approve') {
      await api('/approvals/editor/respond', { token: approved.token, approved: false });
      editorResult.textContent = 'Đã từ chối thao tác.';
      return;
    }
    editorText.value = '';
    editorCapture = null;
    editorForm.hidden = true;
    editorResult.textContent = 'Chuyển về Notepad trong 3 giây.';
    await new Promise(resolve => window.setTimeout(resolve, 3000));
    if (revision !== editorRevision) return;
    editorActivity = 'acting';
    renderComputerAvatarState();
    editorResult.textContent = 'Đang thao tác và xác minh…';
    const result = await api<{ id?: string }>('/approvals/editor/respond', { token: approved.token, approved: true });
    if (revision !== editorRevision) return;
    if (result.id) {
      editorWorkflowId = result.id;
      editorResult.textContent = 'Đã chuyển workflow vào Chẩn đoán để theo dõi từng bước.';
      await loadTasks();
    } else {
      editorResult.textContent = 'Đã xác minh thao tác. Quan sát lại để tiếp tục.';
    }
  })().catch(error => {
    if (revision === editorRevision) {
      editorWorkflowId = null;
      editorResult.textContent = messageOf(error);
    }
  }).finally(() => {
    if (revision === editorRevision) {
      editorPending = false;
      editorActivity = null;
      renderComputerAvatarState();
    }
  });
});

element('memory-form').addEventListener('submit', event => {
  event.preventDefault();
  const input = element<HTMLInputElement>('memory');
  if (!input.value.trim()) return;
  void api('/memories', { content: input.value }).then(() => { input.value = ''; return loadMemories(); }).catch(report);
});
element('memory-import-form').addEventListener('submit', event => {
  event.preventDefault();
  void importMemories();
});
element('diagnostics').onclick = () => { void api('/tasks', { name: 'diagnostics' }).then(loadTasks).catch(report); };
element('workflow-form').addEventListener('submit', event => {
  event.preventDefault();
  const goal = element<HTMLInputElement>('workflow-goal');
  const button = element<HTMLFormElement>('workflow-form').querySelector('button');
  if (!goal.value.trim() || !button || button.disabled || !toolsAvailable) return;
  button.disabled = true;
  void api<{ token: string; steps: string[] }>('/tasks/plan', { goal: goal.value }).then(async plan => {
    const dialog = element<HTMLDialogElement>('workflow-approval');
    const steps = element('workflow-steps');
    const labels: Record<string, string> = {
      system_info: 'Đọc thông tin hệ thống',
      ollama_status: 'Kiểm tra model và kết nối Ollama',
      memory_count: 'Đếm các ghi nhớ đã lưu',
    };
    steps.replaceChildren(...plan.steps.map(step => {
      const item = document.createElement('li');
      item.textContent = labels[step] ?? step;
      return item;
    }));
    dialog.returnValue = 'cancel';
    dialog.showModal();
    await new Promise<void>(resolve => dialog.addEventListener('close', () => resolve(), { once: true }));
    await api('/tasks/approve', { token: plan.token, approved: dialog.returnValue === 'approve' });
    await loadTasks();
  }).catch(report).finally(() => { button.disabled = false; });
});
const toolKind = element<HTMLSelectElement>('tool-kind');
const toolArgument = element<HTMLInputElement>('tool-argument');
toolKind.onchange = () => {
  const hints: Record<string, string> = {
    open_app: 'Ví dụ: notepad', web_search: 'Từ khóa gửi sang trình duyệt', read_document: 'Đường dẫn đầy đủ',
  };
  toolArgument.placeholder = hints[toolKind.value] ?? '';
  toolArgument.value = '';
};
element('tool-form').addEventListener('submit', event => {
  event.preventDefault();
  if (!toolsAvailable || !toolArgument.value.trim()) return;
  const result = element('tool-result');
  result.textContent = '';
  void api<{ result: unknown }>('/tools', { name: toolKind.value, argument: toolArgument.value })
    .then(reply => { result.textContent = taskResult(reply.result); })
    .catch(error => { result.textContent = messageOf(error); });
});
record.onclick = () => void startCapture().catch(report);
cancelVoice.onclick = () => { voiceGeneration++; releaseCapture(); viewState('Đã hủy', 'idle'); };
stopSpeech.onclick = () => { window.speechSynthesis?.cancel(); stopSpeech.hidden = true; };
speak.onchange = () => { if (!speak.checked) stopSpeech.click(); };
document.addEventListener('visibilitychange', () => {
  if (document.hidden) { voiceGeneration++; releaseCapture(); stopSpeech.click(); }
  else if (!pendingChat && backendReady) {
    void api<Message[]>('/history').then(renderHistory).catch(report);
    if (isOverlay) {
      void api<Settings>('/settings').then(prefs => applyAvatarPreference(prefs.avatar)).catch(report);
    }
  }
});
window.addEventListener('pagehide', () => modelLoaded?.dispose());
send.disabled = true;
if (isOverlay) {
  document.body.classList.add('overlay');
  element('open-main').hidden = false;
  document.querySelector('.chat-header')?.after(avatarPanel);
}
void connect();
