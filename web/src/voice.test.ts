import { expect, it } from "vitest";
import { microphoneError, parseMessage } from "./voice";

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
