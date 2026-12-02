// =============================================================================
// Upload helpers for the creator's drop zone (web/js/create.js). No DOM here, so
// they can be tested with Node: node --test tests/web/upload-file.test.mjs
// =============================================================================

export const MAX_BYTES = 2 * 1024 ** 3;                                  // S3's signed form enforces this too
export const TYPES = { "video/mp4": "MP4", "video/quicktime": "MOV" };
const EXTENSIONS = { mp4: "video/mp4", m4v: "video/mp4", mov: "video/quicktime" };

// 1536 -> "1.5 KB", 734003200 -> "700 MB", 2147483648 -> "2 GB"
export function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes < 0) return "";
  const units = ["bytes", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const rounded = unit === 0 || value >= 10 ? Math.round(value) : Math.round(value * 10) / 10;
  return `${rounded} ${units[unit]}`;
}

// Some browsers leave file.type empty for .mov files: fall back to the extension
export function videoType(file) {
  if (file && TYPES[file.type]) return file.type;
  const extension = String(file?.name || "").split(".").pop().toLowerCase();
  return EXTENSIONS[extension] || "";
}

// null if the file can be uploaded, otherwise a message the creator understands
export function checkVideo(file) {
  if (!file) return "Choose a video file.";
  if (!videoType(file)) return `“${file.name}” isn't an MP4 or MOV video.`;
  if (file.size > MAX_BYTES) return `“${file.name}” is ${formatBytes(file.size)} - videos can be up to 2 GB.`;
  if (file.size === 0) return `“${file.name}” is empty.`;
  return null;
}

// "catching-babies_colombia.mp4" -> "Catching babies colombia" (a starting point the creator can edit)
export function titleFromFilename(name) {
  const base = String(name || "").replace(/\.[^.]+$/, "").replace(/[_\-.]+/g, " ").replace(/\s+/g, " ").trim();
  if (!base) return "";
  return (base[0].toUpperCase() + base.slice(1)).slice(0, 120);
}

// Several files dropped at once: one lesson is uploaded at a time, so take the first video
export function firstVideo(files) {
  const list = Array.from(files || []);
  return list.find((file) => videoType(file)) || list[0] || null;
}
