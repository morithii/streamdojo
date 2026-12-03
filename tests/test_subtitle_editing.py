"""Editable subtitles: an educator fixes a line; the original-language fix rebuilds the translations.
Fake DynamoDB, S3 and Lambda - no AWS calls."""
import importlib.util
import json
from pathlib import Path

from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parent.parent

ES = """WEBVTT

1
00:03:25.000 --> 00:03:27.000
Toma Seca,

2
00:03:27.000 --> 00:03:30.000
la toma seca no es para emborrachar.
"""
EN = ES.replace("Toma Seca,", "Dry Tom,").replace("la toma seca no es para emborrachar.", "dry tom is not to get drunk.")


def load():
    spec = importlib.util.spec_from_file_location("educator", ROOT / "src" / "educator" / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeTable:
    def __init__(self, item):
        self.item = item

    def get_item(self, Key):
        return {"Item": dict(self.item)} if self.item else {}

    def update_item(self, **kwargs):
        values = kwargs["ExpressionAttributeValues"]
        if kwargs["UpdateExpression"] == "ADD checkedLines :lines":       # fixed lines come off "Lines to check"
            self.item["checkedLines"] = set(self.item.get("checkedLines", set())) | values[":lines"]
            return
        if "subtitleVersion" in self.item and self.item["subtitleVersion"] != values[":old"]:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        self.item.update(subtitleVersion=values[":new"], subtitlesEditedBy=values[":u"])


class FakeS3:
    def __init__(self, files):
        self.files, self.cache = dict(files), {}

    def get_object(self, Bucket, Key):
        body = self.files[Key]

        class Body:
            def read(self_inner):
                return body.encode()
        return {"Body": Body()}

    def put_object(self, Bucket, Key, Body, ContentType, CacheControl=None):
        self.files[Key], self.cache[Key] = Body.decode(), CacheControl


class FakeLambda:
    def __init__(self):
        self.calls = []

    def invoke(self, FunctionName, InvocationType, Payload):
        self.calls.append((InvocationType, json.loads(Payload)))


def setup(version=None, source="es"):
    m = load()
    m.TABLE_NAME, m.MEDIA_BUCKET, m.TRANSLATE_FUNCTION = "app", "media", "translate-fn"
    lesson = {"PK": "VIDEO#v1", "SK": "META", "subtitleLanguages": {"es", "en", "fr"}, "sourceLanguage": source,
              "transcriptPath": "processed/v1/transcript/clean.json"}
    if version:
        lesson["subtitleVersion"] = version
    suffix = f".v{version}" if version else ""
    files = {f"processed/v1/transcript/subtitles.es{suffix}.vtt": ES, f"processed/v1/transcript/subtitles.en{suffix}.vtt": EN,
             f"processed/v1/transcript/subtitles.fr{suffix}.vtt": EN}
    m._tables = {"app": FakeTable(lesson)}
    m._clients = {"s3": FakeS3(files), "lambda": FakeLambda()}
    return m


def save(m, lang, body, groups="educators"):
    return m.handler({"httpMethod": "PUT", "resource": "/lessons/{videoId}/subtitles/{lang}",
                      "pathParameters": {"videoId": "v1", "lang": lang}, "body": json.dumps(body),
                      "requestContext": {"authorizer": {"claims": {"sub": "edu-1", "cognito:groups": groups}}}}, None)


def test_fixing_the_original_saves_a_new_version_and_retranslates_the_rest():
    m = setup()
    res = save(m, "es", {"version": 0, "cues": [{"index": 0, "text": "Tomaseca,"}]})
    assert res["statusCode"] == 200
    body = json.loads(res["body"])
    assert body["version"] == 1 and sorted(body["retranslating"]) == ["en", "fr"]
    files, cache = m._clients["s3"].files, m._clients["s3"].cache
    fixed = files["processed/v1/transcript/subtitles.es.v1.vtt"]
    assert "Tomaseca,\n" in fixed and "00:03:25.000 --> 00:03:27.000" in fixed and "la toma seca no es" in fixed
    assert files["processed/v1/transcript/subtitles.es.vtt"] == ES                           # the old version is kept
    assert "processed/v1/transcript/subtitles.en.v1.vtt" in files                             # copied: never missing
    assert all(cache[k] == "no-cache" for k in cache)
    calls = m._clients["lambda"].calls
    assert {c[1]["lang"] for c in calls} == {"en", "fr"} and all(c[0] == "Event" and c[1]["version"] == 1 for c in calls)
    clean = json.loads(files["processed/v1/transcript/clean.json"])
    assert clean["segments"][0] == {"start": "03:25", "text": "Tomaseca,"}                    # ClipSensei reads the fix
    assert m._tables["app"].item["subtitleVersion"] == 1


def test_fixing_a_translation_changes_only_that_language():
    m = setup(version=1)
    res = save(m, "en", {"version": 1, "cues": [{"index": 0, "text": "Tomaseca,"}]})
    assert json.loads(res["body"])["retranslating"] == []
    assert m._clients["lambda"].calls == []
    assert "Tomaseca," in m._clients["s3"].files["processed/v1/transcript/subtitles.en.v2.vtt"]
    assert "processed/v1/transcript/clean.json" not in m._clients["s3"].files


def test_a_stale_page_cannot_overwrite_newer_edits():
    m = setup(version=2)
    res = save(m, "es", {"version": 1, "cues": [{"index": 0, "text": "x"}]})
    assert res["statusCode"] == 409 and json.loads(res["body"])["code"] == "SUBTITLES_CHANGED"


def test_bad_edits_are_refused():
    m = setup()
    for cues in ([{"index": 5, "text": "x"}], [{"index": "0", "text": "x"}], [{"index": 0, "text": "  "}],
                 [{"index": 0, "text": "a --> b"}], [{"index": 0, "text": "x" * 501}], []):
        assert save(m, "es", {"version": 0, "cues": cues})["statusCode"] == 400
    assert save(m, "it", {"version": 0, "cues": [{"index": 0, "text": "x"}]})["statusCode"] == 404


def test_a_blank_line_in_an_edit_cannot_break_the_file():
    m = setup()
    save(m, "es", {"version": 0, "cues": [{"index": 1, "text": "la Tomaseca\n\n\nno es para emborrachar."}]})
    fixed = m._clients["s3"].files["processed/v1/transcript/subtitles.es.v1.vtt"]
    assert "la Tomaseca\nno es para emborrachar." in fixed and fixed.count("-->") == 2


def test_only_educators_can_edit_subtitles():
    m = setup()
    assert save(m, "es", {"version": 0, "cues": [{"index": 0, "text": "x"}]}, groups="learners")["statusCode"] == 403


def test_saving_a_fix_to_the_original_takes_it_off_the_lines_to_check():
    m = setup()
    save(m, "es", {"version": 0, "cues": [{"index": 0, "text": "Tomaseca,"}]})
    assert m._tables["app"].item["checkedLines"] == {0}
