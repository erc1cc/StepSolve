// Runs on the audio thread: turns the microphone's samples into the 16 kHz, 16-bit mono
// audio the server expects, and posts it in 100 ms pieces. Averaging the samples that
// fall into each output sample also filters out most of what 16 kHz can't carry.
class Pcm extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / 16000;
    this.sum = 0;
    this.count = 0;
    this.position = 0;
    this.out = new Int16Array(1600);
    this.filled = 0;
    // The page asks for what is left before it says it has finished.
    this.port.onmessage = () => {
      this.port.postMessage(this.out.slice(0, this.filled).buffer);
      this.filled = 0;
      this.port.postMessage("flushed");
    };
  }

  process([input]) {
    const samples = input[0];
    if (!samples) return true;
    for (const s of samples) {
      this.sum += s;
      this.count += 1;
      this.position += 1;
      if (this.position < this.step) continue;
      this.position -= this.step;
      const v = Math.max(-1, Math.min(1, this.sum / this.count));
      this.out[this.filled++] = v < 0 ? v * 32768 : v * 32767;
      this.sum = 0;
      this.count = 0;
      if (this.filled === this.out.length) {
        this.port.postMessage(this.out.slice().buffer);
        this.filled = 0;
      }
    }
    return true;
  }
}
registerProcessor("pcm", Pcm);
