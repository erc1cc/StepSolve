import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  MAX_SECONDS,
  microphoneError,
  NOTHING_HEARD,
  parseMessage,
  startBrowserVoice,
  type SpeechRecognizer,
} from "./voice";

it("explains why the microphone didn't start", () => {
  const named = (name: string) => Object.assign(new Error("x"), { name });
  expect(microphoneError(named("NotAllowedError"))).toContain("blocked");
  expect(microphoneError(named("NotFoundError"))).toContain("No microphone");
  expect(microphoneError("odd")).toContain("couldn't be started");
});

it("ignores messages it doesn't understand", () => {
  expect(parseMessage('{"type":"partial","heard":"x"}')).toEqual({ type: "partial", heard: "x" });
  for (const bad of ["", "null", "3", "{}", "<html>"]) expect(parseMessage(bad)).toBeNull();
});

describe("the browser's speech recognition", () => {
  let rec: SpeechRecognizer & { calls: string[] };
  class Fake {
    lang = "";
    continuous = false;
    interimResults = false;
    onstart = null;
    onresult = null;
    onerror = null;
    onend = null;
    calls: string[] = [];
    constructor() {
      rec = this;
    }
    start = () => void this.calls.push("start");
    stop = () => void this.calls.push("stop");
    abort = () => void this.calls.push("abort");
  }
  const problems = [{ latex: "x+1", ok: true }];
  const say = (...pieces: string[]) => rec.onresult?.({ results: pieces.map((transcript) => [{ transcript }]) });

  function begin(read = vi.fn(async () => ({ ok: true as const, problems }))) {
    const log: unknown[] = [];
    const recording = startBrowserVoice(
      Fake,
      {
        onListening: () => log.push("listening"),
        onHeard: (h) => log.push(h),
        onThinking: () => log.push("thinking"),
        onDone: (p, h) => log.push(["done", p, h]),
        onError: (m) => log.push(["error", m]),
      },
      read,
    );
    return { log, read, recording };
  }

  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it("reads what was heard once the student is done", async () => {
    const { log, read, recording } = begin();
    rec.onstart?.();
    say("x");
    say("x plus ", " one");
    recording.stop();
    recording.stop();
    expect(rec.calls).toEqual(["start", "stop"]);
    say("x plus one"); // the last words come after stop()
    rec.onend?.();
    await vi.advanceTimersByTimeAsync(5000);
    expect(log).toEqual(["listening", "x", "x plus one", "thinking", "x plus one", ["done", problems, "x plus one"]]);
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("goes on when the browser stops by itself, or never says it has", async () => {
    const quiet = begin();
    rec.onstart?.();
    say("x");
    rec.onend?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(quiet.log.slice(-2)).toEqual(["thinking", ["done", problems, "x"]]);

    const stuck = begin();
    rec.onstart?.();
    say("x");
    await vi.advanceTimersByTimeAsync(MAX_SECONDS * 1000); // stopped at the limit
    expect(rec.calls).toEqual(["start", "stop"]);
    await vi.advanceTimersByTimeAsync(3000); // no onend
    expect(stuck.log.at(-1)).toEqual(["done", problems, "x"]);
  });

  it("explains silence, a blocked microphone and an unreachable service", () => {
    const silent = begin();
    rec.onerror?.({ error: "no-speech" });
    rec.onend?.();
    expect(silent.log).toEqual([["error", NOTHING_HEARD]]);
    for (const [error, text] of [
      ["not-allowed", "blocked"],
      ["audio-capture", "No microphone"],
      ["network", "speech service"],
      ["service-not-allowed", "Dictation"],
    ] as const) {
      const { log } = begin();
      rec.onerror?.({ error });
      rec.onend?.();
      expect(log).toEqual([["error", expect.stringContaining(text)]]);
    }
  });

  it("says nothing more once cancelled", async () => {
    const { log, read, recording } = begin();
    rec.onstart?.();
    say("x");
    recording.cancel();
    say("x plus");
    rec.onend?.();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(log).toEqual(["listening", "x"]);
    expect(read).not.toHaveBeenCalled();
    expect(rec.calls).toEqual(["start", "abort"]);
  });
});
