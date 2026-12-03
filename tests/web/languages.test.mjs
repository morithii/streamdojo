// Language helpers (web/js/languages.js). Run: node --test tests/web/languages.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { guessLanguage, isLanguageCode, languageName } from "../../web/js/languages.js";

test("a subtitle file's language is guessed from its name", () => {
  assert.equal(guessLanguage("paula.gl.vtt"), "gl");
  assert.equal(guessLanguage("Paula_GL.vtt"), "gl");
  assert.equal(guessLanguage("maria-reyes (Spanish).vtt"), "es");
  assert.equal(guessLanguage("Lyfta Student EN.vtt"), "en");
  assert.equal(guessLanguage("subtitles.vtt"), "");
});

test("any ISO code is accepted, known ones get a friendly name", () => {
  assert.ok(isLanguageCode("gl") && isLanguageCode("es-US") && isLanguageCode("sgn"));
  assert.ok(!isLanguageCode("Galician") && !isLanguageCode("g") && !isLanguageCode(""));
  assert.equal(languageName("gl"), "Galego");
  assert.equal(languageName("xh"), "XH");                 // unlisted, still works
});
