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

    def put_object(self, Bucket, Key, Body, ContentType, CacheControl=None):
        self.puts[Key] = Body
        self.cache = getattr(self, "cache", {})
        self.cache[Key] = CacheControl

    def copy_object(self, Bucket, Key, CopySource, **kwargs):
        self.copies.append((CopySource["Key"], Key))


class FakeTable:
    def __init__(self, items=None):
        self.updates, self.items = [], dict(items or {})

    def update_item(self, **kwargs):
        self.updates.append(kwargs)

    def get_item(self, Key):
        item = self.items.get((Key["PK"], Key["SK"]))
        return {"Item": item} if item else {}


def spanish_transcribe_json(code="es-ES"):
    return json.dumps({"results": {"language_code": code,
                                   "transcripts": [{"transcript": "La partería salva vidas."}],
                                   "audio_segments": [{"start_time": "1.0", "transcript": "La partería salva vidas."}]}})


def test_spoken_language_is_read_from_transcribe_and_falls_back_to_english():
    pt = load("prepare_transcript")
    assert pt.spoken_language({"results": {"language_code": "es-US"}}) == "es"
    assert pt.spoken_language({"results": {"language_code": "el-GR"}}) == "el"
    assert pt.spoken_language({"results": {}}) == "en"                        # older jobs: no code
    assert pt.spoken_language({"results": {"language_code": "pt-BR"}}) == "pt"  # any language now, not just five
    assert pt.spoken_language({"results": {"language_code": "es-ES"}}, chosen="gl") == "gl"   # the creator's choice wins


def test_spanish_film_gets_spanish_subtitles_and_four_translation_targets():
    pt = load("prepare_transcript")
    s3 = FakeS3({"processed/v1/transcript/streamdojo-v1.json": spanish_transcribe_json(),
                 "processed/v1/transcript/streamdojo-v1.vtt": VTT})
    table = FakeTable()
    pt._s3, pt._table = s3, table
    result = pt.handler({"videoId": "v1"}, None)
    assert result["sourceLang"] == "es" and result["targets"] == ["en", "fr", "it", "el"]
    assert s3.puts["processed/v1/transcript/subtitles.es.vtt"].decode() == VTT    # no corrections: unchanged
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


# ---- educators' corrections: "toma seca" => "Tomaseca", applied after Transcribe ----

SPANISH_VTT = """WEBVTT

41
00:03:25.000 --> 00:03:27.000
Toma Seca,

42
00:03:27.000 --> 00:03:30.000
la toma seca no es para emborrachar.
"""


def test_corrections_fix_subtitles_and_transcript_but_never_timings():
    pt = load("prepare_transcript")
    transcribe_json = json.dumps({"results": {"language_code": "es-US",
                                              "transcripts": [{"transcript": "Toma Seca, la toma seca no es para emborrachar."}],
                                              "audio_segments": [{"start_time": "205", "transcript": "Toma Seca, la toma seca no es para emborrachar."}]}})
    s3 = FakeS3({"processed/v1/transcript/streamdojo-v1.json": transcribe_json,
                 "processed/v1/transcript/streamdojo-v1.vtt": SPANISH_VTT})
    table = FakeTable({("VOCAB", "LANG#es"): {"corrections": [{"from": "toma seca", "to": "Tomaseca"}]}})
    pt._s3, pt._table = s3, table
    result = pt.handler({"videoId": "v1"}, None)
    assert result["corrections"] == 1
    vtt = s3.puts["processed/v1/transcript/subtitles.es.vtt"].decode()
    assert "Tomaseca,\n" in vtt and "la Tomaseca no es" in vtt and "oma Seca" not in vtt
    assert "00:03:25.000 --> 00:03:27.000" in vtt and "\n41\n" in vtt          # timings and cue numbers untouched
    clean = json.loads(s3.puts["processed/v1/transcript/clean.json"])
    assert clean["segments"][0]["text"].startswith("Tomaseca, la Tomaseca")  # ClipSensei reads the fixed words


def test_corrections_match_whole_words_only_and_longest_first():
    pt = load("prepare_transcript")
    fixes = sorted([{"from": "toma", "to": "TOMA"}, {"from": "toma seca", "to": "Tomaseca"}],
                   key=lambda f: len(f["from"]), reverse=True)
    assert pt.correct("toma seca, tomate, toma", fixes) == "Tomaseca, tomate, TOMA"


# ---- "never translate": Tomaseca stays Tomaseca in every language ----

def test_protected_names_are_sent_with_do_not_translate_tags_and_come_back_clean():
    tr = load("translate_subtitles")
    vtt = "WEBVTT\n\n1\n00:03:25.000 --> 00:03:27.000\nTomaseca, & más\n\n2\n00:03:27.000 --> 00:03:30.000\nSin nombres aquí\n"
    s3, sent = FakeS3({"processed/v1/transcript/subtitles.es.vtt": vtt}), []
    table = FakeTable({("VOCAB", "LANG#es"): {"keep": ["Tomaseca"]}})

    class FakeTranslate:
        def translate_text(self, Text, SourceLanguageCode, TargetLanguageCode):
            sent.append(Text)
            # Translate leaves the tagged span alone and translates the rest (simulated)
            return {"TranslatedText": Text.replace("más", "more").replace("Sin nombres aquí", "No names here")}

    tr._s3, tr._table, tr._translate = s3, table, FakeTranslate()
    assert tr.handler({"videoId": "v1", "lang": "en", "sourceLang": "es"}, None)["ok"] is True
    assert sent[0] == '<span translate="no">Tomaseca</span>, &amp; más'      # tagged and HTML-escaped
    assert sent[1] == "Sin nombres aquí"                                       # no name: plain text, untouched
    out = s3.puts["processed/v1/transcript/subtitles.en.vtt"].decode()
    assert "Tomaseca, & more" in out and "<span" not in out and "&amp;" not in out
    assert "00:03:25.000 --> 00:03:27.000" in out


def test_without_a_never_translate_list_nothing_changes():
    tr = load("translate_subtitles")
    tr._table = FakeTable()
    assert tr.load_keep("es") == []
    assert tr.protect("Tomaseca", []) == ("Tomaseca", False)


def test_subtitle_files_are_never_cached_stale():
    tr = load("translate_subtitles")
    s3, table = FakeS3({"processed/v1/transcript/subtitles.es.v2.vtt": VTT}), FakeTable()

    class EchoTranslate:
        def translate_text(self, Text, SourceLanguageCode, TargetLanguageCode):
            return {"TranslatedText": Text}

    tr._s3, tr._table, tr._translate = s3, table, EchoTranslate()
    result = tr.handler({"videoId": "v1", "lang": "en", "sourceLang": "es", "version": 2}, None)
    assert result["key"] == "processed/v1/transcript/subtitles.en.v2.vtt"         # an edited version: a new file name
    assert s3.cache[result["key"]] == "no-cache"


def test_vocabulary_phrases_lose_transcribes_hyphens():
    pt = load("prepare_transcript")
    pt._table = FakeTable({("VOCAB", "LANG#es"): {"terms": ["Tomaseca", "los-de-allá", "los-de-acá"],
                                                 "corrections": [{"from": "toma seca", "to": "Tomaseca"}]}})
    fixes = pt.load_corrections("es")
    assert pt.correct("los-de-allá lo están convidando, los-de-acá con Los-de-allá", fixes) == \
        "los de allá lo están convidando, los de acá con los de allá"
    assert pt.correct("Toma Seca, mamá", fixes) == "Tomaseca, mamá"
    assert pt.correct("bien-lavadito", fixes) == "bien-lavadito"          # only the vocabulary's own phrases


# ---- Galician: detected, kept, and translated by Claude (Amazon Translate can't translate from Galician) ----

def test_a_galician_film_keeps_galician_and_gets_all_five_languages():
    pt = load("prepare_transcript")
    assert pt.spoken_language({"results": {"language_code": "gl-ES"}}) == "gl"
    s3 = FakeS3({"processed/v1/transcript/streamdojo-v1.json": spanish_transcribe_json("gl-ES"),
                 "processed/v1/transcript/streamdojo-v1.vtt": VTT})
    pt._s3, pt._table = s3, FakeTable()
    result = pt.handler({"videoId": "v1"}, None)
    assert result["sourceLang"] == "gl" and result["targets"] == ["en", "fr", "es", "it", "el"]
    assert "processed/v1/transcript/subtitles.gl.vtt" in s3.puts


GALICIAN = """WEBVTT

1
00:00:23.000 --> 00:00:25.000
Son Paula, son bióloga mariña.

2
00:01:48.000 --> 00:01:49.000
Para atopar os niños.
"""


class FakeClaude:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return {"output": {"message": {"content": [{"toolUse": {"input": {"lines": self.answers.pop(0)}}}]}}}


def test_galician_subtitles_are_translated_by_claude_line_for_line():
    tr = load("translate_subtitles")
    s3 = FakeS3({"processed/v1/transcript/subtitles.gl.vtt": GALICIAN})
    claude = FakeClaude(["I'm Paula, I'm a marine biologist.", "To find the nests."])
    tr._s3, tr._table, tr._bedrock, tr.MODEL_ID = s3, FakeTable({("VOCAB", "LANG#gl"): {"keep": ["Paula"]}}), claude, "model"

    class NoTranslate:
        def translate_text(self, **kwargs):
            raise AssertionError("Amazon Translate can't translate from Galician")

    tr._translate = NoTranslate()
    assert tr.handler({"videoId": "v1", "lang": "en", "sourceLang": "gl"}, None)["ok"] is True
    out = s3.puts["processed/v1/transcript/subtitles.en.vtt"].decode()
    assert "I'm Paula, I'm a marine biologist." in out and "To find the nests." in out
    assert "00:01:48.000 --> 00:01:49.000" in out
    system = claude.calls[0]["system"][0]["text"]
    assert "from Galician into British English" in system and "Paula" in system


def test_a_wrong_number_of_lines_is_retried_then_reported_not_written():
    tr = load("translate_subtitles")
    s3 = FakeS3({"processed/v1/transcript/subtitles.gl.vtt": GALICIAN})
    tr._s3, tr._table, tr._bedrock, tr.MODEL_ID = s3, FakeTable(), FakeClaude(["one line only"], ["still one"]), "model"
    assert tr.handler({"videoId": "v1", "lang": "fr", "sourceLang": "gl"}, None) == {"lang": "fr", "ok": False}
    assert "processed/v1/transcript/subtitles.fr.vtt" not in s3.puts


# ---- imported subtitles: used as they are; only missing languages are translated ----

def test_imported_subtitles_become_tracks_and_the_transcript():
    pt = load("prepare_transcript")
    gl = "WEBVTT\n\n1\n00:00:23.000 --> 00:00:25.000\nSon Paula,\nson bióloga mariña.\n\n2\n01:01:48.500 --> 01:01:49.000\nPara atopar os niños.\n"
    en = "WEBVTT\n\n1\n00:00:23.000 --> 00:00:25.000\nI'm Paula.\n"
    s3 = FakeS3({"processed/v1/transcript/imported/gl.vtt": gl, "processed/v1/transcript/imported/en.vtt": en})
    table = FakeTable({("VIDEO#v1", "META"): {"importedSubtitles": ["gl", "en"], "importMain": "gl"}})
    pt._s3, pt._table = s3, table
    result = pt.handler({"videoId": "v1", "transcribe": {"jobName": "", "imported": True}}, None)
    assert result["sourceLang"] == "gl" and result["targets"] == ["fr", "es", "it", "el"]     # English was imported
    assert s3.puts["processed/v1/transcript/subtitles.gl.vtt"].decode() == gl                  # used exactly as given
    assert s3.puts["processed/v1/transcript/subtitles.en.vtt"].decode() == en
    clean = json.loads(s3.puts["processed/v1/transcript/clean.json"])
    assert clean["segments"] == [{"start": "00:23", "text": "Son Paula, son bióloga mariña."},
                                 {"start": "61:48", "text": "Para atopar os niños."}]
    values = table.updates[0]["ExpressionAttributeValues"]
    assert values[":src"] == "gl" and values[":langs"] == {"gl", "en"}


def test_a_reprocess_reimports_into_the_new_subtitle_version():
    pt = load("prepare_transcript")
    gl = "WEBVTT\n\n1\n00:00:23.000 --> 00:00:25.000\nSon Paula.\n"
    s3 = FakeS3({"processed/v1/transcript/imported/gl.vtt": gl})
    pt._s3 = s3
    pt._table = FakeTable({("VIDEO#v1", "META"): {"importedSubtitles": ["gl"], "importMain": "gl"}})
    pt.handler({"videoId": "v1", "transcribe": {"imported": True}, "subtitleVersion": 3}, None)
    assert "processed/v1/transcript/subtitles.gl.v3.vtt" in s3.puts


def test_an_unsure_guess_warns_the_educator_and_a_chosen_language_never_does():
    pt = load("prepare_transcript")
    unsure = {"results": {"language_identification": [{"code": "es-ES", "score": "0.4357"}, {"code": "gl-ES", "score": "0.38"}]}}
    warning = pt.language_warning(unsure)
    assert "es-ES" in warning and "44%" in warning
    assert pt.language_warning({"results": {"language_identification": [{"code": "es-ES", "score": "0.93"}]}}) == ""
    assert pt.language_warning(unsure, chosen="gl") == ""
    assert pt.language_warning({"results": {}}) == ""


def test_the_warning_is_saved_on_the_lesson():
    pt = load("prepare_transcript")
    raw = json.loads(spanish_transcribe_json())
    raw["results"]["language_identification"] = [{"code": "es-ES", "score": "0.44"}]
    s3 = FakeS3({"processed/v1/transcript/streamdojo-v1.json": json.dumps(raw),
                 "processed/v1/transcript/streamdojo-v1.vtt": VTT})
    table = FakeTable()
    pt._s3, pt._table = s3, table
    pt.handler({"videoId": "v1"}, None)
    update = table.updates[0]
    assert "languageWarning = :warn" in update["UpdateExpression"] and "44%" in update["ExpressionAttributeValues"][":warn"]
    # a chosen language: no warning, and an old one is removed
    table2 = FakeTable()
    pt._table = table2
    pt.handler({"videoId": "v1", "transcribe": {"language": "gl"}}, None)
    assert table2.updates[0]["ExpressionAttributeValues"][":src"] == "gl"
    assert table2.updates[0]["UpdateExpression"].endswith("REMOVE linesToCheck, checkedLines, languageWarning")


# ---- "Lines to check": words Transcribe was unsure of ----

def test_unsure_words_are_mapped_to_their_subtitle_lines():
    pt = load("prepare_transcript")
    vtt = ("WEBVTT\n\n1\n00:00:23.000 --> 00:00:24.000\nSom Paula,\n\n"
           "2\n00:00:33.000 --> 00:00:37.000\nDende pequena interesoume moito amar porque eu vía\n")
    items = [{"type": "pronunciation", "start_time": "23.1", "alternatives": [{"content": "Som", "confidence": "0.42"}]},
             {"type": "pronunciation", "start_time": "23.5", "alternatives": [{"content": "Paula", "confidence": "0.99"}]},
             {"type": "pronunciation", "start_time": "35.2", "alternatives": [{"content": "amar", "confidence": "0.31"}]},
             {"type": "punctuation", "alternatives": [{"content": ",", "confidence": "0.0"}]}]
    assert pt.unsure_lines({"results": {"items": items}}, vtt) == [{"index": 0, "words": ["Som"]}, {"index": 1, "words": ["amar"]}]
