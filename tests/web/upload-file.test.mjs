// Drop-zone helpers (web/js/upload-file.js). Run: node --test tests/web/upload-file.test.mjs
// Also run by pytest (tests/test_web_js.py), so CI's `pytest -q` covers it.
import { test } from "node:test";
import assert from "node:assert/strict";
import { checkVideo, firstVideo, formatBytes, titleFromFilename, videoType, MAX_BYTES } from "../../web/js/upload-file.js";

const file = (name, type, size = 1000) => ({ name, type, size });

test("sizes read like a person would say them", () => {
  assert.equal(formatBytes(500), "500 bytes");
  assert.equal(formatBytes(1536), "1.5 KB");
  assert.equal(formatBytes(700 * 1024 ** 2), "700 MB");
  assert.equal(formatBytes(MAX_BYTES), "2 GB");
});

test("MP4 and MOV are accepted, even when the browser leaves the type empty", () => {
  assert.equal(videoType(file("a.mp4", "video/mp4")), "video/mp4");
  assert.equal(videoType(file("Lyfta Student.MOV", "")), "video/quicktime");
  assert.equal(videoType(file("film.mkv", "video/x-matroska")), "");
});

test("bad files get a clear message, good files none", () => {
  assert.equal(checkVideo(file("a.mp4", "video/mp4")), null);
  assert.match(checkVideo(file("film.mkv", "video/x-matroska")), /isn't an MP4 or MOV/);
  assert.match(checkVideo(file("big.mp4", "video/mp4", MAX_BYTES + 1)), /up to 2 GB/);
  assert.match(checkVideo(file("empty.mp4", "video/mp4", 0)), /empty/);
  assert.equal(checkVideo(null), "Choose a video file.");
});

test("a title is suggested from the file name", () => {
  assert.equal(titleFromFilename("catching-babies_colombia.mp4"), "Catching babies colombia");
  assert.equal(titleFromFilename(".mp4"), "");
  assert.ok(titleFromFilename(`${"x".repeat(200)}.mp4`).length <= 120);
});

test("from several dropped files, the first video is picked", () => {
  const notes = file("notes.pdf", "application/pdf");
  const video = file("lesson.mov", "video/quicktime");
  assert.equal(firstVideo([notes, video]), video);
  assert.equal(firstVideo([notes]), notes);          // checkVideo then explains why it can't be used
  assert.equal(firstVideo([]), null);
});
