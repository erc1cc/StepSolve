/** Reading a problem from a picture, here or from a phone (phase 8). */

export type ReadProblem = {
  latex: string;
  /** Whether the solver's parser takes it as it stands. */
  ok: boolean;
  message?: string;
};

export type ReadResult = { ok: true; problems: ReadProblem[] } | { ok: false; message: string };

type Fetch = (url: string, init?: RequestInit) => Promise<Response>;

export const MAX_BYTES = 5 * 1024 * 1024;
const MAX_SIDE = 2000;
const SMALL_ENOUGH = 1.5 * 1024 * 1024;
const UNREACHABLE = "Can't reach StepSolve. Check your connection and try again.";

/** Width and height once the longest side is at most `max`. */
export function fit(width: number, height: number, max = MAX_SIDE): [number, number] {
  const scale = Math.min(1, max / Math.max(width, height));
  return [Math.max(1, Math.round(width * scale)), Math.max(1, Math.round(height * scale))];
}

/** The first picture among pasted or dropped files. Some systems leave HEIC files untyped. */
export function pictureIn(files: Iterable<File> | null | undefined): File | null {
  for (const f of files ?? []) {
    if (f.type.startsWith("image/") || /\.(hei[cf]|jpe?g|png|webp|gif)$/i.test(f.name)) return f;
  }
  return null;
}

/**
 * Shrink a large picture before sending it: a phone photo goes from several megabytes to
 * a few hundred kilobytes. A format this browser can't open (HEIC, outside Safari) is
 * sent as it is, and the server opens it.
 */
export async function shrink(file: Blob): Promise<Blob> {
  let bitmap: ImageBitmap;
  try {
    bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  } catch {
    return file;
  }
  try {
    const [w, h] = fit(bitmap.width, bitmap.height);
    if (w === bitmap.width && file.size <= SMALL_ENOUGH) return file;
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) return file;
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(bitmap, 0, 0, w, h);
    const blob = await new Promise<Blob | null>((done) => canvas.toBlob(done, "image/jpeg", 0.9));
    return blob ?? file;
  } finally {
    bitmap.close();
  }
}

type Sent = { status: number; body: Record<string, unknown> | null };

async function sendPicture(url: string, file: Blob, signal?: AbortSignal, fetcher: Fetch = fetch): Promise<Sent> {
  const picture = await shrink(file);
  if (picture.size > MAX_BYTES) {
    return { status: 413, body: { message: "That picture is over 5 MB. Try a smaller one, or a screenshot." } };
  }
  const resp = await fetcher(url, {
    method: "POST",
    headers: { "Content-Type": picture.type || "application/octet-stream" },
    body: picture,
    signal,
  });
  return { status: resp.status, body: (await resp.json().catch(() => null)) as Record<string, unknown> | null };
}

export function messageFrom(body: Record<string, unknown> | null): string {
  return typeof body?.message === "string" ? body.message : "That couldn't be read. Try again.";
}

/** Send a picture and get back the problems in it. Rejects only if `signal` aborts. */
export async function readImage(file: Blob, signal?: AbortSignal, fetcher?: Fetch): Promise<ReadResult> {
  try {
    const { status, body } = await sendPicture("/api/read/image", file, signal, fetcher);
    if (status === 200 && Array.isArray(body?.problems)) {
      return { ok: true, problems: body.problems as ReadProblem[] };
    }
    return { ok: false, message: messageFrom(body) };
  } catch (e) {
    if (signal?.aborted) throw e;
    return { ok: false, message: UNREACHABLE };
  }
}

/** Words a browser heard, read as math. */
export async function readSpeech(heard: string, signal?: AbortSignal, fetcher: Fetch = fetch): Promise<ReadResult> {
  try {
    const resp = await fetcher("/api/read/speech", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ heard: heard.slice(0, 1000) }),
      signal,
    });
    const body = (await resp.json().catch(() => null)) as Record<string, unknown> | null;
    if (resp.status === 200 && Array.isArray(body?.problems)) {
      return { ok: true, problems: body.problems as ReadProblem[] };
    }
    return { ok: false, message: messageFrom(body) };
  } catch (e) {
    if (signal?.aborted) throw e;
    return { ok: false, message: UNREACHABLE };
  }
}

/* ------------------------------------------------------------- the phone's side */

/** The code in a scanned link, `/#phone=<code>`. After the #, so it never reaches a log. */
export function phoneCode(hash: string): string | null {
  return /^#phone=([A-Za-z0-9_-]{22,64})$/.exec(hash)?.[1] ?? null;
}

export function phoneLink(origin: string, code: string): string {
  return `${origin}/#phone=${code}`;
}

export type PhoneResult = { ok: true } | { ok: false; message: string; expired: boolean };

export async function openHandoff(code: string, fetcher: Fetch = fetch): Promise<PhoneResult> {
  return phoneCall(async () => {
    const resp = await fetcher(`/api/handoff/${code}/open`, { method: "POST" });
    return { status: resp.status, body: (await resp.json().catch(() => null)) as Record<string, unknown> | null };
  });
}

export async function sendFromPhone(code: string, file: Blob, fetcher?: Fetch): Promise<PhoneResult> {
  return phoneCall(() => sendPicture(`/api/handoff/${code}/photo`, file, undefined, fetcher));
}

async function phoneCall(call: () => Promise<Sent>): Promise<PhoneResult> {
  try {
    const { status, body } = await call();
    if (status === 200) return { ok: true };
    return { ok: false, message: messageFrom(body), expired: status === 404 };
  } catch {
    return { ok: false, message: UNREACHABLE, expired: false };
  }
}

/* ----------------------------------------------------------- the desktop's side */

export type Handoff = { id: string; code: string; expires_in: number };

export async function startHandoff(signal?: AbortSignal, fetcher: Fetch = fetch): Promise<Handoff | string> {
  try {
    const resp = await fetcher("/api/handoff", { method: "POST", signal });
    const body = (await resp.json().catch(() => null)) as Record<string, unknown> | null;
    return resp.status === 200 && body ? (body as unknown as Handoff) : messageFrom(body);
  } catch (e) {
    if (signal?.aborted) throw e;
    return UNREACHABLE;
  }
}

export type HandoffState =
  | { status: "waiting" | "opened" | "reading"; photo: number }
  | { status: "done"; photo: number; problems: ReadProblem[] }
  | { status: "failed"; photo: number; message: string }
  | { status: "expired" };

export const HANDOFF_POLL_MS = 1000;

/** Report each change until the code expires or `signal` aborts. A dropped request is retried. */
export async function watchHandoff(
  id: string,
  onChange: (s: HandoffState) => void,
  signal: AbortSignal,
  fetcher: Fetch = fetch,
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)),
): Promise<void> {
  let last = "";
  while (!signal.aborted) {
    try {
      const resp = await fetcher(`/api/handoff/${id}`, { signal });
      if (signal.aborted) return;
      if (resp.status === 404) return onChange({ status: "expired" });
      if (resp.status === 200) {
        const now = (await resp.json()) as HandoffState;
        const key = JSON.stringify(now);
        if (key !== last && !signal.aborted) onChange(now);
        last = key;
      }
    } catch {
      /* offline for a moment, or aborted */
    }
    await sleep(HANDOFF_POLL_MS);
  }
}
