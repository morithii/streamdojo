"""Unit tests for the caption functions (no AWS calls)."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "src" / name / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


VTT = """WEBVTT

1
00:00:00.000 --> 00:00:03.500
Origin Access Control keeps the bucket private.

2
00:00:03.500 --> 00:00:07.000
CloudFront signs its requests
to S3.
"""


def test_translation_keeps_every_timestamp_and_changes_only_text():
    tr = load("translate_subtitles")
    out = tr.translate_vtt(VTT, lambda text: f"[fr] {text}")
    assert out.startswith("WEBVTT")
    assert "00:00:00.000 --> 00:00:03.500" in out and "00:00:03.500 --> 00:00:07.000" in out
    assert "[fr] Origin Access Control keeps the bucket private." in out
    assert "[fr] CloudFront signs its requests to S3." in out   # multi-line cue joined once
    assert out.count("-->") == 2


def test_failed_translation_reports_instead_of_crashing():
    tr = load("translate_subtitles")

    class BrokenS3:
        def get_object(self, **kwargs):
            raise RuntimeError("boom")

    tr._s3 = BrokenS3()
    assert tr.handler({"videoId": "v1", "lang": "el"}, None) == {"lang": "el", "ok": False}


def test_clean_transcript_has_timestamped_segments():
    pt = load("prepare_transcript")
    data = {"results": {
        "transcripts": [{"transcript": "Hello dojo. Today we learn OAC."}],
        "audio_segments": [
            {"start_time": "0.5", "transcript": "Hello dojo."},
            {"start_time": "76.4", "transcript": "Today we learn OAC."},
        ]}}
    clean = pt.clean_transcript(data)
    assert clean["text"] == "Hello dojo. Today we learn OAC."
    assert clean["segments"] == [{"start": "00:00", "text": "Hello dojo."},
                                 {"start": "01:16", "text": "Today we learn OAC."}]


def test_clean_transcript_falls_back_without_segments():
    pt = load("prepare_transcript")
    clean = pt.clean_transcript({"results": {"transcripts": [{"transcript": "Just text"}]}})
    assert clean["segments"] == [{"start": "00:00", "text": "Just text"}]


# ---- language detection: a Spanish film keeps Spanish subtitles and is translated FROM Spanish ----

class FakeS3:
    def __init__(self, files):
        self.files, self.copies, self.puts = files, [], {}

    def get_object(self, Bucket, Key):
        body = self.files[Key]

        class Body:
            def read(self_inner):
                return body.encode()
        return {"Body": Body()}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.puts[Key] = Body

    def copy_object(self, Bucket, Key, CopySource, **kwargs):
        self.copies.append((CopySource["Key"], Key))


class FakeTable:
    def __init__(self):
        self.updates = []

    def update_item(self, **kwargs):
        self.updates.append(kwargs)


def spanish_transcribe_json(code="es-ES"):
    return json.dumps({"results": {"language_code": code,
                                   "transcripts": [{"transcript": "La partería salva vidas."}],
                                   "audio_segments": [{"start_time": "1.0", "transcript": "La partería salva vidas."}]}})


def test_spoken_language_is_read_from_transcribe_and_falls_back_to_english():
    pt = load("prepare_transcript")
    assert pt.spoken_language({"results": {"language_code": "es-US"}}) == "es"
    assert pt.spoken_language({"results": {"language_code": "el-GR"}}) == "el"
    assert pt.spoken_language({"results": {}}) == "en"                        # older jobs: no code
    assert pt.spoken_language({"results": {"language_code": "pt-BR"}}) == "en"  # not a StreamDojo language


def test_spanish_film_gets_spanish_subtitles_and_four_translation_targets():
    pt = load("prepare_transcript")
    s3, table = FakeS3({"processed/v1/transcript/streamdojo-v1.json": spanish_transcribe_json()}), FakeTable()
    pt._s3, pt._table = s3, table
    result = pt.handler({"videoId": "v1"}, None)
    assert result["sourceLang"] == "es" and result["targets"] == ["en", "fr", "it", "el"]
    assert s3.copies == [("processed/v1/transcript/streamdojo-v1.vtt", "processed/v1/transcript/subtitles.es.vtt")]
    assert json.loads(s3.puts["processed/v1/transcript/clean.json"])["language"] == "es"
    values = table.updates[0]["ExpressionAttributeValues"]
    assert values[":lang"] == {"es"} and values[":src"] == "es"


def test_translation_uses_the_spoken_language_as_source():
    tr = load("translate_subtitles")
    s3, table, calls = FakeS3({"processed/v1/transcript/subtitles.es.vtt": VTT}), FakeTable(), []

    class FakeTranslate:
        def translate_text(self, Text, SourceLanguageCode, TargetLanguageCode):
            calls.append((SourceLanguageCode, TargetLanguageCode))
            return {"TranslatedText": f"[{TargetLanguageCode}] {Text}"}

    tr._s3, tr._table, tr._translate = s3, table, FakeTranslate()
    result = tr.handler({"videoId": "v1", "lang": "en", "sourceLang": "es"}, None)
    assert result["ok"] is True and result["key"] == "processed/v1/transcript/subtitles.en.vtt"
    assert set(calls) == {("es", "en")}                     # Spanish -> English, never via English
    assert "[en] Origin Access Control" in s3.puts["processed/v1/transcript/subtitles.en.vtt"].decode()


def test_clipsensei_writes_in_english_whatever_the_spoken_language():
    go = load("generate_objectives")
    assert "Always write everything you\nproduce in British English" in go.SYSTEM_PROMPT
