import type { ReadProblem } from "./capture";

/** Saying a problem: the microphone, streamed to the server while the student talks (phase 8). */

export const MAX_SECONDS = 30;

export type VoiceEvents = {
  /** The microphone is on: start talking. */
  onListening: () => void;
  onHeard: (heard: string) => void;
  onDone: (problems: ReadProblem[], heard: string) => void;
  onError: (message: string) => void;
};

export type Recording = {
  /** Finished talking: read what was said. */
  stop: () => void;
  /** Never mind. No more events follow. */
  cancel: () => void;
};

export function microphoneError(e: unknown): string {
  const name = e instanceof Error ? e.name : "";
  if (name === "NotAllowedError") return "The microphone is blocked. Allow it in your browser's site settings, then try again.";
  if (name === "NotFoundError") return "No microphone found. Connect one, or type the problem.";
  return "The microphone couldn't be started. Try again, or type the problem.";
}

export type VoiceMessage =
  | { type: "ready" }
  | { type: "partial"; heard: string }
  | { type: "done"; heard: string; problems: ReadProblem[] }
  | { type: "error"; message: string };

export function parseMessage(data: unknown): VoiceMessage | null {
  try {
    const m = JSON.parse(String(data)) as VoiceMessage;
    return typeof m?.type === "string" ? m : null;
  } catch {
    return null;
  }
}

export function startVoice(events: VoiceEvents): Recording {
  const DROPPED = "The connection dropped. Try again.";
  let over = false;
  let stopping = false;
  let ready = false;
  let ws: WebSocket | null = null;
  let stream: MediaStream | null = null;
  let audio: AudioContext | null = null;
  let node: AudioWorkletNode | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const waiting: (ArrayBuffer | string)[] = []; // said before the connection was ready

  function microphoneOff() {
    clearTimeout(timer);
    stream?.getTracks().forEach((t) => t.stop());
    stream = null;
    void audio?.close().catch(() => {});
    audio = null;
  }

  function finish(report?: () => void) {
    if (over) return;
    over = true;
    microphoneOff();
    ws?.close();
    report?.();
  }

  function send(data: ArrayBuffer | string) {
    if (ready && ws?.readyState === WebSocket.OPEN) ws.send(data);
    else waiting.push(data);
  }

  function connect() {
    const url = new URL("/api/read/voice", window.location.href);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(url);
    ws.onmessage = (e) => {
      const m = parseMessage(e.data);
      if (over || !m) return;
      if (m.type === "ready") {
        ready = true;
        for (const data of waiting.splice(0)) send(data);
      } else if (m.type === "partial") events.onHeard(m.heard);
      else if (m.type === "done") finish(() => events.onDone(m.problems, m.heard));
      else if (m.type === "error") finish(() => events.onError(m.message));
    };
    ws.onclose = () => finish(() => events.onError(DROPPED));
  }

  function stop() {
    if (over || stopping) return;
    stopping = true;
    if (!node) return finish(() => events.onError("Nothing was recorded. Try again."));
    node.port.postMessage("flush"); // the last piece, then "stop"
  }

  async function begin() {
    if (!navigator.mediaDevices?.getUserMedia || typeof AudioWorkletNode === "undefined") {
      return finish(() => events.onError("This browser can't record here. Type the problem instead."));
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      if (over) return microphoneOff(); // cancelled while the browser was asking
      audio = new AudioContext();
      await audio.audioWorklet.addModule("/pcm-worklet.js");
      if (over || !audio || !stream) return microphoneOff();
      node = new AudioWorkletNode(audio, "pcm", { numberOfOutputs: 0 });
      node.port.onmessage = (e: MessageEvent<ArrayBuffer | "flushed">) => {
        if (over) return;
        if (e.data === "flushed") {
          send("stop");
          microphoneOff();
        } else if (e.data.byteLength) send(e.data);
      };
      connect();
      audio.createMediaStreamSource(stream).connect(node);
      await audio.resume();
      timer = setTimeout(stop, MAX_SECONDS * 1000);
      events.onListening();
    } catch (e) {
      finish(() => events.onError(microphoneError(e)));
    }
  }

  void begin();
  return {
    stop,
    cancel: () => {
      if (ready && ws?.readyState === WebSocket.OPEN) ws.send("cancel");
      finish();
    },
  };
}
