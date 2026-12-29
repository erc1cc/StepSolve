import { readSpeech, type ReadProblem } from "./capture";

/**
 * Saying a problem. Chrome, Edge and Safari turn speech into words themselves, and the server
 * only writes the words as math (phase 11). In any other browser the microphone is streamed
 * to the server (phase 8), if it has a speech service to pass it to.
 */

export const MAX_SECONDS = 30;

export type VoiceEvents = {
  /** The microphone is on: start talking. */
  onListening: () => void;
  onHeard: (heard: string) => void;
  /** The microphone is off, and the words are being read as math. */
  onThinking: () => void;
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
  const Recognizer = browserRecognizer();
  return Recognizer ? startBrowserVoice(Recognizer, events) : startServerVoice(events);
}

/* ------------------------------------------------- the browser's own speech recognition */

type Heard = { results: ArrayLike<ArrayLike<{ transcript: string }>> };

/** The part of the Web Speech API used here; TypeScript's own types don't include it. */
export type SpeechRecognizer = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onstart: (() => void) | null;
  onresult: ((e: Heard) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
};
type RecognizerClass = new () => SpeechRecognizer;

function browserRecognizer(): RecognizerClass | undefined {
  const w = window as { SpeechRecognition?: RecognizerClass; webkitSpeechRecognition?: RecognizerClass };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition;
}

export const NOTHING_HEARD = "Didn't catch that. Check your microphone, then try again.";

export function speechError(code: string): string {
  if (code === "not-allowed") return microphoneError(Object.assign(new Error(), { name: "NotAllowedError" }));
  if (code === "audio-capture") return microphoneError(Object.assign(new Error(), { name: "NotFoundError" }));
  if (code === "service-not-allowed") {
    return "Speech recognition is turned off. On a Mac, turn on Dictation in System Settings, or type the problem.";
  }
  if (code === "network") return "This browser's speech service didn't answer. Try Chrome, Edge or Safari, or type the problem.";
  return "Speech recognition stopped. Try again, or type the problem.";
}

/** Everything heard so far: each piece's best guess, in order. */
export function wordsOf(results: Heard["results"]): string {
  return Array.from(results, (r) => r[0]?.transcript ?? "")
    .join(" ")
    .replace(/\s+/g, " ")
    .trim();
}

const LAST_WORDS_MS = 3000; // after stop(), some browsers never say they have ended

export function startBrowserVoice(
  Recognizer: RecognizerClass,
  events: VoiceEvents,
  read: typeof readSpeech = readSpeech,
): Recording {
  let over = false;
  let reading = false;
  let stopping = false;
  let heard = "";
  let timer: ReturnType<typeof setTimeout> | undefined;
  const ctrl = new AbortController();
  const rec = new Recognizer();
  rec.lang = "en-US";
  rec.continuous = true;
  rec.interimResults = true;

  function finish(report?: () => void) {
    if (over) return;
    over = true;
    clearTimeout(timer);
    ctrl.abort();
    try {
      rec.abort();
    } catch {
      /* it never started */
    }
    report?.();
  }

  async function readWords() {
    if (over || reading) return;
    reading = true;
    clearTimeout(timer);
    if (!heard) return finish(() => events.onError(NOTHING_HEARD));
    if (!stopping) events.onThinking(); // it ended by itself, after a silence
    try {
      const r = await read(heard, ctrl.signal);
      finish(() => (r.ok ? events.onDone(r.problems, heard) : events.onError(r.message)));
    } catch {
      /* cancelled */
    }
  }

  function stop() {
    if (over || reading || stopping) return;
    stopping = true;
    events.onThinking();
    clearTimeout(timer);
    timer = setTimeout(() => void readWords(), LAST_WORDS_MS);
    rec.stop();
  }

  rec.onstart = () => {
    if (over || stopping) return;
    timer = setTimeout(stop, MAX_SECONDS * 1000);
    events.onListening();
  };
  rec.onresult = (e) => {
    if (over || reading) return;
    heard = wordsOf(e.results);
    events.onHeard(heard);
  };
  rec.onerror = (e) => {
    // Silence, or our own abort(): onend follows and says what there is to say.
    if (reading || e.error === "no-speech" || e.error === "aborted") return;
    finish(() => events.onError(speechError(e.error)));
  };
  rec.onend = () => void readWords();
  try {
    rec.start();
  } catch {
    queueMicrotask(() => finish(() => events.onError(speechError(""))));
  }
  return { stop, cancel: () => finish() };
}

/* ------------------------------------------------------- streamed to the server instead */

function startServerVoice(events: VoiceEvents): Recording {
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
    events.onThinking();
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
