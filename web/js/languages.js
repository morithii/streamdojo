// =============================================================================
// Languages StreamDojo knows by name. The spoken language of a film is an OPEN field (any ISO 639 code):
// this list only gives friendly names and a picker; an unlisted code still works.
// No DOM here - tested with Node: node --test tests/web/languages.test.mjs
// =============================================================================
export const LANGUAGES = [
  ["en", "English"], ["es", "Español"], ["fr", "Français"], ["it", "Italiano"], ["el", "Ελληνικά"], ["gl", "Galego"],
  ["pt", "Português"], ["de", "Deutsch"], ["nl", "Nederlands"], ["ca", "Català"], ["eu", "Euskara"], ["fi", "Suomi"],
  ["no", "Norsk"], ["sv", "Svenska"], ["da", "Dansk"], ["pl", "Polski"], ["ro", "Română"], ["tr", "Türkçe"],
  ["ru", "Русский"], ["uk", "Українська"], ["ar", "العربية"], ["fa", "فارسی"], ["he", "עברית"], ["zh", "中文"],
  ["ja", "日本語"], ["ko", "한국어"], ["hi", "हिन्दी"], ["bn", "বাংলা"], ["am", "አማርኛ"], ["so", "Soomaali"],
  ["sw", "Kiswahili"], ["lg", "Luganda"], ["tl", "Tagalog"], ["id", "Bahasa Indonesia"], ["vi", "Tiếng Việt"],
  ["th", "ไทย"], ["qu", "Runa Simi (Quechua)"], ["sgn", "Sign language"],
];
const NAMES = Object.fromEntries(LANGUAGES);
const BY_ENGLISH_NAME = {
  english: "en", spanish: "es", espanol: "es", french: "fr", italian: "it", greek: "el", galician: "gl", galego: "gl",
  portuguese: "pt", german: "de", dutch: "nl", catalan: "ca", basque: "eu", finnish: "fi", norwegian: "no",
  swedish: "sv", danish: "da", polish: "pl", romanian: "ro", turkish: "tr", russian: "ru", ukrainian: "uk",
  arabic: "ar", farsi: "fa", persian: "fa", hebrew: "he", chinese: "zh", mandarin: "zh", japanese: "ja",
  korean: "ko", hindi: "hi", bengali: "bn", amharic: "am", somali: "so", swahili: "sw", luganda: "lg",
  tagalog: "tl", indonesian: "id", vietnamese: "vi", thai: "th", quechua: "qu",
};

export const languageName = (code) => NAMES[code] || String(code || "").toUpperCase();

// A language code is 2-3 letters, optionally with a region: "gl", "es-US", "sgn"
export const isLanguageCode = (code) => /^[a-z]{2,3}(-[A-Za-z]{2,4})?$/.test(String(code || ""));

// Guess a subtitle file's language from its name: "paula.gl.vtt", "Paula_GL.vtt", "maria-spanish.vtt" -> code, or ""
export function guessLanguage(filename) {
  const base = String(filename || "").toLowerCase().replace(/\.vtt$/, "");
  const parts = base.split(/[._\-\s()[\]]+/).filter(Boolean);
  for (const part of parts.reverse()) {
    if (BY_ENGLISH_NAME[part]) return BY_ENGLISH_NAME[part];
    if (NAMES[part]) return part;
  }
  return "";
}
