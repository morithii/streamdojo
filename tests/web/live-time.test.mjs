// Live Dojo timing (web/js/live-time.js). Run: node --test tests/web/live-time.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { clock, clockOffset, secondsLeft, tidyCode } from "../../web/js/live-time.js";

test("the countdown follows the server's clock, even if this laptop's clock is wrong", () => {
  const server = "2026-12-06T10:00:00Z";
  const laptopAhead = Date.parse(server) + 30_000;                       // this laptop is 30 s fast
  const offset = clockOffset(server, laptopAhead);
  assert.equal(offset, 30_000);
  assert.equal(secondsLeft("2026-12-06T10:01:00Z", offset, laptopAhead), 60);
  assert.equal(secondsLeft("2026-12-06T10:01:00Z", offset, laptopAhead + 59_500), 1);
  assert.equal(secondsLeft("2026-12-06T10:01:00Z", offset, laptopAhead + 120_000), 0);
  assert.equal(secondsLeft(undefined), 0);
});

test("clock and join codes", () => {
  assert.equal(clock(65), "1:05");
  assert.equal(clock(0), "0:00");
  assert.equal(tidyCode(" ab3-x9 kq "), "AB3X9K");
});
