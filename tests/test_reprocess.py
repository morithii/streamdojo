"""Re-processing a lesson that isn't published yet (fake AWS, no calls)."""
import importlib.util
import json
from pathlib import Path

from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "src" / name / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeTable:
    def __init__(self, items=None):
        self.items = {(i["PK"], i["SK"]): dict(i) for i in (items or [])}

    def get_item(self, Key):
        item = self.items.get((Key["PK"], Key["SK"]))
        return {"Item": dict(item)} if item else {}

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues, ConditionExpression=None, **kwargs):
        item = self.items[(Key["PK"], Key["SK"])]
        if ConditionExpression and "reprocessStartedAt" in ConditionExpression and \
                item.get("reprocessStartedAt", -1) >= ExpressionAttributeValues[":cutoff"]:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        item.update(reprocessStartedAt=ExpressionAttributeValues[":ts"], reprocessMode=ExpressionAttributeValues[":m"])


class FakeStepFunctions:
    def __init__(self):
        self.runs = []

    def start_execution(self, stateMachineArn, name, input):
        self.runs.append((stateMachineArn, name, json.loads(input)))


def lesson(**extra):
    return {"PK": "VIDEO#v1", "SK": "META", "processingStatus": "READY", "objectivesStatus": "DRAFT_READY",
            "captionStatus": "READY", "transcriptPath": "processed/v1/transcript/clean.json", **extra}


def setup(item):
    m = load("educator")
    m.TABLE_NAME, m.PIPELINE_ARN = "app", "arn:pipeline"
    m._tables = {"app": FakeTable([item])}
    m._clients = {"stepfunctions": FakeStepFunctions()}
    return m


def reprocess(m, mode, groups="educators"):
    return m.handler({"httpMethod": "POST", "resource": "/lessons/{videoId}/reprocess", "pathParameters": {"videoId": "v1"},
                      "body": json.dumps({"mode": mode}),
                      "requestContext": {"authorizer": {"claims": {"sub": "edu-1", "cognito:groups": groups}}}}, None)


def test_redraft_starts_the_pipeline_in_draft_mode():
    m = setup(lesson())
    assert reprocess(m, "draft")["statusCode"] == 202
    (arn, name, run), = m._clients["stepfunctions"].runs
    assert arn == "arn:pipeline" and name.startswith("reprocess-v1") and run == {"videoId": "v1", "reprocess": "draft"}


def test_retranscribe_gets_a_new_job_name_and_the_next_subtitle_version():
    m = setup(lesson(subtitleVersion=2))
    assert reprocess(m, "captions")["statusCode"] == 202
    run = m._clients["stepfunctions"].runs[0][2]
    assert run["reprocess"] == "captions" and run["jobName"].startswith("streamdojo-v1-r") and run["subtitleVersion"] == 3


def test_published_lessons_and_unready_videos_are_refused():
    assert reprocess(setup(lesson(objectivesStatus="PUBLISHED")), "draft")["statusCode"] == 409
    assert reprocess(setup(lesson(processingStatus="FAILED")), "captions")["statusCode"] == 409
    assert reprocess(setup(lesson(captionStatus="FAILED")), "draft")["statusCode"] == 409       # no transcript yet
    assert reprocess(setup(lesson(captionStatus="FAILED")), "captions")["statusCode"] == 202    # ...but this fixes it


def test_only_one_reprocess_at_a_time():
    m = setup(lesson())
    assert reprocess(m, "draft")["statusCode"] == 202
    assert reprocess(m, "draft")["statusCode"] == 409
    assert len(m._clients["stepfunctions"].runs) == 1


def test_bad_mode_and_non_educators_are_refused():
    m = setup(lesson())
    assert reprocess(m, "everything")["statusCode"] == 400
    assert reprocess(m, "draft", groups="creators")["statusCode"] == 403


# ---- the pipeline's Lambdas honour a re-process ----

def test_start_transcription_uses_the_reprocess_job_name():
    st = load("start_transcription")

    class FakeTranscribe:
        def get_vocabulary(self, VocabularyName):
            raise RuntimeError("NotFound")

        def start_transcription_job(self, **kwargs):
            self.job = kwargs

    class NoImports:
        def get_item(self, Key):
            return {}

    st._clients = {"transcribe": FakeTranscribe(), "table": NoImports()}
    assert st.handler({"videoId": "v1", "jobName": "streamdojo-v1-r1"}, None)["jobName"] == "streamdojo-v1-r1"
    assert st.handler({"videoId": "v1"}, None)["jobName"] == "streamdojo-v1"


class AppAndKeys:
    """Two fake tables for ClipSensei: OBJ# items with a status."""
    def __init__(self, items):
        self.items = {(i["PK"], i["SK"]): dict(i) for i in items}
        self.deleted = []

    def query(self, **kwargs):
        return {"Items": [dict(i) for i in self.items.values()]}

    def delete_item(self, Key):
        self.deleted.append(Key["SK"])
        self.items.pop((Key["PK"], Key["SK"]), None)


def test_a_redraft_removes_old_draft_objectives_but_never_published_ones():
    go = load("generate_objectives")
    go.TABLE_NAME, go.KEYS_TABLE_NAME = "app", "keys"
    app = AppAndKeys([{"PK": "VIDEO#v1", "SK": "META"}, {"PK": "VIDEO#v1", "SK": "OBJ#obj1", "status": "DRAFT"},
                      {"PK": "VIDEO#v1", "SK": "OBJ#obj4", "status": "DRAFT"}, {"PK": "VIDEO#v1", "SK": "OBJ#old", "status": "PUBLISHED"}])
    keys = AppAndKeys([{"PK": "VIDEO#v1", "SK": "OBJ#obj4", "status": "DRAFT"}])
    go._clients = {"table:app": app, "table:keys": keys}
    go.remove_old_drafts("v1")
    assert sorted(app.deleted) == ["OBJ#obj1", "OBJ#obj4"] and keys.deleted == ["OBJ#obj4"]
    assert ("VIDEO#v1", "META") in app.items                                        # never the lesson itself


def test_retranscribe_can_set_or_clear_the_spoken_language():
    m = setup(lesson())

    calls = []
    original = m._tables["app"].update_item

    def spy(**kwargs):
        calls.append(kwargs)
        return original(**kwargs)

    m._tables["app"].update_item = spy
    m.handler({"httpMethod": "POST", "resource": "/lessons/{videoId}/reprocess", "pathParameters": {"videoId": "v1"},
               "body": json.dumps({"mode": "captions", "spokenLanguage": "gl"}),
               "requestContext": {"authorizer": {"claims": {"sub": "edu-1", "cognito:groups": "educators"}}}}, None)
    assert ", spokenLanguage = :spoken" in calls[0]["UpdateExpression"]
    assert calls[0]["ExpressionAttributeValues"][":spoken"] == "gl"


def test_the_review_page_gets_live_progress():
    m = setup(lesson(reprocessStartedAt=1700000000, reprocessMode="captions", stage="TRANSLATING",
                     subtitleLanguages={"gl", "en"}, objectivesStatus="DRAFT_READY"))
    m.KEYS_TABLE_NAME = "keys"

    class Empty:
        def query(self, **kwargs):
            return {"Items": []}

    m._tables["app"].query = Empty().query
    m._tables["keys"] = Empty()
    body = json.loads(m.handler({"httpMethod": "GET", "resource": "/lessons/{videoId}/objectives", "pathParameters": {"videoId": "v1"},
                                 "body": None, "requestContext": {"authorizer": {"claims": {"sub": "e", "cognito:groups": "educators"}}}},
                                None)["body"])
    assert body["progress"].pop("durationMs") is None                # no length yet: the bar assumes ~5 minutes
    assert body["progress"] == {"reprocessStartedAt": 1700000000, "reprocessMode": "captions", "stage": "TRANSLATING",
                                "captionStatus": "READY", "objectivesStatus": "DRAFT_READY", "languages": ["en", "gl"]}


def test_the_dashboard_lists_drafts_with_their_progress():
    m = setup(lesson(reprocessStartedAt=1700000000, reprocessMode="draft", stage="DRAFTING", GSI1PK="DRAFTS"))

    def query(**kwargs):
        return {"Items": [dict(m._tables["app"].items[("VIDEO#v1", "META")], videoId="v1")]}

    m._tables["app"].query = query
    body = json.loads(m.handler({"httpMethod": "GET", "resource": "/lessons", "pathParameters": None, "body": None,
                                 "requestContext": {"authorizer": {"claims": {"sub": "e", "cognito:groups": "educators"}}}},
                                None)["body"])
    assert body["lessons"][0]["progress"]["reprocessMode"] == "draft"
    assert body["lessons"][0]["progress"]["stage"] == "DRAFTING"


# ---- a published lesson can go back to draft, but only before anyone has practised it ----

class Lessons:
    """Fake app table for unpublishing: items by key, a Query by PK + SK prefix, updates and deletes."""
    def __init__(self, items):
        self.items = {(i["PK"], i["SK"]): dict(i) for i in items}
        self.deleted = []

    def get_item(self, Key):
        item = self.items.get((Key["PK"], Key["SK"]))
        return {"Item": dict(item)} if item else {}

    def query(self, KeyConditionExpression, **kwargs):
        values = KeyConditionExpression.get_expression()["values"]
        pk, prefix = values[0].get_expression()["values"][1], values[1].get_expression()["values"][1]
        return {"Items": [dict(i) for k, i in self.items.items() if k[0] == pk and k[1].startswith(prefix)]}

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues, **kwargs):
        item = self.items[(Key["PK"], Key["SK"])]
        if kwargs.get("ConditionExpression") == "objectivesStatus = :pub" and item.get("objectivesStatus") != "PUBLISHED":
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        if ":draft" in ExpressionAttributeValues:
            item.update(objectivesStatus="DRAFT_READY", GSI1PK="DRAFTS", previousTopic=ExpressionAttributeValues[":topic"])
            for gone in ("topicId", "topicName", "publishedAt"):
                item.pop(gone, None)
        if ":d" in ExpressionAttributeValues:
            item["status"] = "DRAFT"
            item.pop("topicId", None)

    def delete_item(self, Key):
        self.deleted.append((Key["PK"], Key["SK"]))


def published(*extra):
    return [{"PK": "VIDEO#v1", "SK": "META", "objectivesStatus": "PUBLISHED", "GSI1PK": "CATALOGUE", "topicId": "paula",
             "topicName": "Paula in Spain", "createdAt": "2026-12-03T13:00:00Z"},
            {"PK": "VIDEO#v1", "SK": "OBJ#obj1", "status": "PUBLISHED", "topicId": "paula"}, *extra]


def unpublish(m):
    return m.handler({"httpMethod": "POST", "resource": "/lessons/{videoId}/unpublish", "pathParameters": {"videoId": "v1"},
                      "body": "{}", "requestContext": {"authorizer": {"claims": {"sub": "edu-1", "cognito:groups": "educators"}}}}, None)


def unpublisher(items):
    m = load("educator")
    m.TABLE_NAME, m.KEYS_TABLE_NAME = "app", "keys"
    app, keys = Lessons(items), Lessons([{"PK": "VIDEO#v1", "SK": "OBJ#obj1", "status": "PUBLISHED", "topicId": "paula"}])
    m._tables = {"app": app, "keys": keys}
    return m, app, keys


def test_a_lesson_nobody_has_practised_goes_back_to_draft_and_leaves_the_catalogue():
    m, app, keys = unpublisher(published())
    assert unpublish(m)["statusCode"] == 200
    lesson = app.items[("VIDEO#v1", "META")]
    assert lesson["objectivesStatus"] == "DRAFT_READY" and lesson["GSI1PK"] == "DRAFTS" and "topicId" not in lesson
    assert lesson["previousTopic"] == "Paula in Spain"                          # pre-filled when republishing
    assert app.items[("VIDEO#v1", "OBJ#obj1")]["status"] == "DRAFT" and keys.items[("VIDEO#v1", "OBJ#obj1")]["status"] == "DRAFT"
    assert ("TOPIC#paula", "LESSON#v1") in app.deleted


def test_a_lesson_learners_have_practised_stays_published():
    m, app, _ = unpublisher(published({"PK": "VIDEO#v1", "SK": "LEARNER#u1#OBJ#obj1", "nextReviewAt": "2026-12-10"}))
    res = unpublish(m)
    assert res["statusCode"] == 409 and json.loads(res["body"])["code"] == "LEARNERS_STARTED"
    assert app.items[("VIDEO#v1", "META")]["objectivesStatus"] == "PUBLISHED"


def test_only_a_published_lesson_can_be_moved_back():
    m, _, _ = unpublisher([{"PK": "VIDEO#v1", "SK": "META", "objectivesStatus": "DRAFT_READY"}])
    assert unpublish(m)["statusCode"] == 409
