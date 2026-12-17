export type AudioMode = 'microphone' | 'beat';

const clamp01 = (v: number): number => Math.min(1, Math.max(0, v));

/**
 * 音量表：驱动人物口型 / 板书节奏 / 波形类动画。
 *
 * - `enableMic()`：getUserMedia + AnalyserNode，输出平滑 RMS level ∈ [0,1]；
 * - 失败或关闭时自动回落到固定节拍（约 100 BPM 的平滑脉冲）；
 * - 每帧调用 `update(dt, time)`（main.ts 已接到 stage.onFrame 上）；
 * - `M` 键（core/director.ts）在两种模式间切换。
 */
export class AudioMeter {
  /** 固定节拍 fallback 的 BPM（默认 100） */
  bpm = 100;

  onModeChange: ((mode: AudioMode) => void) | null = null;

  private mode: AudioMode = 'beat';
  private audioCtx: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private stream: MediaStream | null = null;
  private micData = new Uint8Array(0);
  private beatTime = 0;
  private smooth = 0;

  /** 平滑后的音量 0..1 */
  get level(): number {
    return this.smooth;
  }

  get currentMode(): AudioMode {
    return this.mode;
  }

  /** 尝试打开麦克风（必须在用户手势里调用，浏览器才允许）。 */
  async enableMic(): Promise<boolean> {
    if (this.mode === 'microphone') return true;
    if (!navigator.mediaDevices?.getUserMedia) {
      console.warn('[audio] getUserMedia 不可用，保持固定节拍');
      return false;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: true },
      });
      const ctx = new AudioContext();
      await ctx.resume().catch(() => undefined);
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      analyser.smoothingTimeConstant = 0.5;
      source.connect(analyser);

      this.stream = stream;
      this.audioCtx = ctx;
      this.analyser = analyser;
      this.micData = new Uint8Array(analyser.fftSize);
      this.mode = 'microphone';
      this.onModeChange?.(this.mode);
      return true;
    } catch (err) {
      console.warn('[audio] 麦克风不可用，回落固定节拍：', err);
      this.setMode('beat');
      return false;
    }
  }

  disableMic(): void {
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    void this.audioCtx?.close().catch(() => undefined);
    this.audioCtx = null;
    this.analyser = null;
    this.micData = new Uint8Array(0);
    this.setMode('beat');
  }

  /** M 键入口：mic ⇄ beat 切换，返回切换后的模式。 */
  async toggle(): Promise<AudioMode> {
    if (this.mode === 'microphone') {
      this.disableMic();
      return this.mode;
    }
    await this.enableMic();
    return this.mode;
  }

  update(dt: number, time: number): void {
    let target: number;
    if (this.mode === 'microphone' && this.analyser && this.micData.length > 0) {
      this.analyser.getByteTimeDomainData(this.micData);
      let sum = 0;
      for (let i = 0; i < this.micData.length; i += 1) {
        const v = (this.micData[i] - 128) / 128;
        sum += v * v;
      }
      const rms = Math.sqrt(sum / this.micData.length);
      target = clamp01((rms * 5 - 0.05) / 0.95);
    } else {
      this.beatTime += dt;
      const phase = ((this.beatTime * this.bpm) / 60) % 1;
      const pulse = Math.exp(-4.5 * phase);
      target = clamp01(0.16 + 0.55 * pulse + 0.06 * Math.sin(time * 0.7));
    }
    const rate = target > this.smooth ? 16 : 5;
    this.smooth += (target - this.smooth) * Math.min(1, dt * rate);
  }

  dispose(): void {
    this.disableMic();
    this.onModeChange = null;
  }

  private setMode(mode: AudioMode): void {
    if (this.mode === mode) return;
    this.mode = mode;
    this.onModeChange?.(mode);
  }
}
