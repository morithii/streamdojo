// =============================================================================
// Live Dojo timing, without the DOM (tested with Node: node --test tests/web/live-time.test.mjs).
// The countdown follows the SERVER's clock, so a laptop with the wrong time still shows the right seconds.
// =============================================================================
export const POLL_MS = 2500;

// How far this device's clock is from the server's, in ms (positive = this device is ahead)
export function clockOffset(serverNowIso, localNowMs = Date.now()) {
  const server = Date.parse(serverNowIso);
  return Number.isNaN(server) ? 0 : localNowMs - server;
}

// Whole seconds left until endsAt on the server's clock (never below 0)
export function secondsLeft(endsAtIso, offsetMs = 0, localNowMs = Date.now()) {
  const ends = Date.parse(endsAtIso);
  if (Number.isNaN(ends)) return 0;
  return Math.max(0, Math.ceil((ends - (localNowMs - offsetMs)) / 1000));
}

// "1:05"
export function clock(seconds) {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

// What a join code looks like: 6 letters/digits, no 0/O/1/I. Typed codes are tidied up first.
export function tidyCode(text) {
  return String(text || "").toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 6);
}
