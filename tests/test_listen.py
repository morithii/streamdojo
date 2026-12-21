"""Live Dojo listens along: transcript -> ClipSensei suggestions -> ask/save/skip -> class quiz -> learners practise it."""
import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from test_live import Dynamo   # the fake transaction client: live answers are marked + scored in one transaction

ROOT = Path(__file__).resolve().parent.parent
MARKING = ROOT / "src" / "marking"


class Table:
    """A fake DynamoDB table that understands the key conditions these files use: eq, begins_with and gt."""
    def __init__(self):
        self.items = {}

    def get_item(self, Key, **kwargs):
        item = self.items.get((Key["PK"], Key["SK"]))
        return {"Item": json.loads(json.dumps(item))} if item else {}

    def put_item(self, Item, ConditionExpression=None):
        key = (Item["PK"], Item["SK"])
        if ConditionExpression == "attribute_not_exists(SK)" and key in self.items:
            raise RuntimeError("ConditionalCheckFailedException")
        self.items[key] = json.loads(json.dumps(Item))

    def delete_item(self, Key):
        self.items.pop((Key["PK"], Key["SK"]), None)

    def query(self, KeyConditionExpression, **kwargs):
        c = KeyConditionExpression
        parts = c._values if c.expression_operator == "AND" else [c]
        pk = parts[0]._values[1]
        test = lambda sk: True                                   # noqa: E731
        if len(parts) > 1:
            op, value = parts[1].expression_operator, parts[1]._values[1]
            assert value != "", "DynamoDB rejects an empty key condition value"
            test = (lambda sk: sk.startswith(value)) if op == "begins_with" else (lambda sk: sk > value)   # noqa: E731
        return {"Items": [json.loads(json.dumps(i)) for (p, s), i in sorted(self.items.items()) if p == pk and test(s)]}


class Bedrock:
    def __init__(self):
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        tool = kwargs["toolConfig"]["toolChoice"]["tool"]["name"]
        text = kwargs["messages"][0]["content"][0]["text"]
        if tool == "save_suggestions":
            data = {"suggestions": [
                {"kind": "topic", "question": "Why does CloudFront make a site faster?", "essentialPoints": ["Edge caches", "Nearest edge"],
                 "modelAnswer": "It caches at edge locations near users.", "seconds": 90, "answeredInClass": True},
                {"kind": "asked", "question": "What is the difference between OAC and OAI?", "essentialPoints": ["OAC is newer", "OAC signs requests"],
                 "modelAnswer": "OAC replaces OAI and signs every request.", "seconds": 90, "answeredInClass": False}]}
        elif tool == "save_class_quiz":
            assert "<students>" in text and "Can I cache API calls?" in text      # typed questions reach the quiz
            data = {"title": "CloudFront basics", "questions": [
                {"question": "Explain how CloudFront speeds up a website.", "essentialPoints": ["Edge caches", "Nearest edge"],
                 "modelAnswer": "Copies are cached at edges near users.", "seconds": 90, "source": "topic", "checkWithInstructor": False},
                {"question": "Should API responses be cached by CloudFront?", "essentialPoints": ["Personal data must not be cached", "Use CachingDisabled"],
                 "modelAnswer": "No - personal responses use CachingDisabled.", "seconds": 90, "source": "student", "checkWithInstructor": True}]}
        else:                                                                  # record_marks
            answer = text.split("<answer>\n")[1].split("\n</answer>")[0]
            data = {"points": [{"pointId": "p1", "verdict": "covered" if "edge" in answer else "missing",
                                "evidence": "edge" if "edge" in answer else "", "confidence": "high"},
                               {"pointId": "p2", "verdict": "missing", "evidence": "", "confidence": "high"}],
                    "feedback": "Good start."}
        return {"output": {"message": {"content": [{"toolUse": {"input": data}}]}}, "usage": {"inputTokens": 10, "outputTokens": 5}}


def load():
    for name in ("app", "live", "grading", "quiz", "listen"):
        sys.modules.pop(name, None)
    sys.path.insert(0, str(MARKING))
    try:
        spec = importlib.util.spec_from_file_location("listen_under_test", MARKING / "listen.py")
        listen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(listen)
    finally:
        sys.path.remove(str(MARKING))
        for name in ("app", "live", "grading", "quiz"):
            sys.modules.pop(name, None)                  # other tests load their own app.py
    return listen


def setup():
    listen = load()
    m = listen.m
    m.TABLE_NAME, m.KEYS_TABLE_NAME = "app", "keys"
    app, keys = Table(), Table()
    m._clients = {"table:app": app, "table:keys": keys, "bedrock-runtime": Bedrock(), "dynamodb": Dynamo(app)}
    clock = {"now": datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)}
    m.utcnow = lambda: clock["now"]
    return listen, m, app, keys, clock


def event(who, method, resource, code=None, body=None, quiz=None):
    groups = "instructors" if who.startswith("host") else "learners"
    params = {k: v for k, v in (("code", code), ("quizId", quiz)) if v}
    return {"httpMethod": method, "resource": resource, "pathParameters": params or None,
            "body": json.dumps(body) if body is not None else None,
            "requestContext": {"authorizer": {"claims": {"sub": who, "name": who.title(), "cognito:groups": groups}}}}


def call(handler, *args, **kwargs):
    reply = handler(event(*args, **kwargs), None)
    return reply["statusCode"], json.loads(reply["body"])


def start_session(m):
    status, made = call(m.handler, "host", "POST", "/live", body={"title": "Week 3"})
    assert status == 201
    return made["code"]


TALK = ["Today we're looking at CloudFront, which caches copies of your site at edge locations close to users."] * 6


def test_learners_cannot_use_the_listen_routes():
    listen, m, *_ = setup()
    code = start_session(m)
    status, _ = call(listen.handler, "learner", "POST", "/live/{code}/listen/url", code, {})
    assert status == 403
    status, _ = call(listen.handler, "host2", "POST", "/live/{code}/listen/url", code, {})   # another instructor
    assert status == 403


def test_the_signed_address_is_for_transcribe_streaming_and_expires():
    listen, *_ = setup()

    class Creds:
        access_key, secret_key, token = "AKIDEXAMPLE", "secret", "session-token"
    url = listen.presigned_url("en-GB", "eu-west-2", Creds())
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    assert parts.scheme == "wss" and parts.netloc == "transcribestreaming.eu-west-2.amazonaws.com:8443"
    assert parts.path == "/stream-transcription-websocket"
    assert query["language-code"] == ["en-GB"] and query["media-encoding"] == ["pcm"] and query["sample-rate"] == ["16000"]
    assert query["X-Amz-Expires"] == ["300"] and query["X-Amz-Security-Token"] == ["session-token"]
    assert query["X-Amz-Credential"][0].endswith("/eu-west-2/transcribe/aws4_request")


def test_suggestions_come_from_new_talk_only_and_the_host_can_ask_save_or_skip():
    listen, m, app, _, clock = setup()
    code = start_session(m)
    status, _ = call(listen.handler, "host", "POST", "/live/{code}/listen/suggest", code, {})
    assert status == 409                                    # nothing heard yet
    assert call(listen.handler, "host", "POST", "/live/{code}/listen/transcript", code, {"lines": TALK})[0] == 201
    clock["now"] += timedelta(minutes=5)
    status, made = call(listen.handler, "host", "POST", "/live/{code}/listen/suggest", code, {})
    assert status == 200 and made["count"] == 2
    status, _ = call(listen.handler, "host", "POST", "/live/{code}/listen/suggest", code, {})
    assert status == 409                                    # the same talk is never suggested from twice
    view = call(m.handler, "host", "GET", "/live/{code}", code)[1]
    topic, asked = sorted(view["suggestions"], key=lambda s: s["kind"], reverse=True)
    assert topic["kind"] == "topic" and asked["kind"] == "asked" and asked["answeredInClass"] is False
    # Ask now: it joins the session's questions and is asked straight away
    status, asked_now = call(listen.handler, "host", "POST", "/live/{code}/listen/suggestion", code, {"id": topic["id"], "action": "ask"})
    assert status == 200 and asked_now["status"] == "QUESTION" and asked_now["current"] == 1
    status, _ = call(listen.handler, "host", "POST", "/live/{code}/listen/suggestion", code, {"id": asked["id"], "action": "ask"})
    assert status == 409                                    # one question at a time
    assert call(listen.handler, "host", "POST", "/live/{code}/listen/suggestion", code, {"id": asked["id"], "action": "save"})[1]["status"] == "SAVED"
    # a learner answers the question that came from listening, marked as usual
    status, mine = call(m.handler, "learner", "POST", "/live/{code}/answer", code, {"index": 1, "answer": "It uses edge caches."})
    assert status == 200 and mine["stars"] >= 1


def test_saving_the_editor_keeps_questions_added_while_listening():
    listen, m, *_ = setup()
    code = start_session(m)
    questions = [{"question": f"Question number {i}?", "essentialPoints": ["one idea", "another idea"], "seconds": 60} for i in range(12)]
    status, saved = call(m.handler, "host", "PUT", "/live/{code}/questions", code, {"questions": questions})
    assert status == 200 and len(saved["questions"]) == 12  # more than one draft's worth is fine for a whole class


def test_learners_can_type_a_question_but_not_flood_it():
    listen, m, *_ = setup()
    code = start_session(m)
    call(m.handler, "learner", "POST", "/live/{code}/join", code, {})
    for i in range(5):
        assert call(m.handler, "learner", "POST", "/live/{code}/ask", code, {"text": f"Question {i} about caching?"})[0] == 201
    assert call(m.handler, "learner", "POST", "/live/{code}/ask", code, {"text": "One more question?"})[0] == 429
    learner_view = call(m.handler, "learner", "GET", "/live/{code}", code)[1]
    assert "typedQuestions" not in learner_view and "suggestions" not in learner_view   # only the instructor sees them
    host_view = call(m.handler, "host", "GET", "/live/{code}", code)[1]
    assert len(host_view["typedQuestions"]) == 5


def test_class_quiz_built_published_and_practised_with_keys_kept_apart():
    listen, m, app, keys, clock = setup()
    code = start_session(m)
    call(m.handler, "learner", "POST", "/live/{code}/join", code, {})
    call(m.handler, "learner", "POST", "/live/{code}/ask", code, {"text": "Can I cache API calls?"})
    call(listen.handler, "host", "POST", "/live/{code}/listen/transcript", code, {"lines": TALK})
    status, draft = call(listen.handler, "host", "POST", "/live/{code}/quiz/curate", code, {})
    assert status == 200 and draft["title"] == "CloudFront basics" and draft["questions"][1]["checkWithInstructor"] is True
    assert call(m.handler, "host", "GET", "/live/{code}", code)[1]["quizDraft"]["title"] == "CloudFront basics"   # survives a reload
    status, published = call(listen.handler, "host", "PUT", "/live/{code}/quiz", code,
                             {"title": "Week 3 quiz", "questions": draft["questions"]})
    assert status == 201
    quiz_id = published["quizId"]
    assert call(listen.handler, "host", "PUT", "/live/{code}/quiz", code, {"title": "again", "questions": draft["questions"]})[0] == 409
    # the questions are in the app table WITHOUT what a good answer contains; that's only in the keys table
    question = app.items[(f"QUIZ#{quiz_id}", "Q#01")]
    assert "essentialPoints" not in question and "modelAnswer" not in question
    assert keys.items[(f"QUIZ#{quiz_id}", "Q#01")]["essentialPoints"][0]["text"] == "Edge caches"
    # learners find it after the class...
    assert call(m.handler, "learner", "GET", "/live/{code}", code)[1]["quizId"] == quiz_id
    listing = call(m.handler, "learner", "GET", "/quizzes")[1]["quizzes"]
    assert [q["quizId"] for q in listing] == [quiz_id]
    status, quiz = call(m.handler, "learner", "GET", "/quizzes/{quizId}", quiz=quiz_id)
    assert status == 200 and len(quiz["questions"]) == 2 and "modelAnswer" not in json.dumps(quiz["questions"])
    # ...and answer it, marked by ClipSensei; the model answer comes with THEIR result only
    status, result = call(m.handler, "learner", "POST", "/quizzes/{quizId}/answer", quiz=quiz_id,
                          body={"index": 1, "answer": "Copies sit at the edge near you."})
    assert status == 200 and result["stars"] >= 1 and result["modelAnswer"]
    assert call(m.handler, "learner", "GET", "/quizzes/{quizId}", quiz=quiz_id)[1]["mine"][0]["index"] == 1
    host = call(m.handler, "host", "GET", "/quizzes/{quizId}", quiz=quiz_id)[1]
    assert host["isHost"] and host["class"]["learners"] == 1 and host["class"]["perQuestion"][0]["answered"] == 1
    assert "class" not in quiz                               # learners never see the class results


def test_quiz_ids_are_checked():
    listen, m, *_ = setup()
    assert call(m.handler, "learner", "GET", "/quizzes/{quizId}", quiz="../../x")[0] == 404
    assert call(m.handler, "learner", "POST", "/quizzes/{quizId}/answer", quiz="abc", body={"index": True, "answer": "x"})[0] == 400


def test_listening_is_english_for_now():
    listen, *_ = setup()
    assert listen.LANGUAGES == {"en-GB", "en-US", "en-AU"}
