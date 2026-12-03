"""Custom vocabulary for Amazon Transcribe: the educator API that manages it, and the
start-transcription function that attaches it (only when READY). No AWS calls."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "src" / name / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeTranscribe:
    """Vocabularies by name -> state, and every call made."""
    def __init__(self, states=None):
        self.states, self.calls = dict(states or {}), []

    def get_vocabulary(self, VocabularyName):
        if VocabularyName not in self.states:
            raise RuntimeError("NotFoundException")
        return {"VocabularyState": self.states[VocabularyName], "FailureReason": "bad character" if self.states[VocabularyName] == "FAILED" else None}

    def create_vocabulary(self, **kwargs):
        self.calls.append(("create", kwargs))
        self.states[kwargs["VocabularyName"]] = "PENDING"

    def update_vocabulary(self, **kwargs):
        self.calls.append(("update", kwargs))
        self.states[kwargs["VocabularyName"]] = "PENDING"

    def delete_vocabulary(self, VocabularyName):
        self.calls.append(("delete", VocabularyName))
        self.states.pop(VocabularyName)

    def start_transcription_job(self, **kwargs):
        self.calls.append(("start", kwargs))


# ---- start_transcription -------------------------------------------------------------------

class NoImports:
    """The lesson's META item: no subtitles were uploaded unless the test says so."""
    def __init__(self, item=None):
        self.item = item

    def get_item(self, Key):
        return {"Item": self.item} if self.item else {}


def starter(states, lesson=None):
    m = load("start_transcription")
    m.MEDIA_BUCKET, m.ENVIRONMENT = "media", "dev"
    m._clients = {"transcribe": FakeTranscribe(states), "table": NoImports(lesson)}
    return m


def test_language_is_detected_from_the_five_streamdojo_languages():
    m = starter({})
    m.handler({"videoId": "v1"}, None)
    (_, job), = m._clients["transcribe"].calls
    assert job["IdentifyLanguage"] is True and "LanguageCode" not in job
    assert {code.split("-")[0] for code in job["LanguageOptions"]} == {"en", "fr", "es", "it", "el", "gl"}   # + Galician
    assert job["Subtitles"]["Formats"] == ["vtt"]
    assert job["Media"]["MediaFileUri"] == "s3://media/processed/v1/audio.m4a"
    assert "LanguageIdSettings" not in job                      # no vocabularies yet: nothing attached


def test_only_ready_vocabularies_are_attached():
    m = starter({"streamdojo-dev-es-ES": "READY", "streamdojo-dev-es-US": "PENDING", "streamdojo-dev-fr-FR": "FAILED"})
    result = m.handler({"videoId": "v1"}, None)
    (_, job), = m._clients["transcribe"].calls
    assert job["LanguageIdSettings"] == {"es-ES": {"VocabularyName": "streamdojo-dev-es-ES"}}
    assert result["vocabularies"] == ["es-ES"]


# ---- educator API ----------------------------------------------------------------------------

class FakeTable:
    def __init__(self):
        self.items = {}

    def get_item(self, Key):
        item = self.items.get((Key["PK"], Key["SK"]))
        return {"Item": dict(item)} if item else {}

    def put_item(self, Item, **kwargs):
        self.items[(Item["PK"], Item["SK"])] = dict(Item)

    def delete_item(self, Key):
        self.items.pop((Key["PK"], Key["SK"]), None)

    def query(self, **kwargs):
        return {"Items": [dict(i) for i in self.items.values()]}


def educator(states=None):
    m = load("educator")
    m.TABLE_NAME = "app"
    m._tables = {"app": FakeTable()}
    m._clients = {"transcribe": FakeTranscribe(states)}
    return m


def call(m, method, resource, params=None, body=None, groups="educators"):
    return m.handler({"httpMethod": method, "resource": resource, "pathParameters": params,
                      "body": json.dumps(body) if body is not None else None,
                      "requestContext": {"authorizer": {"claims": {"sub": "edu-1", "cognito:groups": groups}}}}, None)


def test_saving_spanish_words_creates_one_vocabulary_per_spanish_variant():
    m = educator()
    res = call(m, "PUT", "/vocabulary/{lang}", {"lang": "es"}, {"terms": ["partería", "Tomaseca", "los de allá", "partería", ""]})
    assert res["statusCode"] == 200
    created = [(kind, c["VocabularyName"], c["LanguageCode"], c["Phrases"]) for kind, c in m._clients["transcribe"].calls]
    assert created == [("create", "streamdojo-dev-es-ES", "es-ES", ["partería", "Tomaseca", "los-de-allá"]),
                       ("create", "streamdojo-dev-es-US", "es-US", ["partería", "Tomaseca", "los-de-allá"])]
    assert m._tables["app"].items[("VOCAB", "LANG#es")]["terms"] == ["partería", "Tomaseca", "los-de-allá"]


def test_existing_vocabulary_is_updated_and_an_empty_list_removes_it():
    m = educator({"streamdojo-dev-fr-FR": "READY"})
    call(m, "PUT", "/vocabulary/{lang}", {"lang": "fr"}, {"terms": ["sage-femme"]})
    assert m._clients["transcribe"].calls[0][0] == "update"
    m._clients["transcribe"].states["streamdojo-dev-fr-FR"] = "READY"
    call(m, "PUT", "/vocabulary/{lang}", {"lang": "fr"}, {"terms": []})
    assert m._clients["transcribe"].calls[-1] == ("delete", "streamdojo-dev-fr-FR")
    assert ("VOCAB", "LANG#fr") not in m._tables["app"].items


def test_bad_words_and_unknown_languages_are_refused_before_transcribe_sees_them():
    m = educator()
    for body in ({"terms": ["COVID 19"]}, {"terms": ["a_b"]}, {"terms": "partería"}, {"terms": ["x"] * 301}):
        assert call(m, "PUT", "/vocabulary/{lang}", {"lang": "es"}, body)["statusCode"] == 400
    assert call(m, "PUT", "/vocabulary/{lang}", {"lang": "de"}, {"terms": ["Hebamme"]})["statusCode"] == 400
    assert m._clients["transcribe"].calls == []


def test_a_change_still_being_applied_is_not_overwritten():
    m = educator({"streamdojo-dev-it-IT": "PENDING"})
    assert call(m, "PUT", "/vocabulary/{lang}", {"lang": "it"}, {"terms": ["levatrice"]})["statusCode"] == 409


def test_educators_see_words_and_status_for_every_language():
    m = educator({"streamdojo-dev-es-ES": "READY", "streamdojo-dev-es-US": "FAILED"})
    m._tables["app"].put_item(Item={"PK": "VOCAB", "SK": "LANG#es", "terms": ["los-de-allá"]})
    body = json.loads(call(m, "GET", "/vocabulary")["body"])
    spanish = next(l for l in body["languages"] if l["lang"] == "es")
    assert spanish["terms"] == ["los de allá"]
    assert [(v["dialect"], v["state"]) for v in spanish["vocabularies"]] == [("es-ES", "READY"), ("es-US", "FAILED")]
    assert spanish["vocabularies"][1]["reason"] == "bad character"
    assert [l["lang"] for l in body["languages"]] == ["en", "es", "fr", "it", "el", "gl"]


def test_only_educators_can_manage_vocabulary():
    m = educator()
    assert call(m, "GET", "/vocabulary", groups="learners")["statusCode"] == 403


def test_corrections_are_saved_without_touching_transcribe():
    m = educator({"streamdojo-dev-es-ES": "READY", "streamdojo-dev-es-US": "READY"})
    m._tables["app"].put_item(Item={"PK": "VOCAB", "SK": "LANG#es", "terms": ["Tomaseca"]})
    res = call(m, "PUT", "/vocabulary/{lang}", {"lang": "es"},
               {"terms": ["Tomaseca"], "corrections": [{"from": " toma   seca ", "to": "Tomaseca"}]})
    assert res["statusCode"] == 200 and "next upload" in json.loads(res["body"])["message"]
    assert m._clients["transcribe"].calls == []                       # same words: no new vocabulary build
    assert m._tables["app"].items[("VOCAB", "LANG#es")]["corrections"] == [{"from": "toma seca", "to": "Tomaseca"}]


def test_bad_corrections_are_refused():
    m = educator()
    for fixes in ([{"from": "", "to": "x"}], [{"from": "a", "to": "b"}], [{"from": "00:01 --> 00:02", "to": "x"}],
                  "toma seca => Tomaseca", [{"from": "ok", "to": "x"}] * 201):
        assert call(m, "PUT", "/vocabulary/{lang}", {"lang": "es"}, {"terms": [], "corrections": fixes})["statusCode"] == 400


def test_corrections_alone_keep_the_language_item():
    m = educator()
    call(m, "PUT", "/vocabulary/{lang}", {"lang": "es"}, {"terms": [], "corrections": [{"from": "toma seca", "to": "Tomaseca"}]})
    assert ("VOCAB", "LANG#es") in m._tables["app"].items
    body = json.loads(call(m, "GET", "/vocabulary")["body"])
    assert next(l for l in body["languages"] if l["lang"] == "es")["corrections"][0]["to"] == "Tomaseca"


def test_never_translate_names_are_saved_and_validated():
    m = educator()
    res = call(m, "PUT", "/vocabulary/{lang}", {"lang": "es"}, {"terms": [], "keep": ["Tomaseca", " María  Reyes Castro ", "tomaseca"]})
    assert res["statusCode"] == 200
    assert m._tables["app"].items[("VOCAB", "LANG#es")]["keep"] == ["Tomaseca", "María Reyes Castro"]
    assert m._clients["transcribe"].calls == []
    for bad in (["<b>x</b>"], ["123"], "Tomaseca", ["x"] * 201):
        assert call(m, "PUT", "/vocabulary/{lang}", {"lang": "es"}, {"terms": [], "keep": bad})["statusCode"] == 400


def test_lists_missing_from_a_save_are_kept_not_wiped():
    m = educator({"streamdojo-dev-es-ES": "READY", "streamdojo-dev-es-US": "READY"})
    m._tables["app"].put_item(Item={"PK": "VOCAB", "SK": "LANG#es", "terms": ["Tomaseca"],
                                    "corrections": [{"from": "toma seca", "to": "Tomaseca"}], "keep": ["Tomaseca"]})
    call(m, "PUT", "/vocabulary/{lang}", {"lang": "es"}, {"terms": ["Tomaseca"]})        # an old page: words only
    saved = m._tables["app"].items[("VOCAB", "LANG#es")]
    assert saved["corrections"] == [{"from": "toma seca", "to": "Tomaseca"}] and saved["keep"] == ["Tomaseca"]
    call(m, "PUT", "/vocabulary/{lang}", {"lang": "es"}, {"keep": []})                    # [] clears on purpose
    assert m._tables["app"].items[("VOCAB", "LANG#es")]["keep"] == []


def test_imported_subtitles_mean_no_transcribe_job():
    m = starter({}, lesson={"importedSubtitles": ["gl", "en"]})
    result = m.handler({"videoId": "v1"}, None)
    assert result == {"videoId": "v1", "jobName": "", "imported": True, "language": "", "vocabularies": []}
    assert m._clients["transcribe"].calls == []


def test_a_chosen_language_is_used_exactly_with_its_vocabulary():
    m = starter({"streamdojo-dev-gl-ES": "READY"}, lesson={"spokenLanguage": "gl"})
    result = m.handler({"videoId": "v1"}, None)
    (_, job), = m._clients["transcribe"].calls
    assert job["LanguageCode"] == "gl-ES" and "IdentifyLanguage" not in job and "LanguageOptions" not in job
    assert job["Settings"] == {"VocabularyName": "streamdojo-dev-gl-ES"}
    assert result["language"] == "gl"


def test_a_language_transcribe_cant_hear_falls_back_to_detection():
    m = starter({}, lesson={"spokenLanguage": "qu"})                     # Quechua: upload subtitles instead
    m.handler({"videoId": "v1"}, None)
    (_, job), = m._clients["transcribe"].calls
    assert job["IdentifyLanguage"] is True and "LanguageCode" not in job
