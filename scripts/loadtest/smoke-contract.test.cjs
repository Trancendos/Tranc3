// Executes the actual k6 script with injected HTTP/check/sleep boundaries.
// This checks metric configuration, not native k6 or actual capacity.
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");

function run(health, ready) {
  const calls = [], checks = [];
  const http = {
    expectedStatuses: (...statuses) => statuses,
    get: (url, params = {}) => {
      const status = url.endsWith("/health") ? health : ready;
      const expected = params.responseCallback
        ? params.responseCallback.includes(status)
        : status >= 200 && status < 400;
      calls.push({ url, status, expected, redirects: params.redirects });
      return { status };
    },
  };
  const context = {
    http,
    check: (response, conditions) => checks.push(...Object.values(conditions).map(f => f(response))),
    sleep: () => {},
    __ENV: {},
  };
  const code = fs.readFileSync(path.join(__dirname, "smoke.js"), "utf8")
    .replace(/^import .*;\n/gm, "")
    .replace("export const options", "globalThis.options")
    .replace("export default function ()", "globalThis.run = function ()");
  vm.runInNewContext(code, context);
  context.run();
  return { calls, checks, options: context.options };
}

test("ready 503 is expected only on readiness", () => {
  assert.equal(run(200, 503).calls[1].expected, true);
  assert.equal(run(503, 200).calls[0].expected, false);
});
test("health redirect and readiness 500 fail", () => {
  const result = run(302, 500);
  assert.equal(result.calls[0].expected, false);
  assert.equal(result.calls[1].expected, false);
  assert.equal(result.calls[0].redirects, 0);
  assert.equal(result.calls[1].redirects, 0);
});
test("checks are a threshold; latency and error budgets retained", () => {
  const { thresholds } = run(200, 200).options;
  assert.equal(thresholds.checks[0], "rate>0.99");
  assert.equal(thresholds.http_req_duration[0], "p(95)<1000");
  assert.equal(thresholds.http_req_failed[0], "rate<0.01");
});
