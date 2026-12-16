import assert from "node:assert/strict";
import test from "node:test";

async function config(vercel, origin) {
  // Each test file runs in its own Node process.
  if (vercel) process.env.VERCEL = "1";
  else delete process.env.VERCEL;
  if (origin === undefined) delete process.env.PROOFIT_API_ORIGIN;
  else process.env.PROOFIT_API_ORIGIN = origin;
  return (await import("../next.config.mjs?" + encodeURIComponent(JSON.stringify([vercel, origin])))).default;
}

test("Vercel without a backend renders a preview without API rewrites", async () => {
  for (const origin of [undefined, "  "]) {
    const preview = await config(true, origin);
    assert.equal(preview.env.PROOFIT_PREVIEW_ONLY, "1");
    assert.deepEqual(await preview.rewrites(), []);
  }
});

test("local default and configured Vercel builds forward API calls", async () => {
  for (const [vercel, origin, target] of [
    [false, undefined, "http://127.0.0.1:8000"],
    [true, "https://api.example.org/", "https://api.example.org"],
  ]) {
    const connected = await config(vercel, origin);
    assert.equal(connected.env.PROOFIT_PREVIEW_ONLY, "0");
    assert.deepEqual(await connected.rewrites(), [
      { source: "/api/:path*", destination: target + "/api/:path*" },
    ]);
  }
});

test("an invalid Vercel origin still fails the build", async () => {
  for (const origin of ["http://example.org", "https://example.org/api", "https://user@example.org",
    "https://example.org/?query", "https://example.org/#fragment"]) {
    await assert.rejects(config(true, origin), /PROOFIT_API_ORIGIN/);
  }
});
