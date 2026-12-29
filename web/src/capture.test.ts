import { describe, expect, it } from "vitest";
import { fit, phoneCode, phoneLink, pictureIn, readImage, sendFromPhone, watchHandoff, type HandoffState } from "./capture";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const CODE = "abcdefghijklmnopqrstuv";

describe("pictures", () => {
  it("shrinks the longest side only when it is too long", () => {
    expect(fit(4000, 3000)).toEqual([2000, 1500]);
    expect(fit(800, 600)).toEqual([800, 600]);
    expect(fit(9000, 1)).toEqual([2000, 1]);
  });

  it("finds a picture among files, HEIC without a type included", () => {
    const text = new File(["x"], "notes.txt", { type: "text/plain" });
    const heic = new File(["x"], "IMG_0001.HEIC");
    expect(pictureIn([text, heic])).toBe(heic);
    expect(pictureIn([text])).toBeNull();
    expect(pictureIn(null)).toBeNull();
  });

  it("returns problems, the server's message, or a connection message", async () => {
    const file = new Blob(["x"], { type: "image/png" });
    const problems = [{ latex: "x+1", ok: true }];
    expect(await readImage(file, undefined, async () => json(200, { problems }))).toEqual({ ok: true, problems });
    expect(await readImage(file, undefined, async () => json(422, { message: "Too dark." }))).toEqual({
      ok: false,
      message: "Too dark.",
    });
    expect(await readImage(file, undefined, async () => new Response("<html>", { status: 502 }))).toMatchObject({ ok: false });
    const offline = await readImage(file, undefined, () => Promise.reject(new TypeError("offline")));
    expect(offline).toMatchObject({ ok: false, message: expect.stringContaining("connection") });
  });

  it("refuses a picture still over 5 MB without sending it", async () => {
    let sent = 0;
    const big = new Blob([new Uint8Array(6 * 1024 * 1024)]);
    const r = await readImage(big, undefined, async () => (sent++, json(200, {})));
    expect(r).toMatchObject({ ok: false, message: expect.stringContaining("5 MB") });
    expect(sent).toBe(0);
  });
});

describe("phone handoff", () => {
  it("puts the code after the #, and reads it back", () => {
    const link = phoneLink("https://example.com", CODE);
    expect(phoneCode(new URL(link).hash)).toBe(CODE);
    expect(phoneCode("#phone=short")).toBeNull();
    expect(phoneCode("#phone=../../api/solve/aaaaaaaaaaa")).toBeNull();
    expect(phoneCode("")).toBeNull();
  });

  it("tells an expired code from a failed photo", async () => {
    const photo = new Blob(["x"]);
    expect(await sendFromPhone(CODE, photo, async () => json(200, {}))).toEqual({ ok: true });
    expect(await sendFromPhone(CODE, photo, async () => json(404, { message: "Expired." }))).toMatchObject({ expired: true });
    expect(await sendFromPhone(CODE, photo, async () => json(422, { message: "Blurry." }))).toMatchObject({
      expired: false,
      message: "Blurry.",
    });
  });

  it("reports each change once, rides out an error, and stops when the code expires", async () => {
    const replies = [
      json(200, { status: "waiting", photo: 0 }),
      json(200, { status: "waiting", photo: 0 }),
      json(503, {}),
      json(200, { status: "done", photo: 1, problems: [] }),
      json(404, {}),
    ];
    const seen: HandoffState[] = [];
    await watchHandoff("id", (s) => seen.push(s), new AbortController().signal, async () => replies.shift()!, async () => {});
    expect(seen.map((s) => s.status)).toEqual(["waiting", "done", "expired"]);
  });
});
