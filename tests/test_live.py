"""Live Dojo (step 12): an instructor asks questions in a live class, learners answer, ClipSensei marks."""
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load():
    spec = importlib.util.spec_from_file_location("marking_for_live", ROOT / "src" / "marking" / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _values(condition):
    if condition.expression_operator == "AND":
        for part in condition._values:
            yield from _values(part)
    else:
        yield condition._values[1]


class Table:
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
        values = list(_values(KeyConditionExpression))
        pk, prefix = values[0], values[1] if len(values) > 1 else ""
        if len(values) > 1 and not prefix:                # like DynamoDB: an empty begins_with is a ValidationException
            raise RuntimeError("ValidationException: begins_with needs a non-empty value")
        return {"Items": [json.loads(json.dumps(i)) for (p, s), i in sorted(self.items.items()) if p == pk and s.startswith(prefix)]}

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues):
        assert UpdateExpression == "ADD score :p"
        self.items[(Key["PK"], Key["SK"])]["score"] += ExpressionAttributeValues[":p"]


class Dynamo:
    """Fake low-level DynamoDB client: just transact_write_items, applied to the fake Table - all or nothing."""
    def __init__(self, table):
        self.table, self.transactions = table, 0

    def transact_write_items(self, TransactItems):
        from boto3.dynamodb.types import TypeDeserializer
        des = TypeDeserializer()
        plain = lambda d: {k: des.deserialize(v) for k, v in d.items()}            # noqa: E731
        staged = {}
        for op in TransactItems:
            u = op["Update"]
            key = plain(u["Key"]); k = (key["PK"], key["SK"])
            item = dict(staged.get(k) or self.table.items.get(k) or key)
            values, names = plain(u.get("ExpressionAttributeValues", {})), u.get("ExpressionAttributeNames", {})
            if u.get("ConditionExpression") == "#st = :expect" and item.get("status") != values[":expect"]:
                raise RuntimeError("TransactionCanceledException: ConditionalCheckFailed")
            expr = u["UpdateExpression"]
            if expr.startswith("SET "):
                for part in expr[4:].split(", "):
                    name, value = part.split(" = ")
                    item[names.get(name, name)] = values[value]
            elif expr == "ADD score :d":
                item["score"] = int(item.get("score", 0)) + int(values[":d"])
            staged[k] = item
        for k, item in staged.items():
            self.table.items[k] = json.loads(json.dumps(item, default=int))
        self.transactions += 1


class Bedrock:
    """Drafts two questions; marks an answer as covering p1 only when it mentions 'edge'."""
    def __init__(self):
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        tool = kwargs["toolConfig"]["toolChoice"]["tool"]["name"]
        if tool == "save_live_questions":
            data = {"questions": [
                {"question": "Why does CloudFront make a site faster?", "essentialPoints": ["Copies are cached at edge locations", "Requests go to the nearest edge"],
                 "modelAnswer": "CloudFront caches copies at edge locations near users.", "seconds": 75},
                {"question": "What does OAC do?", "essentialPoints": ["Only CloudFront can read the bucket", "The bucket stays private"],
                 "modelAnswer": "OAC lets only CloudFront read the private bucket.", "seconds": 60}]}
        else:
            answer = kwargs["messages"][0]["content"][0]["text"].split("<answer>\n")[1].split("\n</answer>")[0]
            data = {"points": [{"pointId": "p1", "verdict": "covered" if "edge" in answer else "missing",
                                "evidence": "edge" if "edge" in answer else "", "confidence": "high"},
                               {"pointId": "p2", "verdict": "missing", "evidence": "", "confidence": "high"}],
                    "feedback": "Good start."}
        return {"output": {"message": {"content": [{"toolUse": {"input": data}}]}}, "usage": {"inputTokens": 10, "outputTokens": 5}}


NOTES = "Today we covered CloudFront. It caches copies of your site at edge locations close to users. " * 3


def setup(start=datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)):
    m = load()
    m.TABLE_NAME = "app"
    table = Table()
    m._clients = {"table:app": table, "bedrock-runtime": Bedrock(), "dynamodb": Dynamo(table)}
    clock = {"now": start}
    m.utcnow = lambda: clock["now"]
    return m, table, clock


def call(m, who, method, resource, code=None, body=None):
    sub, name, groups = who
    event = {"httpMethod": method, "resource": resource, "pathParameters": {"code": code} if code else None,
             "body": json.dumps(body) if body is not None else None,
             "requestContext": {"authorizer": {"claims": {"sub": sub, "name": name, "cognito:groups": groups}}}}
    res = m.handler(event, None)
    return res["statusCode"], json.loads(res["body"])


HOST, ANA, BEN = ("t1", "Lefteris", "educators"), ("u1", "Ana", "learners"), ("u2", "Ben", "learners")


def started(m):
    status, body = call(m, HOST, "POST", "/live", body={"title": "Week 3: CloudFront"})
    assert status == 201 and len(body["code"]) == 6
    return body["code"]


def test_only_instructors_start_and_run_a_session():
    m, _, _ = setup()
    assert call(m, ANA, "POST", "/live", body={"title": "x"})[0] == 403
    code = started(m)
    assert call(m, ANA, "POST", "/live/{code}/control", code, {"action": "start", "index": 1})[0] == 403
    other_teacher = ("t2", "Other", "educators")
    assert call(m, other_teacher, "POST", "/live/{code}/control", code, {"action": "end"})[0] == 403


def test_clipsensei_drafts_questions_from_notes_and_the_instructor_edits_them():
    m, table, _ = setup()
    code = started(m)
    assert call(m, HOST, "POST", "/live/{code}/draft", code, {"notes": "too short"})[0] == 400
    status, body = call(m, HOST, "POST", "/live/{code}/draft", code, {"notes": NOTES, "count": 5})
    assert status == 200 and len(body["questions"]) == 2 and body["questions"][0]["seconds"] == 60   # 75 -> nearest of 60/90/120
    assert "<notes>" in m._clients["bedrock-runtime"].calls[0]["messages"][0]["content"][0]["text"]
    edited = body["questions"][:1] + [{"question": "Name one AWS edge service.", "essentialPoints": ["CloudFront"], "seconds": 120}]
    status, body = call(m, HOST, "PUT", "/live/{code}/questions", code, {"questions": edited})
    assert status == 200 and [q["question"] for q in body["questions"]][1] == "Name one AWS edge service."
    assert table.items[(f"LIVE#{code}", "SESSION")]["questionCount"] == 2
    assert call(m, HOST, "PUT", "/live/{code}/questions", code, {"questions": [{"question": "No ideas?", "essentialPoints": []}]})[0] == 400


def test_a_live_question_from_ask_to_marked_answers():
    m, table, clock = setup()
    code = started(m)
    call(m, HOST, "POST", "/live/{code}/draft", code, {"notes": NOTES})
    assert call(m, ANA, "POST", "/live/{code}/join", code.lower())[0] == 200           # codes aren't case-sensitive
    call(m, BEN, "POST", "/live/{code}/join", code)
    # before a question: learners wait, and can't answer
    status, view = call(m, ANA, "GET", "/live/{code}", code)
    assert view["status"] == "LOBBY" and view["question"] is None and view["joined"]
    assert call(m, ANA, "POST", "/live/{code}/answer", code, {"index": 1, "answer": "edge"})[0] == 409
    # the instructor asks question 1
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "start", "index": 1})
    _, view = call(m, ANA, "GET", "/live/{code}", code)
    assert view["question"]["text"].startswith("Why does CloudFront") and "essentialPoints" not in view["question"]
    assert "modelAnswer" not in json.dumps(view)                                          # no answers before answering
    clock["now"] += timedelta(seconds=12)
    status, mine = call(m, ANA, "POST", "/live/{code}/answer", code, {"index": 1, "answer": "Copies sit at the edge near you"})
    assert status == 200 and mine["status"] == "MARKED" and mine["stars"] == 1 and mine["points"] == 10   # no speed bonus by default
    assert mine["modelAnswer"] == "" and mine["modelAnswerLater"]       # not while classmates are still writing
    assert call(m, ANA, "POST", "/live/{code}/answer", code, {"index": 1, "answer": "again"})[0] == 409   # one answer each
    call(m, BEN, "POST", "/live/{code}/answer", code, {"index": 1, "answer": "It is faster"})
    # the instructor sees everyone; a learner sees only their own
    _, host = call(m, HOST, "GET", "/live/{code}", code)
    assert host["isHost"] and host["answered"] == 2 and host["players"] == ["Ana", "Ben"]
    assert host["pointCounts"][0]["covered"] == 1 and host["leaderboard"][0] == {"name": "Ana", "score": 10}
    assert host["marked"] == 2 and host["marking"] == 0
    _, ben = call(m, BEN, "GET", "/live/{code}", code)
    assert ben["mine"]["answer"] == "It is faster" and "answers" not in ben and "leaderboard" not in ben
    # time runs out
    clock["now"] += timedelta(seconds=70)
    assert call(m, ("u3", "Cai", "learners"), "POST", "/live/{code}/answer", code, {"index": 1, "answer": "edge"})[1]["message"] == "Time's up for this question"


def test_the_leaderboard_is_shared_only_when_the_instructor_says_and_never_touches_dojo_points():
    m, table, _ = setup()
    code = started(m)
    call(m, HOST, "POST", "/live/{code}/draft", code, {"notes": NOTES})
    call(m, ANA, "POST", "/live/{code}/join", code)
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "start", "index": 1})
    call(m, ANA, "POST", "/live/{code}/answer", code, {"index": 1, "answer": "edge"})
    assert "leaderboard" not in call(m, ANA, "GET", "/live/{code}", code)[1]
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "share", "share": True})
    assert call(m, ANA, "GET", "/live/{code}", code)[1]["leaderboard"][0]["name"] == "Ana"
    assert not any(pk.startswith("USER#") or pk.startswith("TOPIC#") for pk, _ in table.items)      # no points, belts, schedules
    assert all("expiresAt" in item for item in table.items.values())                                # it all expires


def test_closing_a_question_stops_answers_and_an_ended_session_cant_be_joined():
    m, _, _ = setup()
    code = started(m)
    call(m, HOST, "POST", "/live/{code}/draft", code, {"notes": NOTES})
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "start", "index": 2})
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "close"})
    assert call(m, ANA, "POST", "/live/{code}/answer", code, {"index": 2, "answer": "edge"})[0] == 409
    assert call(m, HOST, "POST", "/live/{code}/control", code, {"action": "start", "index": 9})[0] == 400
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "end"})
    assert call(m, BEN, "POST", "/live/{code}/join", code)[0] == 404
    assert call(m, ANA, "GET", "/live/NOPE00", "NOPE00")[0] == 404


# ---- after the second-opinion review: rounds, safe answers, timing, privacy, overrides ----

def ready(m):
    code = started(m)
    call(m, HOST, "POST", "/live/{code}/draft", code, {"notes": NOTES})
    call(m, ANA, "POST", "/live/{code}/join", code)
    return code


def test_asking_a_question_again_is_a_fresh_round():
    m, _, _ = setup()
    code = ready(m)
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "start", "index": 1})
    call(m, ANA, "POST", "/live/{code}/answer", code, {"index": 1, "answer": "no idea"})
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "close"})
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "start", "index": 1})          # ask it again
    _, view = call(m, ANA, "GET", "/live/{code}", code)
    assert view["mine"] is None and view["round"] == 2                                          # a clean slate
    assert call(m, ANA, "POST", "/live/{code}/answer", code, {"index": 1, "answer": "the edge"})[0] == 200
    _, host = call(m, HOST, "GET", "/live/{code}", code)
    assert host["answered"] == 1 and host["questions"][0]["answered"] == 1


def test_the_model_answer_appears_only_after_the_question_closes():
    m, _, _ = setup()
    code = ready(m)
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "start", "index": 1})
    call(m, ANA, "POST", "/live/{code}/answer", code, {"index": 1, "answer": "the edge"})
    assert call(m, ANA, "GET", "/live/{code}", code)[1]["mine"]["modelAnswer"] == ""
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "close"})
    assert call(m, ANA, "GET", "/live/{code}", code)[1]["mine"]["modelAnswer"].startswith("CloudFront")


def test_ending_never_publishes_the_leaderboard_unless_shared():
    m, _, _ = setup()
    code = ready(m)
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "end"})
    assert "leaderboard" not in call(m, ANA, "GET", "/live/{code}", code)[1]


def test_marks_and_points_are_saved_together_and_a_failed_marking_keeps_the_answer():
    m, table, _ = setup()
    code = ready(m)
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "start", "index": 1})
    call(m, ANA, "POST", "/live/{code}/answer", code, {"index": 1, "answer": "the edge"})
    assert m._clients["dynamodb"].transactions == 1 and table.items[(f"LIVE#{code}", "PLAYER#u1")]["score"] == 10
    m._clients["bedrock-runtime"].converse = lambda **kw: (_ for _ in ()).throw(RuntimeError("Bedrock down"))
    status, mine = call(m, BEN, "POST", "/live/{code}/answer", code, {"index": 1, "answer": "faster"})
    assert status == 200 and mine["status"] == "UNMARKED" and mine["answer"] == "faster"
    _, host = call(m, HOST, "GET", "/live/{code}", code)
    assert host["unmarked"] == 1 and host["answered"] == 2 and host["marked"] == 1


def test_a_duplicate_submission_is_refused_before_paying_for_marking():
    m, table, _ = setup()
    code = ready(m)
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "start", "index": 1})
    table.items[(f"LIVE#{code}", "ANSWER#0001#u1")] = {"PK": f"LIVE#{code}", "SK": "ANSWER#0001#u1", "status": "PENDING",
                                                       "answer": "x", "round": 1, "index": 1, "answeredAt": "t"}
    calls = len(m._clients["bedrock-runtime"].calls)
    assert call(m, ANA, "POST", "/live/{code}/answer", code, {"index": 1, "answer": "again"})[0] == 409
    assert len(m._clients["bedrock-runtime"].calls) == calls                                    # no second marking


def test_more_time_and_an_optional_speed_bonus():
    m, _, clock = setup()
    code = ready(m)
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "speed", "on": True})
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "start", "index": 1})
    _, out = call(m, HOST, "POST", "/live/{code}/control", code, {"action": "extend", "seconds": 60})
    assert out["endsAt"] == "2026-12-06T10:02:00Z"                                              # 60 s + 60 s
    clock["now"] += timedelta(seconds=90)                                                       # past the original time
    _, mine = call(m, ANA, "POST", "/live/{code}/answer", code, {"index": 1, "answer": "the edge"})
    assert mine["points"] == 10 + 2                                     # 30 of 60 s left -> half the 5-point bonus, rounded


def test_the_instructor_corrects_a_mark_and_the_score_follows():
    m, table, _ = setup()
    code = ready(m)
    call(m, HOST, "POST", "/live/{code}/control", code, {"action": "start", "index": 1})
    call(m, ANA, "POST", "/live/{code}/answer", code, {"index": 1, "answer": "Copies sit at the edge near you"})   # 1 star
    status, out = call(m, HOST, "POST", "/live/{code}/control", code,
                       {"action": "override", "learner": "u1", "pointId": "p2", "verdict": "covered"})
    assert status == 200 and out["stars"] == 3 and out["points"] == 30
    assert table.items[(f"LIVE#{code}", "PLAYER#u1")]["score"] == 30
    answer = table.items[(f"LIVE#{code}", "ANSWER#0001#u1")]
    assert answer["overridden"] and [r["verdict"] for r in answer["pointResults"]] == ["covered", "covered"]
    assert call(m, ANA, "POST", "/live/{code}/control", code,
                {"action": "override", "learner": "u1", "pointId": "p2", "verdict": "missing"})[0] == 403
    assert call(m, HOST, "POST", "/live/{code}/control", code,
                {"action": "override", "learner": "u1", "pointId": "p9", "verdict": "covered"})[0] == 400
