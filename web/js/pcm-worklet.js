// =============================================================================
// Runs on the browser's audio thread (an AudioWorklet): turns the class's audio into what Transcribe wants -
// 16-bit PCM, mono, at the AudioContext's 16 kHz - and hands it over in ~100 ms chunks (1,600 samples).
// =============================================================================
const CHUNK = 1600;

class PcmWorklet extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buffer = new Int16Array(CHUNK);
    this.filled = 0;
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];                // already mixed down to one channel
    if (channel) {
      for (let i = 0; i < channel.length; i += 1) {
        const s = Math.max(-1, Math.min(1, channel[i]));
        this.buffer[this.filled] = s < 0 ? s * 0x8000 : s * 0x7fff;
        this.filled += 1;
        if (this.filled === CHUNK) {
          this.port.postMessage(this.buffer.buffer, [this.buffer.buffer]);   // hand over, don't copy
          this.buffer = new Int16Array(CHUNK);
          this.filled = 0;
        }
      }
    }
    return true;                                                  // keep running until the page stops us
  }
}

registerProcessor("pcm-worklet", PcmWorklet);
