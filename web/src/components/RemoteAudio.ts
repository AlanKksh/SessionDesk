/**
 * Plays the sound of one remote session (one tab). Chunks arrive as
 * [u32 rate][u8 channels][16-bit little-endian PCM] and are queued back to back
 * with a small cushion against network jitter. Each tab has its own volume.
 */
const CUSHION = 0.08; // seconds of sound kept ahead (smooths small network delays)
const MAX_DELAY = 0.4; // if we fall this much behind, drop the backlog (stay live)

export class RemoteAudio {
  private ctx: AudioContext | null = null;
  private gain: GainNode | null = null;
  private next = 0;
  private volume = 1;

  private ensure(): AudioContext | null {
    if (!this.ctx) {
      try {
        this.ctx = new AudioContext({ latencyHint: "interactive" });
        this.gain = this.ctx.createGain();
        this.gain.gain.value = this.volume;
        this.gain.connect(this.ctx.destination);
      } catch {
        return null;
      }
    }
    if (this.ctx.state === "suspended") void this.ctx.resume().catch(() => undefined);
    return this.ctx;
  }

  /** Browsers start sound only after a click/key: call this on user actions. */
  unlock(): void {
    this.ensure();
  }

  setVolume(v: number): void {
    this.volume = Math.max(0, Math.min(1, v));
    // Perceived loudness: a curve feels more natural than a straight line.
    if (this.gain && this.ctx) this.gain.gain.setTargetAtTime(this.volume ** 2, this.ctx.currentTime, 0.02);
  }

  play(buf: ArrayBuffer, offset: number): void {
    const ctx = this.ensure();
    if (!ctx || !this.gain) return;
    const view = new DataView(buf, offset);
    const rate = view.getUint32(0);
    const channels = view.getUint8(4) || 1;
    const pcm = new Int16Array(buf.slice(offset + 5));
    const frames = Math.floor(pcm.length / channels);
    if (!frames || rate < 3000) return;
    const audio = ctx.createBuffer(channels, frames, rate);
    for (let c = 0; c < channels; c++) {
      const out = audio.getChannelData(c);
      for (let i = 0; i < frames; i++) out[i] = pcm[i * channels + c] / 32768;
    }
    const now = ctx.currentTime;
    if (this.next < now + 0.01 || this.next > now + MAX_DELAY) this.next = now + CUSHION;
    const src = ctx.createBufferSource();
    src.buffer = audio;
    src.connect(this.gain);
    src.start(this.next);
    this.next += audio.duration;
  }

  close(): void {
    void this.ctx?.close().catch(() => undefined);
    this.ctx = null;
    this.gain = null;
  }
}
