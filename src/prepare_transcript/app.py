"""PrepareTranscript - runs after Amazon Transcribe finishes.

1. Reads Transcribe's JSON and writes a clean transcript (sentences with start
   times) for ClipSensei to generate learning objectives from later.
2. Finds the language Transcribe detected (e.g. es-ES for a Spanish film) and writes
   the subtitles to subtitles.<lang>.vtt (e.g. subtitles.es.vtt, the name the player expects).
   Educators' corrections for that language ("toma seca" => "Tomaseca") are applied first,
   so the translations and ClipSensei all start from the corrected words.
3. Marks the lesson's captions TRANSCRIBED, records the spoken language and adds it
   to the lesson's subtitle languages.
4. Returns the spoken language and the other StreamDojo languages to translate into.
"""
import json
import os
import re

import boto3

TABLE_NAME = os.environ.get("TABLE_NAME", "")
MEDIA_BUCKET = os.environ.get("MEDIA_BUCKET", "")

LANGUAGES = ["en", "fr", "es", "it", "el"]   # every lesson gets subtitles in all five
SPOKEN = LANGUAGES + ["gl"]                  # Galician films keep Galician subtitles, plus all five
DEFAULT_LANGUAGE = "en"                      # used only if Transcribe reports no language

_s3 = None
_table = None


def s3():
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3")
    return _s3


def table():
    global _table
    if _table is None:
        _table = boto3.resource("dynamodb").Table(TABLE_NAME)
    return _table


def mmss(seconds):
    """76.4 -> '01:16' (used for 'Rewatch at' links later)."""
    seconds = int(float(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def clean_transcript(transcribe_json):
    """Turn Transcribe output into {"text": ..., "segments": [{"start": "mm:ss", "text": ...}]}."""
    results = transcribe_json["results"]
    full_text = results["transcripts"][0]["transcript"] if results.get("transcripts") else ""
    segments = [
        {"start": mmss(seg["start_time"]), "text": seg["transcript"].strip()}
        for seg in results.get("audio_segments", [])
        if seg.get("transcript", "").strip()
    ]
    if not segments and full_text:              # older output format: one big segment
        segments = [{"start": "00:00", "text": full_text}]
    return {"text": full_text, "segments": segments}


def spoken_language(transcribe_json, chosen=""):
    """'es-ES' -> 'es'. The creator's choice wins; otherwise the language Transcribe detected (any language)."""
    if chosen:
        return chosen
    code = transcribe_json.get("results", {}).get("language_code") or DEFAULT_LANGUAGE
    lang = code.split("-")[0].lower()
    return lang if re.match(r"^[a-z]{2,3}$", lang) else DEFAULT_LANGUAGE


LOW_CONFIDENCE = 0.6


def language_warning(transcribe_json, chosen=""):
    """A sentence for the educator when automatic detection was unsure (Paula's film: Spanish, 44%), else ""."""
    if chosen:
        return ""
    scores = transcribe_json.get("results", {}).get("language_identification") or []
    try:
        best = max(scores, key=lambda s: float(s.get("score", 0)))
    except ValueError:
        return ""
    score = float(best.get("score", 0))
    if score >= LOW_CONFIDENCE:
        return ""
    return (f"Transcribe wasn't sure which language is spoken - it picked {best.get('code')}, only {round(score * 100)}% sure. "
            "If that's wrong, choose the language under Re-process and re-transcribe.")


def load_corrections(lang):
    """The educators' fixes for this language, longest first (so "toma seca fuerte" wins over "toma seca").
    Multi-word vocabulary phrases come back from Transcribe WITH their hyphens ("los-de-allá"), so each one
    also becomes a fix back to normal spacing ("los de allá")."""
    item = table().get_item(Key={"PK": "VOCAB", "SK": f"LANG#{lang}"}).get("Item") or {}
    fixes = [f for f in item.get("corrections", []) if f.get("from") and f.get("to")]
    for term in item.get("terms", []):
        if "-" in term:
            fixes.append({"hyphenated": term, "to": term.replace("-", " ")})
    return sorted(fixes, key=lambda f: len(f.get("from") or f["hyphenated"]), reverse=True)


def correct(text, corrections):
    """Replace whole words/phrases only, ignoring case: "Toma Seca," -> "Tomaseca," but "tomaseca" is left alone."""
    for fix in corrections:
        if "hyphenated" in fix:                  # "los-de-allá" exactly as Transcribe wrote it
            pattern = re.compile(r"(?<!\w)" + re.escape(fix["hyphenated"]) + r"(?!\w)", re.IGNORECASE)
            text = pattern.sub(lambda _match, right=fix["to"]: right, text)
            continue
        words = [re.escape(word) for word in fix["from"].split()]
        pattern = re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)", re.IGNORECASE)
        text = pattern.sub(lambda _match, right=fix["to"]: right, text)
    return text


def correct_vtt(vtt_text, corrections):
    """Apply corrections to the spoken text of each cue only - never to the header, cue numbers or timings."""
    if not corrections:
        return vtt_text
    blocks = vtt_text.replace("\r\n", "\n").split("\n\n")
    out = []
    for block in blocks:
        lines = block.split("\n")
        timing = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing is not None:
            lines = lines[: timing + 1] + [correct(line, corrections) for line in lines[timing + 1:]]
        out.append("\n".join(lines))
    return "\n\n".join(out)


def vtt_segments(vtt_text):
    """A WebVTT file -> [{"start": "mm:ss", "text": ...}] for ClipSensei (one segment per cue)."""
    segments = []
    for block in vtt_text.replace("\r\n", "\n").split("\n\n"):
        lines = block.strip().split("\n")
        timing = next((i for i, line in enumerate(lines) if "-->" in line), None)
        text = " ".join(" ".join(lines[timing + 1:]).split()) if timing is not None else ""
        if not text:
            continue
        parts = lines[timing].split("-->")[0].strip().split(":")
        seconds = float(parts[-1]) + 60 * int(parts[-2]) + (3600 * int(parts[-3]) if len(parts) == 3 else 0)
        segments.append({"start": mmss(seconds), "text": text})
    return segments


def import_subtitles(video_id, version):
    """The creator uploaded subtitles: use them as they are (no Transcribe). The main one becomes ClipSensei's
    transcript; every imported language becomes a subtitle track; only the missing languages get translated."""
    prefix = f"processed/{video_id}/transcript"
    lesson = table().get_item(Key={"PK": f"VIDEO#{video_id}", "SK": "META"})["Item"]
    languages, main = list(lesson["importedSubtitles"]), lesson["importMain"]
    for lang in languages:
        vtt = s3().get_object(Bucket=MEDIA_BUCKET, Key=f"{prefix}/imported/{lang}.vtt")["Body"].read().decode("utf-8")
        name = f"subtitles.{lang}.vtt" if not version else f"subtitles.{lang}.v{int(version)}.vtt"
        s3().put_object(Bucket=MEDIA_BUCKET, Key=f"{prefix}/{name}", Body=vtt.encode("utf-8"),
                        ContentType="text/vtt", CacheControl="no-cache")
        if lang == main:
            segments = vtt_segments(vtt)
    clean = {"text": " ".join(s["text"] for s in segments), "segments": segments, "language": main, "imported": True}
    s3().put_object(Bucket=MEDIA_BUCKET, Key=f"{prefix}/clean.json", Body=json.dumps(clean).encode(),
                    ContentType="application/json")
    table().update_item(
        Key={"PK": f"VIDEO#{video_id}", "SK": "META"},
        UpdateExpression=("SET captionStatus = :t, transcriptPath = :p, sourceLanguage = :src, unsureLines = :none "
                          "ADD subtitleLanguages :langs REMOVE linesToCheck, checkedLines"),   # imported: nothing was guessed
        ExpressionAttributeValues={":t": "TRANSCRIBED", ":p": f"{prefix}/clean.json", ":src": main,
                                   ":langs": set(languages), ":none": []},
    )
    targets = [lang for lang in LANGUAGES if lang not in languages]     # translate only what's missing
    return {"videoId": video_id, "segments": len(segments), "sourceLang": main, "targets": targets,
            "corrections": 0, "version": int(version) if version else None, "imported": languages}


LOW_WORD_CONFIDENCE = 0.5
MAX_UNSURE_LINES = 80


def cue_times(vtt_text):
    """[(start, end)] in seconds for each subtitle line, in the editor's order (line 0 = first spoken line)."""
    def seconds(stamp):
        parts = stamp.strip().split()[0].split(":")
        return float(parts[-1]) + 60 * int(parts[-2]) + (3600 * int(parts[-3]) if len(parts) == 3 else 0)
    times = []
    for block in vtt_text.replace("\r\n", "\n").strip().split("\n\n"):
        timing = next((line for line in block.split("\n") if "-->" in line), None)
        if timing:
            start, end = timing.split("-->")
            times.append((seconds(start), seconds(end)))
    return times


def unsure_lines(transcribe_json, vtt_text):
    """[{"index": line, "words": [...]}] - subtitle lines holding a word Transcribe was less than 50% sure of."""
    times = cue_times(vtt_text)
    unsure = {}
    for item in transcribe_json.get("results", {}).get("items", []):
        if item.get("type") != "pronunciation" or "start_time" not in item:
            continue
        best = (item.get("alternatives") or [{}])[0]
        if float(best.get("confidence", 1)) >= LOW_WORD_CONFIDENCE:
            continue
        at = float(item["start_time"])
        index = next((i for i, (start, end) in enumerate(times) if start - 0.05 <= at < end + 0.05), None)
        if index is not None:
            unsure.setdefault(index, []).append(best.get("content", ""))
    return [{"index": i, "words": words} for i, words in sorted(unsure.items())][:MAX_UNSURE_LINES]


def handler(event, context):
    video_id = event["videoId"]
    if (event.get("transcribe") or {}).get("imported"):
        return import_subtitles(video_id, event.get("subtitleVersion"))
    prefix = f"processed/{video_id}/transcript"
    job = ((event.get("transcribe") or {}).get("jobName")   # set by StartTranscription in the workflow
           or event.get("jobName") or f"streamdojo-{video_id}")   # Transcribe names its files after the job
    version = event.get("subtitleVersion")       # a re-process writes a new version, so no cache serves the old one

    raw = s3().get_object(Bucket=MEDIA_BUCKET, Key=f"{prefix}/{job}.json")["Body"].read()
    transcribe_json = json.loads(raw)
    chosen = (event.get("transcribe") or {}).get("language") or ""
    source = spoken_language(transcribe_json, chosen)
    warning = language_warning(transcribe_json, chosen)
    clean = clean_transcript(transcribe_json)
    corrections = load_corrections(source)
    if corrections:
        clean["text"] = correct(clean["text"], corrections)
        for segment in clean["segments"]:
            segment["text"] = correct(segment["text"], corrections)
    clean["language"] = source                   # ClipSensei knows what it is reading
    s3().put_object(Bucket=MEDIA_BUCKET, Key=f"{prefix}/clean.json",
                    Body=json.dumps(clean).encode(), ContentType="application/json")

    vtt = s3().get_object(Bucket=MEDIA_BUCKET, Key=f"{prefix}/{job}.vtt")["Body"].read().decode("utf-8")
    name = f"subtitles.{source}.vtt" if not version else f"subtitles.{source}.v{int(version)}.vtt"
    s3().put_object(Bucket=MEDIA_BUCKET, Key=f"{prefix}/{name}",
                    Body=correct_vtt(vtt, corrections).encode("utf-8"), ContentType="text/vtt",
                    CacheControl="no-cache")     # an educator may edit it later: never let a cache keep an old copy

    unsure = unsure_lines(transcribe_json, vtt)
    table().update_item(
        Key={"PK": f"VIDEO#{video_id}", "SK": "META"},
        # A new transcript: new lines, so earlier "lines to check" and lines marked as checked no longer apply
        UpdateExpression=("SET captionStatus = :t, transcriptPath = :p, sourceLanguage = :src, unsureLines = :unsure"
                          + (", languageWarning = :warn" if warning else "") + " ADD subtitleLanguages :lang"
                          + " REMOVE linesToCheck, checkedLines" + ("" if warning else ", languageWarning")),
        ExpressionAttributeValues={":t": "TRANSCRIBED", ":p": f"{prefix}/clean.json", ":unsure": unsure,
                                   ":src": source, ":lang": {source}, **({":warn": warning} if warning else {})},
    )
    targets = [lang for lang in LANGUAGES if lang != source]   # the other four (all five for a Galician film)
    return {"videoId": video_id, "segments": len(clean["segments"]), "sourceLang": source, "targets": targets,
            "corrections": len(corrections), "version": int(version) if version else None}
