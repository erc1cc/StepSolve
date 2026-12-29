// How much traffic can one server take? `make load` runs this with k6 against the local stack.
//
// Two questions, each asked at rising speeds:
//   cached  problems already solved (what most visits to a busy site would be)
//   new     problems nobody has asked, each solved in the sandbox; the clock runs until the
//           answer is in, polling as the page does
//
// Requests start at a fixed rate whether or not earlier ones are done, as real visitors do.
// It refuses to run against anything but a local stack.
import http from "k6/http";
import exec from "k6/execution";
import { sleep } from "k6";
import { Counter, Trend } from "k6/metrics";

const BASE = __ENV.BASE || "http://api:8000";
const HOST = BASE.replace(/^https?:\/\//, "").replace(/[:/].*$/, "");
if (!["api", "localhost", "127.0.0.1"].includes(HOST)) {
  throw new Error(`${BASE} is not a local stack. This test floods what it is pointed at.`);
}

const CACHED = { rates: [100, 400, 800, 1600], seconds: 5, gap: 1, targetMs: 150, pct: "p(95)" };
const NEW = { rates: [10, 20, 40, 80, 160], seconds: 8, gap: 4, targetMs: 2000, pct: "med" };
const GIVE_UP_S = 30;

const PROBLEMS = JSON.parse(open("/golden/typed.json")).cases.map((c) => c.input);
const time = new Trend("time", true);
const answered = new Counter("answered");
const refused = new Counter("refused"); // 503 busy: the queue is full, by design
const failed = new Counter("failed");

const scenarios = {};
const thresholds = {}; // k6 only reports a tag's own numbers if a threshold names it
let at = 0;
for (const [kind, plan] of [["cached", CACHED], ["new", NEW]]) {
  for (const rate of plan.rates) {
    const step = `${kind}_${rate}`;
    scenarios[step] = {
      executor: "constant-arrival-rate",
      exec: kind === "cached" ? "cached" : "fresh",
      rate,
      duration: `${plan.seconds}s`,
      startTime: `${at}s`,
      preAllocatedVUs: Math.min(rate * 2, 200),
      maxVUs: 400,
      gracefulStop: `${GIVE_UP_S}s`,
      tags: { step },
    };
    thresholds[`time{step:${step}}`] = ["max>=0"];
    for (const m of ["answered", "refused", "failed"]) {
      thresholds[`${m}{step:${step}}`] = ["count>=0"];
    }
    at += plan.seconds + plan.gap;
  }
}
export const options = {
  scenarios,
  thresholds,
  setupTimeout: "120s",
  summaryTrendStats: ["med", "p(95)", "max"],
};

function ask(latex) {
  const started = Date.now();
  let r = http.post(`${BASE}/api/solve`, JSON.stringify({ latex }), {
    headers: { "content-type": "application/json" },
  });
  while (r.status === 202 && Date.now() - started < GIVE_UP_S * 1000) {
    const { poll } = r.json();
    sleep(0.25);
    r = http.get(BASE + poll);
  }
  return { r, ms: Date.now() - started, took: r.timings.duration };
}

export function setup() {
  for (const p of PROBLEMS) {
    const { r } = ask(p);
    if (r.status !== 200) throw new Error(`warming up: HTTP ${r.status} for ${p}: ${r.body}`);
  }
  return { seed: Date.now() % 1_000_000 };
}

function note(r, ms) {
  if (r.status === 200) {
    time.add(ms);
    answered.add(1);
  } else if (r.status === 503) refused.add(1);
  else failed.add(1);
}

export function cached() {
  const { r, took } = ask(PROBLEMS[exec.scenario.iterationInTest % PROBLEMS.length]);
  note(r, took);
}

const FRESH = [
  (a, n) => `\\int x e^{${a}x} + ${n}\\,dx`,
  (a, n) => `\\frac{d}{dx} (x^${a} \\sin x + ${n}x)`,
  (a, n) => `x+${a}y=${n}, x-y=1`,
  (a, n) => `${a}x+${n}=${n + a}`,
];
let steps = 0;
const OFFSET = Object.fromEntries(NEW.rates.map((r) => [`new_${r}`, (steps += 1) * 10_000]));

export function fresh(data) {
  const i = exec.scenario.iterationInTest;
  const n = data.seed * 100 + OFFSET[exec.scenario.name] + i;
  const { r, ms } = ask(FRESH[i % FRESH.length](2 + (i % 7), n));
  note(r, ms);
}

export function handleSummary({ metrics }) {
  const count = (m, step) => metrics[`${m}{step:${step}}`]?.values.count ?? 0;
  const ms = (v) => (v === undefined ? "-" : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${v.toFixed(0)} ms`);
  let out = "";
  for (const [kind, plan, title, goal] of [
    ["cached", CACHED, "Problems already solved", "19 in 20 under 150 ms"],
    ["new", NEW, "New problems", "half under 2 s"],
  ]) {
    out += `\n${title} (target: ${goal})\n`;
    out += "  asked/s   answered   typical   slowest 5%   refused   failed   not sent\n";
    let best = 0;
    let holding = true;
    for (const rate of plan.rates) {
      const step = `${kind}_${rate}`;
      const t = metrics[`time{step:${step}}`]?.values ?? {};
      const [ok, no, bad] = ["answered", "refused", "failed"].map((m) => count(m, step));
      // k6 doesn't say which step a request it never sent belonged to, so work it out. It
      // may start one more or one fewer than rate x seconds, which isn't a missing one.
      const missing = rate * plan.seconds - ok - no - bad;
      const late = missing > 1 ? missing : 0;
      holding = holding && ok > 0 && no + bad + late === 0 && t[plan.pct] < plan.targetMs;
      if (holding) best = rate;
      out +=
        [String(rate).padStart(9), String(ok).padStart(11), ms(ok ? t.med : undefined).padStart(10)].join("") +
        [ms(ok ? t["p(95)"] : undefined).padStart(13), String(no).padStart(10), String(bad).padStart(9), String(late).padStart(11)].join("") +
        "\n";
    }
    out += best ? `  Holds the target up to ${best} a second.\n` : "  Missed the target at every speed.\n";
  }
  out += "\nrefused: the queue was full, so the student was asked to try again. not sent: every stand-in student was still waiting for an answer.\n" +
    "These are this computer's numbers. The live server is far smaller, so expect much less of it.\n";
  return { stdout: out };
}
