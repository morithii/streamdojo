"""TranslateSubtitles - translates the lesson's original-language WebVTT subtitles into one language.

Called once per language by the workflow's Map state (the four languages other than the
one spoken in the video, in parallel). A Spanish film is translated from Spanish, never
via English. Translates cue by cue so every timestamp stays exactly the same as the original.
Never raises for a bad translation: it reports ok=false, so one failed language
can't break the others or the lesson.
"""
import html
import os
import re

import boto3

TABLE_NAME = os.environ.get("TABLE_NAME", "")
MEDIA_BUCKET = os.environ.get("MEDIA_BUCKET", "")

_s3 = None
_translate = None
_table = None


def s3():
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3")
    return _s3


def translator():
    global _translate
    if _translate is None:
        _translate = boto3.client("translate")
    return _translate


def table():
    global _table
    if _table is None:
        _table = boto3.resource("dynamodb").Table(TABLE_NAME)
    return _table


def translate_vtt(vtt_text, translate_line):
    """Replace only the spoken text of each cue; keep WEBVTT header, cue numbers and timings."""
    blocks = vtt_text.replace("\r\n", "\n").strip().split("\n\n")
    out = []
    for block in blocks:
        lines = block.split("\n")
        timing = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing is None:                      # header (WEBVTT) or a note: keep as is
            out.append(block)
            continue
        text = " ".join(lines[timing + 1:]).strip()
        new_text = translate_line(text) if text else ""
        out.append("\n".join(lines[: timing + 1] + [new_text]))
    return "\n\n".join(out) + "\n"


def load_keep(lang):
    """Names and places educators marked 'never translate' for the spoken language (PK VOCAB)."""
    try:
        item = table().get_item(Key={"PK": "VOCAB", "SK": f"LANG#{lang}"}).get("Item") or {}
    except Exception as err:                    # noqa: BLE001 - a missing list must never stop a translation
        print(f"Could not read never-translate list: {type(err).__name__}")
        return []
    return sorted((k for k in item.get("keep", []) if k), key=len, reverse=True)   # longest first


SPAN = re.compile(r"</?span[^>]*>", re.IGNORECASE)


def protect(text, keep):
    """Wrap each protected name in <span translate="no"> (Amazon Translate's do-not-translate tag).
    Returns (text, True) if anything was wrapped - then the text is sent as HTML, so it's escaped first."""
    escaped, wrapped = html.escape(text, quote=False), False
    for name in keep:
        pattern = re.compile(r"(?<!\w)" + r"\s+".join(re.escape(w) for w in html.escape(name, quote=False).split()) + r"(?!\w)",
                             re.IGNORECASE)
        escaped, count = pattern.subn(lambda m: f'<span translate="no">{m.group(0)}</span>', escaped)
        wrapped = wrapped or count > 0
    return (escaped, True) if wrapped else (text, False)


def unprotect(text):
    """Remove the tags again and turn &amp; etc. back into plain characters."""
    return html.unescape(SPAN.sub("", text))


def translate_line(text, source, lang, keep):
    sendable, is_html = protect(text, keep)
    result = translator().translate_text(Text=sendable, SourceLanguageCode=source, TargetLanguageCode=lang)["TranslatedText"]
    return unprotect(result) if is_html else result


def subtitle_key(prefix, lang, version=None):
    """subtitles.es.vtt, or subtitles.es.v3.vtt after an educator's 3rd edit (a new name is never in any cache)."""
    return f"{prefix}/subtitles.{lang}.vtt" if not version else f"{prefix}/subtitles.{lang}.v{int(version)}.vtt"


def handler(event, context):
    video_id, lang = event["videoId"], event["lang"]
    source = event.get("sourceLang", "en")      # the spoken language, detected by Transcribe
    version = event.get("version")               # set when an educator edited the subtitles
    prefix = f"processed/{video_id}/transcript"
    try:
        original = s3().get_object(Bucket=MEDIA_BUCKET, Key=subtitle_key(prefix, source, version))["Body"].read().decode()
        keep = load_keep(source)                # e.g. "Tomaseca" stays "Tomaseca" in every language
        translated = translate_vtt(original, lambda text: translate_line(text, source, lang, keep))
        key = subtitle_key(prefix, lang, version)
        s3().put_object(Bucket=MEDIA_BUCKET, Key=key, Body=translated.encode(), ContentType="text/vtt",
                        CacheControl="no-cache")     # CloudFront/browsers check for a newer copy instead of keeping this one
        # ADD to a string set is atomic, so the 4 parallel translations never overwrite each other
        table().update_item(
            Key={"PK": f"VIDEO#{video_id}", "SK": "META"},
            UpdateExpression="ADD subtitleLanguages :lang",
            ExpressionAttributeValues={":lang": {lang}},
        )
        return {"lang": lang, "ok": True, "key": key}
    except Exception as err:                    # report, don't crash: the workflow marks captions PARTIAL
        print(f"Translation to {lang} failed: {type(err).__name__}")
        return {"lang": lang, "ok": False}
