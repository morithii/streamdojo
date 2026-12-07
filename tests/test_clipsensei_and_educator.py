"""Unit tests for ClipSensei objective generation and the educator API (fake AWS, no calls)."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "src" / name / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def conditional_failed():
    from botocore.exceptions import ClientError
    return ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")


class FakeTable:
    """Just enough of a DynamoDB Table for these tests, keyed by (PK, SK)."""
    def __init__(self):
        self.items = {}

    def put_item(self, Item, **kwargs):
        existing = self.items.get((Item["PK"], Item["SK"]))
        if kwargs.get("ConditionExpression") == "attribute_not_exists(PK) OR videoId = :v" and existing \
                and existing.get("videoId") != kwargs["ExpressionAttributeValues"][":v"]:
            raise conditional_failed()
        self.items[(Item["PK"], Item["SK"])] = dict(Item)

    def get_item(self, Key):
        item = self.items.get((Key["PK"], Key["SK"]))
        return {"Item": dict(item)} if item else {}

    def update_item(self, Key, ExpressionAttributeValues, ConditionExpression=None, **kwargs):
        item = self.items.setdefault((Key["PK"], Key["SK"]), {"PK": Key["PK"], "SK": Key["SK"]})
        if ConditionExpression == "objectivesStatus = :draft" and item.get("objectivesStatus") != "DRAFT_READY":
            raise RuntimeError("ConditionalCheckFailed")
        names = kwargs.get("ExpressionAttributeNames", {})
        if kwargs["UpdateExpression"].startswith("ADD "):           # e.g. "ADD objectiveCount :one"
            attr, value = kwargs["UpdateExpression"][4:].split()
            item[attr] = item.get(attr, 0) + ExpressionAttributeValues[value]
            return
        expression, _, removed = kwargs["UpdateExpression"].partition(" REMOVE ")   # e.g. "SET a = :a REMOVE b, c"
        for attr in filter(None, (r.strip() for r in removed.split(","))):
            item.pop(attr, None)
        for part in expression.replace("SET ", "").split(","):
            attr, value = [s.strip() for s in part.split("=")]
            item[names.get(attr, attr)] = ExpressionAttributeValues[value]

    def query(self, **kwargs):
        return {"Items": [dict(i) for i in self.items.values()]}   # tests filter what they need

    def delete_item(self, Key, **kwargs):
        existing = self.items.get((Key["PK"], Key["SK"]))
        if kwargs.get("ConditionExpression") == "videoId = :v" and \
                (not existing or existing.get("videoId") != kwargs["ExpressionAttributeValues"][":v"]):
            raise conditional_failed()                  # like DynamoDB: the condition fails on a missing item too
        self.items.pop((Key["PK"], Key["SK"]), None)


SEGMENTS = {"segments": [{"start": "00:05", "text": "OAC keeps the bucket private."},
                         {"start": "01:16", "text": "CloudFront signs its requests."}]}
GOOD = {"objectives": [{
    "objective": "Explain why Origin Access Control keeps an S3 origin private",
    "essentialPoints": ["The bucket blocks public access", "CloudFront signs its requests to S3"],
    "modelAnswer": "OAC lets CloudFront sign requests so the bucket can stay private.",
    "hint": "How does S3 know the request came from CloudFront?",
    "timestamp": "01:16",
    "prompts": ["Why use OAC?", "What happens if someone opens the S3 URL directly?", "Explain OAC to a colleague."],
}]}


class FakeBedrock:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return {"output": {"message": {"content": [{"toolUse": {"input": self.answers.pop(0)}}]}},
                "usage": {"inputTokens": 1000, "outputTokens": 300}}


class FakeS3:
    def get_object(self, **kwargs):
        class Body:
            def read(self_inner):
                return json.dumps(SEGMENTS).encode()
        return {"Body": Body()}


def setup_generator(*answers):
    gen = load("generate_objectives")
    gen.TABLE_NAME, gen.KEYS_TABLE_NAME = "app", "keys"
    app, keys = FakeTable(), FakeTable()
    app.put_item(Item={"PK": "VIDEO#v1", "SK": "META", "createdAt": "2026-11-20T09:00:00Z",
                       "transcriptPath": "processed/v1/transcript/clean.json"})
    gen._clients = {"bedrock-runtime": FakeBedrock(*answers), "s3": FakeS3(), "table:app": app, "table:keys": keys}
    return gen, app, keys


def test_drafts_objectives_into_two_tables_and_joins_drafts_queue():
    gen, app, keys = setup_generator(GOOD)
    result = gen.handler({"videoId": "v1"}, None)
    assert result["objectives"] == 1
    public = app.items[("VIDEO#v1", "OBJ#obj1")]
    assert "essentialPoints" not in public and "modelAnswer" not in public      # no answers in the public item
    assert keys.items[("VIDEO#v1", "OBJ#obj1")]["essentialPoints"][1]["pointId"] == "p2"
    lesson = app.items[("VIDEO#v1", "META")]
    assert lesson["objectivesStatus"] == "DRAFT_READY" and lesson["GSI1PK"] == "DRAFTS"
    assert lesson["inputTokens"] == 1000


def test_transcript_is_wrapped_as_data_and_tool_use_is_forced():
    gen, _, _ = setup_generator(GOOD)
    gen.handler({"videoId": "v1"}, None)
    call = gen._clients["bedrock-runtime"].calls[0]
    text = call["messages"][0]["content"][0]["text"]
    assert "<transcript>\n[00:05] OAC" in text and text.endswith("</transcript>")
    assert "aim for 1 key idea" in text                     # a ~1-minute clip gets 1 idea
    assert call["toolConfig"]["toolChoice"] == {"tool": {"name": "save_objectives"}}


def test_retries_once_then_gives_up_on_invalid_drafts():
    bad = {"objectives": [{**GOOD["objectives"][0], "prompts": ["Same?", "Same?", "Same?"]}]}
    gen, _, _ = setup_generator(bad, GOOD)
    assert gen.handler({"videoId": "v1"}, None)["objectives"] == 1               # second draft accepted
    gen, _, _ = setup_generator(bad, bad)
    with pytest.raises(ValueError):
        gen.handler({"videoId": "v1"}, None)


def educator_event(groups, method, resource, params=None, body=None):
    return {"httpMethod": method, "resource": resource, "pathParameters": params,
            "body": json.dumps(body) if body is not None else None,
            "requestContext": {"authorizer": {"claims": {"sub": "edu-1", "cognito:groups": groups}}}}


def setup_educator(objectives_status="DRAFT_READY"):
    edu = load("educator")
    edu.TABLE_NAME, edu.KEYS_TABLE_NAME = "app", "keys"
    app, keys = FakeTable(), FakeTable()
    app.put_item(Item={"PK": "VIDEO#v1", "SK": "META", "videoId": "v1", "title": "OAC", "processingStatus": "READY",
                       "objectivesStatus": objectives_status, "GSI1PK": "DRAFTS"})
    app.put_item(Item={"PK": "VIDEO#v1", "SK": "OBJ#obj1", "objectiveId": "obj1", "objective": "Explain OAC",
                       "prompts": ["a?", "b?", "c?"], "timestamp": "01:16", "status": "DRAFT"})
    keys.put_item(Item={"PK": "VIDEO#v1", "SK": "OBJ#obj1", "objectiveId": "obj1",
                        "essentialPoints": [{"pointId": "p1", "text": "x"}], "modelAnswer": "m", "hint": "h", "status": "DRAFT"})
    edu._tables = {"app": app, "keys": keys}
    return edu, app, keys


def test_only_instructors_use_the_review_api():
    # Step 11: one instructor role - the new "instructors" group, and the older creators/educators groups too
    edu, _, _ = setup_educator()
    assert edu.handler(educator_event("learners", "GET", "/lessons"), None)["statusCode"] == 403
    for groups in ("instructors", "creators", "educators"):
        assert edu.handler(educator_event(groups, "GET", "/lessons"), None)["statusCode"] == 200


def test_educator_sees_prompts_and_answer_key_together():
    edu, _, _ = setup_educator()
    res = edu.handler(educator_event("educators", "GET", "/lessons/{videoId}/objectives", {"videoId": "v1"}), None)
    obj = json.loads(res["body"])["objectives"][0]
    assert obj["prompts"] == ["a?", "b?", "c?"] and obj["modelAnswer"] == "m"


def test_educator_can_watch_the_draft_before_deciding():
    edu, app, _ = setup_educator()
    app.items[("VIDEO#v1", "META")].update({"hlsPath": "processed/v1/hls/main.m3u8",
                                             "thumbnailPath": "processed/v1/thumb/t.jpg", "subtitleLanguages": {"fr", "en"}})
    res = edu.handler(educator_event("educators", "GET", "/lessons/{videoId}/objectives", {"videoId": "v1"}), None)
    body = json.loads(res["body"])
    assert body["hlsUrl"] == "/media/processed/v1/hls/main.m3u8"
    assert [s["lang"] for s in body["subtitles"]] == ["en", "fr"]          # English first
    assert body["subtitles"][1]["url"] == "/media/processed/v1/transcript/subtitles.fr.vtt"


def test_publish_moves_lesson_from_drafts_to_catalogue():
    edu, app, keys = setup_educator()
    res = edu.handler(educator_event("[creators, educators]", "POST", "/lessons/{videoId}/publish",
                                     {"videoId": "v1"}, {"topic": "CloudFront & S3"}), None)
    assert res["statusCode"] == 200
    lesson = app.items[("VIDEO#v1", "META")]
    assert lesson["GSI1PK"] == "CATALOGUE" and lesson["objectivesStatus"] == "PUBLISHED"
    assert lesson["topicId"] == "cloudfront-s3"
    assert app.items[("VIDEO#v1", "OBJ#obj1")]["status"] == "PUBLISHED"
    assert keys.items[("VIDEO#v1", "OBJ#obj1")]["status"] == "PUBLISHED"
    assert ("TOPIC#cloudfront-s3", "LESSON#v1") in app.items


def test_flagged_lesson_needs_the_educator_to_confirm_before_publishing():
    edu, app, _ = setup_educator()
    app.items[("VIDEO#v1", "META")].update({"moderationStatus": "FLAGGED", "moderationFlags": [
        {"label": "Explicit Nudity", "parent": "Explicit", "confidence": 91, "startMs": 134000, "endMs": 140000,
         "at": "02:14", "until": "02:20"}]})
    path = "/lessons/{videoId}/publish"
    res = edu.handler(educator_event("educators", "POST", path, {"videoId": "v1"}, {"topic": "CloudFront"}), None)
    assert res["statusCode"] == 409 and json.loads(res["body"])["code"] == "SAFETY_REVIEW_REQUIRED"
    assert app.items[("VIDEO#v1", "META")]["objectivesStatus"] == "DRAFT_READY"            # nothing published
    res = edu.handler(educator_event("educators", "POST", path, {"videoId": "v1"},
                                     {"topic": "CloudFront", "confirmSafetyReview": True}), None)
    assert res["statusCode"] == 200
    lesson = app.items[("VIDEO#v1", "META")]
    assert lesson["objectivesStatus"] == "PUBLISHED" and lesson["safetyReviewedBy"]         # who overrode, recorded


def test_review_page_gets_the_flagged_moments():
    edu, app, _ = setup_educator()
    app.items[("VIDEO#v1", "META")].update({"moderationStatus": "FLAGGED", "moderationNote": "1 moment",
        "moderationFlags": [{"label": "Violence", "parent": "", "confidence": 88, "startMs": 5000, "endMs": 9000,
                             "at": "00:05", "until": "00:09"}]})
    body = json.loads(edu.handler(educator_event("educators", "GET", "/lessons/{videoId}/objectives", {"videoId": "v1"}), None)["body"])
    assert body["moderationStatus"] == "FLAGGED" and body["moderationFlags"][0]["at"] == "00:05"


def test_clean_lesson_publishes_without_extra_confirmation():
    edu, app, _ = setup_educator()
    app.items[("VIDEO#v1", "META")]["moderationStatus"] = "CLEAN"
    res = edu.handler(educator_event("educators", "POST", "/lessons/{videoId}/publish", {"videoId": "v1"}, {"topic": "CloudFront"}), None)
    assert res["statusCode"] == 200 and "safetyReviewedBy" not in app.items[("VIDEO#v1", "META")]


def test_cannot_publish_twice_or_without_drafts():
    edu, _, _ = setup_educator(objectives_status="PUBLISHED")
    res = edu.handler(educator_event("educators", "POST", "/lessons/{videoId}/publish",
                                     {"videoId": "v1"}, {"topic": "CloudFront"}), None)
    assert res["statusCode"] == 409


def test_edit_is_validated():
    edu, _, _ = setup_educator()
    res = edu.handler(educator_event("educators", "PUT", "/lessons/{videoId}/objectives/{objectiveId}",
                                     {"videoId": "v1", "objectiveId": "obj1"}, {"objective": "x"}), None)
    assert res["statusCode"] == 400


def test_number_of_ideas_scales_with_lesson_length():
    gen = load("generate_objectives")
    assert [gen.ideas_to_aim_for(m) for m in (1, 2, 6, 9, 15, 40)] == [1, 1, 3, 4, 5, 5]   # 6-min film -> 3
    assert gen.lesson_minutes({"segments": [{"start": "00:05"}, {"start": "12:30"}]}) == 12.5


NEW_OBJECTIVE = {"objective": "Describe what a recruiter checks first", "essentialPoints": ["The projects section", "Links to code"],
                 "modelAnswer": "They look at your projects and follow the links to your code.", "hint": "Where do they click?",
                 "timestamp": "01:40", "prompts": ["What do recruiters check first?", "Where do they click?", "Explain to a friend."]}


def test_educator_adds_an_objective_with_its_answer_key():
    edu, app, keys = setup_educator()
    res = edu.handler(educator_event("educators", "POST", "/lessons/{videoId}/objectives", {"videoId": "v1"}, NEW_OBJECTIVE), None)
    assert res["statusCode"] == 201 and json.loads(res["body"])["objectiveId"] == "obj2"
    assert app.items[("VIDEO#v1", "OBJ#obj2")]["status"] == "DRAFT"
    assert "essentialPoints" not in app.items[("VIDEO#v1", "OBJ#obj2")]          # answers only in the keys table
    assert keys.items[("VIDEO#v1", "OBJ#obj2")]["essentialPoints"][1] == {"pointId": "p2", "text": "Links to code"}
    assert app.items[("VIDEO#v1", "META")]["objectiveCount"] == 1                # ADD 1 (the fake starts from 0)


def test_objective_added_to_a_published_lesson_goes_live():
    edu, app, _ = setup_educator(objectives_status="PUBLISHED")
    app.items[("VIDEO#v1", "META")]["topicId"] = "careers"
    edu.handler(educator_event("educators", "POST", "/lessons/{videoId}/objectives", {"videoId": "v1"}, NEW_OBJECTIVE), None)
    assert app.items[("VIDEO#v1", "OBJ#obj2")]["status"] == "PUBLISHED"
    assert app.items[("VIDEO#v1", "OBJ#obj2")]["topicId"] == "careers"


def test_remove_only_drafts_and_never_the_last_objective():
    edu, app, keys = setup_educator()
    route = "/lessons/{videoId}/objectives/{objectiveId}"
    last = edu.handler(educator_event("educators", "DELETE", route, {"videoId": "v1", "objectiveId": "obj1"}), None)
    assert last["statusCode"] == 409                                             # a lesson needs at least one
    edu.handler(educator_event("educators", "POST", "/lessons/{videoId}/objectives", {"videoId": "v1"}, NEW_OBJECTIVE), None)
    ok = edu.handler(educator_event("educators", "DELETE", route, {"videoId": "v1", "objectiveId": "obj1"}), None)
    assert ok["statusCode"] == 200
    assert ("VIDEO#v1", "OBJ#obj1") not in app.items and ("VIDEO#v1", "OBJ#obj1") not in keys.items
    published, _, _ = setup_educator(objectives_status="PUBLISHED")
    res = published.handler(educator_event("educators", "DELETE", route, {"videoId": "v1", "objectiveId": "obj1"}), None)
    assert res["statusCode"] == 409                                              # learners may have reviews scheduled


def test_educator_renames_a_published_lesson_everywhere():
    edu, app, _ = setup_educator(objectives_status="PUBLISHED")
    app.items[("VIDEO#v1", "META")]["topicId"] = "careers"
    app.put_item(Item={"PK": "TOPIC#careers", "SK": "LESSON#v1", "title": "Old"})
    res = edu.handler(educator_event("educators", "PUT", "/lessons/{videoId}", {"videoId": "v1"},
                                     {"title": "Why a capstone project gets you hired"}), None)
    assert res["statusCode"] == 200
    assert app.items[("VIDEO#v1", "META")]["title"] == "Why a capstone project gets you hired"
    assert app.items[("TOPIC#careers", "LESSON#v1")]["title"] == "Why a capstone project gets you hired"
    bad = edu.handler(educator_event("educators", "PUT", "/lessons/{videoId}", {"videoId": "v1"}, {"title": "x"}), None)
    assert bad["statusCode"] == 400


def test_clipsensei_suggests_a_title():
    gen, app, _ = setup_generator({**GOOD, "suggestedTitle": "Keeping S3 private with OAC"})
    gen.handler({"videoId": "v1"}, None)
    assert app.items[("VIDEO#v1", "META")]["suggestedTitle"] == "Keeping S3 private with OAC"


def test_educator_sets_a_lessons_place_in_the_course():
    edu, app, _ = setup_educator(objectives_status="PUBLISHED")
    route = "/lessons/{videoId}"
    ok = edu.handler(educator_event("educators", "PUT", route, {"videoId": "v1"}, {"position": 2}), None)
    assert ok["statusCode"] == 200 and app.items[("VIDEO#v1", "META")]["position"] == 2
    for bad in (0, 1000, "2", True):
        res = edu.handler(educator_event("educators", "PUT", route, {"videoId": "v1"}, {"position": bad}), None)
        assert res["statusCode"] == 400


class FakeEvents:
    def __init__(self):
        self.sent = []

    def put_events(self, Entries):
        self.sent.extend(Entries)
        return {"FailedEntryCount": 0}


def test_reject_needs_a_reason_leaves_the_queue_and_tells_the_creator():
    edu, app, _ = setup_educator()
    app.items[("VIDEO#v1", "META")].update({"creatorSub": "c1", "GSI1PK": "DRAFTS", "GSI1SK": "x"})
    edu.EVENT_BUS_NAME, edu._clients = "bus", {"events": FakeEvents()}
    route = "/lessons/{videoId}/reject"
    assert edu.handler(educator_event("educators", "POST", route, {"videoId": "v1"}, {"reason": "no"}), None)["statusCode"] == 400
    ok = edu.handler(educator_event("educators", "POST", route, {"videoId": "v1"}, {"reason": "Audio is too quiet"}), None)
    assert ok["statusCode"] == 200
    lesson = app.items[("VIDEO#v1", "META")]
    assert lesson["objectivesStatus"] == "REJECTED" and "GSI1PK" not in lesson          # out of the drafts queue
    (sent,) = edu._clients["events"].sent
    assert sent["DetailType"] == "LessonRejected" and json.loads(sent["Detail"])["creatorSub"] == "c1"



# ---- ClipSensei declines an unusable transcript, drafts teacher notes and reflection questions ----

UNUSABLE = {"transcriptUsable": False, "objectives": [GOOD["objectives"][0]],     # objectives must be ignored
            "unusableReason": "Most of the transcript is one phrase repeated - the audio may be music or the wrong language.",
            "teacherNotes": {"suggestedAge": "Any", "context": "x", "sensitiveMoments": []},
            "reflectionQuestions": ["What did you think?"]}
EXTRAS = {**GOOD, "transcriptUsable": True,
          "teacherNotes": {"suggestedAge": "Ages 11+ (KS3 and above)",
                           "context": "María is a traditional midwife in Buenaventura, Colombia.",
                           "sensitiveMoments": [
                               {"timestamp": "02:31", "topic": "Alcohol", "note": "She describes a herbal drink made with alcohol."},
                               {"timestamp": "soon", "topic": "Conflict", "note": "Bad timestamp - dropped, not fatal."}]},
          "reflectionQuestions": ["Is midwifery a career you would consider? Why or why not?",
                                  "is midwifery a career you would consider? why or why not?",   # duplicate - dropped
                                  "What would you ask María?"]}


def test_unusable_transcript_gets_a_warning_and_no_objectives():
    gen, app, keys = setup_generator(UNUSABLE)
    result = gen.handler({"videoId": "v1"}, None)
    assert result["objectives"] == 0 and result["transcriptUsable"] is False
    assert not [k for k in app.items if k[1].startswith("OBJ#")] and not keys.items   # nothing invented
    lesson = app.items[("VIDEO#v1", "META")]
    assert lesson["draftWarning"].startswith("Most of the transcript")
    assert lesson["GSI1PK"] == "DRAFTS" and lesson["objectiveCount"] == 0           # still reaches an educator
    assert "teacherNotes" not in lesson and "reflectionQuestions" not in lesson and lesson["suggestedTitle"] == ""


def test_unusable_without_a_reason_is_retried():
    no_reason = {"transcriptUsable": False, "objectives": []}
    gen, _, _ = setup_generator(no_reason, GOOD)
    assert gen.handler({"videoId": "v1"}, None)["objectives"] == 1


def test_usable_draft_with_no_objectives_is_still_invalid():
    assert "objectives" in setup_generator()[0].validate({"transcriptUsable": True, "objectives": []})


def test_teacher_notes_and_reflection_questions_are_cleaned_and_saved():
    gen, app, _ = setup_generator(EXTRAS)
    gen.handler({"videoId": "v1"}, None)
    lesson = app.items[("VIDEO#v1", "META")]
    notes = lesson["teacherNotes"]
    assert notes["suggestedAge"] == "Ages 11+ (KS3 and above)"
    assert [m["topic"] for m in notes["sensitiveMoments"]] == ["Alcohol"]          # bad timestamp dropped
    assert lesson["reflectionQuestions"] == ["Is midwifery a career you would consider? Why or why not?",
                                             "What would you ask María?"]
    assert "draftWarning" not in lesson


def test_prompt_asks_for_notes_from_words_only_and_unmarked_reflection():
    gen = setup_generator()[0]
    assert "never guess what is shown on screen" in gen.SYSTEM_PROMPT
    assert "never marked" in gen.SYSTEM_PROMPT and "transcriptUsable to false" in gen.SYSTEM_PROMPT
    schema = gen.TOOL["toolSpec"]["inputSchema"]["json"]
    assert {"teacherNotes", "reflectionQuestions"} <= set(schema["required"])   # never silently skipped
    assert "Be thorough" in gen.SYSTEM_PROMPT and "alcohol" in gen.SYSTEM_PROMPT


def test_educator_sees_warning_notes_and_reflection_but_cannot_publish_without_objectives():
    edu, app, _ = setup_educator()
    app.items[("VIDEO#v1", "META")].update({"draftWarning": "Unclear audio", "teacherNotes": {"suggestedAge": "11+"},
                                            "reflectionQuestions": ["Why?"]})
    body = json.loads(edu.handler(educator_event("educators", "GET", "/lessons/{videoId}/objectives", {"videoId": "v1"}), None)["body"])
    assert body["draftWarning"] == "Unclear audio" and body["teacherNotes"]["suggestedAge"] == "11+"
    assert body["reflectionQuestions"] == ["Why?"]
    del app.items[("VIDEO#v1", "OBJ#obj1")]                                          # ClipSensei wrote none
    res = edu.handler(educator_event("educators", "POST", "/lessons/{videoId}/publish", {"videoId": "v1"}, {"topic": "Midwifery"}), None)
    assert res["statusCode"] == 409 and json.loads(res["body"])["code"] == "NO_OBJECTIVES"


def test_educator_edits_reflection_questions_with_validation():
    edu, app, _ = setup_educator()
    route = "/lessons/{videoId}"
    ok = edu.handler(educator_event("educators", "PUT", route, {"videoId": "v1"},
                                    {"reflectionQuestions": ["  Would you do this job? Why?  "]}), None)
    assert ok["statusCode"] == 200
    assert app.items[("VIDEO#v1", "META")]["reflectionQuestions"] == ["Would you do this job? Why?"]
    for bad in (["a", "b", "c", "d"], ["Hi"], "not a list"):
        res = edu.handler(educator_event("educators", "PUT", route, {"videoId": "v1"}, {"reflectionQuestions": bad}), None)
        assert res["statusCode"] == 400
    empty = edu.handler(educator_event("educators", "PUT", route, {"videoId": "v1"}, {"reflectionQuestions": []}), None)
    assert empty["statusCode"] == 200                                                # clearing them is allowed


# ---- unique titles: renames and rejects ----

def test_rename_to_a_title_another_lesson_has_is_refused():
    edu, app, _ = setup_educator()
    app.put_item(Item={"PK": "TITLE#taken title", "SK": "TITLE", "videoId": "other"})
    res = edu.handler(educator_event("educators", "PUT", "/lessons/{videoId}", {"videoId": "v1"}, {"title": "Taken Title!"}), None)
    assert res["statusCode"] == 409 and json.loads(res["body"])["code"] == "TITLE_TAKEN"
    assert app.items[("VIDEO#v1", "META")]["title"] == "OAC"


def test_rename_moves_the_reservation_and_a_capitals_only_change_is_fine():
    edu, app, _ = setup_educator()
    app.put_item(Item={"PK": "TITLE#oac", "SK": "TITLE", "videoId": "v1"})
    route = "/lessons/{videoId}"
    assert edu.handler(educator_event("educators", "PUT", route, {"videoId": "v1"}, {"title": "OAC Explained"}), None)["statusCode"] == 200
    assert ("TITLE#oac", "TITLE") not in app.items and app.items[("TITLE#oac explained", "TITLE")]["videoId"] == "v1"
    assert edu.handler(educator_event("educators", "PUT", route, {"videoId": "v1"}, {"title": "oac explained"}), None)["statusCode"] == 200


def test_rejecting_a_draft_frees_its_title_for_a_fixed_reupload():
    edu, app, _ = setup_educator()
    app.put_item(Item={"PK": "TITLE#oac", "SK": "TITLE", "videoId": "v1"})
    edu.handler(educator_event("educators", "POST", "/lessons/{videoId}/reject", {"videoId": "v1"}, {"reason": "Audio too quiet"}), None)
    assert ("TITLE#oac", "TITLE") not in app.items


# ---- step 6: "About this film" and editable teacher notes ----

def test_clipsensei_gets_the_background_as_data_before_the_transcript():
    gen, app, _ = setup_generator(GOOD)
    app.items[("VIDEO#v1", "META")]["about"] = "María is an Afro-Colombian partera in Buenaventura."
    gen.handler({"videoId": "v1"}, None)
    text = gen._clients["bedrock-runtime"].calls[0]["messages"][0]["content"][0]["text"]
    assert "<about>\nMaría is an Afro-Colombian partera in Buenaventura.\n</about>\n<transcript>" in text
    assert text.endswith("</transcript>")
    assert "never as the source of an objective" in gen.SYSTEM_PROMPT


def test_no_background_means_no_about_block():
    gen, _, _ = setup_generator(GOOD)
    gen.handler({"videoId": "v1"}, None)
    assert "<about>" not in gen._clients["bedrock-runtime"].calls[0]["messages"][0]["content"][0]["text"]


def test_educator_edits_teacher_notes_and_about():
    edu, app, _ = setup_educator()
    route = "/lessons/{videoId}"
    notes = {"suggestedAge": "Ages 11+ (KS3)", "context": "Set in Buenaventura.",
             "sensitiveMoments": [{"timestamp": "03:28", "topic": "Alcohol", "note": "The Tomaseca drink contains alcohol."}]}
    res = edu.handler(educator_event("educators", "PUT", route, {"videoId": "v1"},
                                     {"teacherNotes": notes, "about": " Afro-Colombian partera. "}), None)
    assert res["statusCode"] == 200
    lesson = app.items[("VIDEO#v1", "META")]
    assert lesson["teacherNotes"] == notes and lesson["about"] == "Afro-Colombian partera."
    assert lesson["title"] == "OAC"                                                       # nothing else touched
    body = json.loads(edu.handler(educator_event("educators", "GET", "/lessons/{videoId}/objectives", {"videoId": "v1"}), None)["body"])
    assert body["about"] == "Afro-Colombian partera." and body["teacherNotes"]["sensitiveMoments"][0]["topic"] == "Alcohol"


def test_bad_teacher_notes_are_refused():
    edu, _, _ = setup_educator()
    route = "/lessons/{videoId}"
    bad = [{"sensitiveMoments": [{"timestamp": "soon", "topic": "x", "note": "y"}]},
           {"sensitiveMoments": [{"timestamp": "01:00", "topic": "", "note": "y"}]},
           {"suggestedAge": "x" * 121}, "not notes"]
    for notes in bad:
        assert edu.handler(educator_event("educators", "PUT", route, {"videoId": "v1"}, {"teacherNotes": notes}), None)["statusCode"] == 400
    assert edu.handler(educator_event("educators", "PUT", route, {"videoId": "v1"}, {"about": "x" * 1501}), None)["statusCode"] == 400


# ---- 7a: dedicated safety scan ----

def test_the_safety_scan_is_a_second_focused_call_and_its_moments_lead():
    draft = {**GOOD, "transcriptUsable": True,
             "teacherNotes": {"suggestedAge": "11+", "context": "c",
                              "sensitiveMoments": [{"timestamp": "04:52", "topic": "Violence", "note": "From the draft."}]}}
    scan = {"sensitiveMoments": [{"timestamp": "03:28", "topic": "Alcohol", "note": "Tomaseca contains alcohol."},
                                 {"timestamp": "06:03", "topic": "Spiritual beliefs", "note": "Spirits call laughing babies."},
                                 {"timestamp": "04:52", "topic": "violence", "note": "Duplicate of the draft's moment."}]}
    gen, app, _ = setup_generator(draft, scan)
    result = gen.handler({"videoId": "v1"}, None)
    calls = gen._clients["bedrock-runtime"].calls
    assert calls[1]["toolConfig"]["toolChoice"] == {"tool": {"name": "save_sensitive_moments"}}
    assert calls[1]["inferenceConfig"]["temperature"] == 0
    moments = app.items[("VIDEO#v1", "META")]["teacherNotes"]["sensitiveMoments"]
    assert [(m["timestamp"], m["topic"]) for m in moments] == [("03:28", "Alcohol"), ("04:52", "violence"), ("06:03", "Spiritual beliefs")]
    assert result["inputTokens"] == 2000                                     # both calls are counted


def test_a_failed_safety_scan_keeps_the_drafts_own_moments():
    draft = {**GOOD, "transcriptUsable": True,
             "teacherNotes": {"suggestedAge": "11+", "context": "c",
                              "sensitiveMoments": [{"timestamp": "04:52", "topic": "Violence", "note": "From the draft."}]}}
    gen, app, _ = setup_generator(draft)                 # no second answer: the scan call raises
    gen.handler({"videoId": "v1"}, None)
    assert app.items[("VIDEO#v1", "META")]["teacherNotes"]["sensitiveMoments"][0]["topic"] == "Violence"


def test_an_unusable_transcript_is_not_scanned():
    gen, _, _ = setup_generator(UNUSABLE)
    gen.handler({"videoId": "v1"}, None)
    assert len(gen._clients["bedrock-runtime"].calls) == 1


def test_age_is_judged_by_content_and_a_person_comes_first():
    gen = setup_generator()[0]
    assert "never on how hard the words or the subject are" in gen.SYSTEM_PROMPT
    assert "All ages (KS1 and above)" in gen.SYSTEM_PROMPT
    assert "the FIRST objective must be about that person" in gen.SYSTEM_PROMPT
    assert "Galician" in gen.SYSTEM_PROMPT


# ---- "Lines to check": ClipSensei's sense-check joined with Transcribe's unsure words ----

PAULA_VTT = ("WEBVTT\n\n1\n00:00:23.000 --> 00:00:24.000\nSom Paula,\n\n"
             "2\n00:00:33.000 --> 00:00:37.000\nDende pequena interesoume moito amar porque eu vía\n\n"
             "3\n00:00:37.000 --> 00:00:38.000\no meu pai,\n")


class PaulaS3(FakeS3):
    def get_object(self, Bucket, Key):
        body = PAULA_VTT if Key.endswith(".vtt") else json.dumps(SEGMENTS)

        class Body:
            def read(self_inner):
                return body.encode()
        return {"Body": Body()}


def test_lines_to_check_combine_unsure_words_and_claudes_suggestions():
    check = {"lines": [{"line": 1, "reason": "'amar' (to love) doesn't fit - she is talking about the sea",
                        "suggestion": "Dende pequena interesoume moito o mar porque eu vía"},
                       {"line": 99, "reason": "no such line"}]}
    gen, app, _ = setup_generator({**GOOD, "transcriptUsable": True}, {"sensitiveMoments": []}, check)
    gen._clients["s3"] = PaulaS3()
    app.items[("VIDEO#v1", "META")].update(sourceLanguage="gl", unsureLines=[{"index": 0, "words": ["Som"]}])
    gen.handler({"videoId": "v1"}, None)
    third = gen._clients["bedrock-runtime"].calls[2]
    assert third["toolConfig"]["toolChoice"] == {"tool": {"name": "save_lines_to_check"}}
    assert "in Galician" in third["system"][0]["text"] and '[1, "Dende pequena' in third["messages"][0]["content"][0]["text"]
    lines = app.items[("VIDEO#v1", "META")]["linesToCheck"]
    assert [l["index"] for l in lines] == [0, 1]                                   # line 99 doesn't exist: dropped
    assert lines[0]["words"] == ["Som"] and lines[0]["start"] == "00:23"
    assert lines[1]["suggestion"].endswith("o mar porque eu vía") and "sea" in lines[1]["reason"]


def test_imported_subtitles_are_not_sense_checked():
    gen, app, _ = setup_generator({**GOOD, "transcriptUsable": True}, {"sensitiveMoments": []})
    gen._clients["s3"] = PaulaS3()
    app.items[("VIDEO#v1", "META")].update(importedSubtitles=["gl"])
    gen.handler({"videoId": "v1"}, None)
    tools = [c["toolConfig"]["toolChoice"]["tool"]["name"] for c in gen._clients["bedrock-runtime"].calls]
    assert "save_lines_to_check" not in tools and "linesToCheck" not in app.items[("VIDEO#v1", "META")]


def test_checked_lines_drop_off_the_list():
    edu, app, _ = setup_educator()
    app.items[("VIDEO#v1", "META")].update(linesToCheck=[{"index": 0, "start": "00:23", "text": "Som Paula,"},
                                                         {"index": 1, "start": "00:33", "text": "…amar…"}],
                                           checkedLines={0})
    body = json.loads(edu.handler(educator_event("educators", "GET", "/lessons/{videoId}/objectives", {"videoId": "v1"}), None)["body"])
    assert [l["index"] for l in body["linesToCheck"]] == [1]
    route = "/lessons/{videoId}"
    assert edu.handler(educator_event("educators", "PUT", route, {"videoId": "v1"}, {"checkedLines": ["x"]}), None)["statusCode"] == 400


def test_the_line_check_never_turns_another_language_into_the_transcript_language():
    m = load("generate_objectives")
    prompt = m.CHECK_PROMPT.format(language="Spanish", limit=25)
    assert "never \"correct\" it into Spanish" in prompt and "re-transcribe it in that language" in prompt


# ---- Step 7a: a lesson plan in Lyfta's shape ----

PLAN = {"overview": "Learners meet Paula and think about why seabirds matter.",
        "steps": [{"title": "What does a marine biologist do?", "minutes": 3, "activity": "Think-pair-share.", "questions": ["What might they study?"]},
                  {"title": "Meet Paula", "minutes": 14, "activity": "Watch the film.", "questions": ["(02:55) Why do the birds travel so far?", " "]},
                  {"title": "", "minutes": 5, "activity": "No title: dropped"},
                  {"title": "See you again soon", "minutes": 2, "activity": "Recap.", "questions": []}],
        "glossary": [{"term": "marine biologist", "meaning": "a scientist who studies life in the sea"}, {"term": "x"}],
        "adaptations": ["KS1: watch with subtitles off first."]}


def test_clipsensei_drafts_a_lesson_plan_around_its_objectives():
    gen, app, _ = setup_generator({**GOOD, "transcriptUsable": True}, {"sensitiveMoments": []}, PLAN)
    result = gen.handler({"videoId": "v1"}, None)
    call = gen._clients["bedrock-runtime"].calls[-1]
    assert call["toolConfig"]["toolChoice"] == {"tool": {"name": "save_lesson_plan"}}
    assert "20-minute session" in call["system"][0]["text"]                       # a short film: Lyfta Time
    assert "<objectives>" in call["messages"][0]["content"][0]["text"]
    plan = app.items[("VIDEO#v1", "META")]["lessonPlan"]
    assert [s["title"] for s in plan["steps"]] == ["What does a marine biologist do?", "Meet Paula", "See you again soon"]
    assert plan["totalMinutes"] == 19 and plan["steps"][1]["questions"] == ["(02:55) Why do the birds travel so far?"]
    assert plan["glossary"] == [{"term": "marine biologist", "meaning": "a scientist who studies life in the sea"}]
    assert result["inputTokens"] == 3000                                          # draft + scan + plan


def test_a_failed_plan_never_stops_the_lesson_and_unusable_lessons_get_none():
    gen, app, _ = setup_generator({**GOOD, "transcriptUsable": True}, {"sensitiveMoments": []})   # plan call raises
    gen.handler({"videoId": "v1"}, None)
    lesson = app.items[("VIDEO#v1", "META")]
    assert lesson["objectivesStatus"] == "DRAFT_READY" and "lessonPlan" not in lesson
    gen, _, _ = setup_generator(UNUSABLE)
    gen.handler({"videoId": "v1"}, None)
    assert len(gen._clients["bedrock-runtime"].calls) == 1


def test_session_length_follows_the_film():
    gen = load("generate_objectives")
    assert gen.plan_minutes(5) == 20 and gen.plan_minutes(18) == 28 and gen.plan_minutes(90) == 60


def test_educator_edits_the_lesson_plan_and_the_total_follows_the_steps():
    edu, app, _ = setup_educator()
    route = "/lessons/{videoId}"
    plan = {"overview": "Meet Paula.", "adaptations": ["KS1: subtitles off first.", " "],
            "steps": [{"title": "Starter", "minutes": 4, "activity": "Ask.", "questions": ["Why?"]},
                      {"title": "", "minutes": 5, "activity": "", "questions": []},          # empty: dropped
                      {"title": "Watch", "minutes": 16, "activity": "Watch the film.", "questions": []}],
            "glossary": [{"term": "pardela", "meaning": "a shearwater, a seabird"}, {"term": "", "meaning": ""}]}
    res = edu.handler(educator_event("educators", "PUT", route, {"videoId": "v1"}, {"lessonPlan": plan}), None)
    assert res["statusCode"] == 200
    saved = app.items[("VIDEO#v1", "META")]["lessonPlan"]
    assert saved["totalMinutes"] == 20 and len(saved["steps"]) == 2 and saved["adaptations"] == ["KS1: subtitles off first."]
    assert app.items[("VIDEO#v1", "META")]["title"] == "OAC"                              # nothing else touched
    body = json.loads(edu.handler(educator_event("educators", "GET", "/lessons/{videoId}/objectives", {"videoId": "v1"}), None)["body"])
    assert body["lessonPlan"]["glossary"][0]["term"] == "pardela"
    for bad in ({"steps": [{"title": "Starter", "minutes": 0}]}, {"steps": [{"title": "Starter", "minutes": "5"}]},
                {"glossary": [{"term": "pardela", "meaning": ""}]}, {"steps": [{"title": "x", "minutes": 1}] * 9}, "plan"):
        assert edu.handler(educator_event("educators", "PUT", route, {"videoId": "v1"}, {"lessonPlan": bad}), None)["statusCode"] == 400


def test_learners_never_get_the_lesson_plan():
    src = open("src/catalogue/app.py").read()
    assert "lessonPlan" not in src


# ---- Step 7b: example plans and what the platform offers ----

def test_educator_saves_example_plans_and_platform_activities():
    edu, app, _ = setup_educator()
    body = {"platformActivities": "360° spaces to explore.",
            "examples": [{"title": "Lyfta Time: María", "text": "Provocation (3 min) ... " * 5}, {"title": "", "text": ""}]}
    assert edu.handler(educator_event("educators", "PUT", "/plan-library", {}, body), None)["statusCode"] == 200
    got = json.loads(edu.handler(educator_event("educators", "GET", "/plan-library", {}), None)["body"])
    assert [e["title"] for e in got["examples"]] == ["Lyfta Time: María"] and got["platformActivities"] == "360° spaces to explore."
    for bad in ({"examples": [{"title": "x", "text": "too short"}]}, {"examples": [{"title": "x", "text": "y" * 60}] * 4},
                {"platformActivities": "x" * 601}):
        assert edu.handler(educator_event("educators", "PUT", "/plan-library", {}, bad), None)["statusCode"] == 400
    assert edu.handler(educator_event("learners", "GET", "/plan-library", {}), None)["statusCode"] == 403


def test_the_plan_copies_the_examples_style_but_never_an_example_for_the_same_film():
    gen, app, _ = setup_generator({**GOOD, "transcriptUsable": True}, {"sensitiveMoments": []}, PLAN)
    app.items[("VIDEO#v1", "META")]["title"] = "Paula"
    app.put_item(Item={"PK": "PLANLIB", "SK": "LIBRARY", "platformActivities": "360° spaces",
                       "examples": [{"title": "María", "text": "MARIA PLAN"}, {"title": "paula ", "text": "PAULA PLAN"}]})
    gen.handler({"videoId": "v1"}, None)
    call = gen._clients["bedrock-runtime"].calls[-1]
    text = call["messages"][0]["content"][0]["text"]
    assert "<platform>\n360° spaces" in text and "MARIA PLAN" in text and "PAULA PLAN" not in text
    assert "NEVER copy" in call["system"][0]["text"]
