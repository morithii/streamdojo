"""Unit tests for POST/GET /videos with fake DynamoDB and S3 (no AWS calls)."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load():
    spec = importlib.util.spec_from_file_location("videos", ROOT / "src" / "videos" / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeTable:
    def __init__(self, items=None):
        self.put = []
        self.items = items or []

    def put_item(self, **kwargs):
        self.put.append(kwargs)

    def query(self, **kwargs):
        return {"Items": self.items}


class FakeDdb:
    """The low-level client's transact_write_items: all-or-nothing, with attribute_not_exists(PK) checks."""
    def __init__(self, existing=()):
        from boto3.dynamodb.types import TypeDeserializer
        self.deserialize, self.items = TypeDeserializer().deserialize, {k: {} for k in existing}

    def transact_write_items(self, TransactItems):
        from botocore.exceptions import ClientError
        puts = [{k: self.deserialize(v) for k, v in t["Put"]["Item"].items()} for t in TransactItems]
        reasons = [{"Code": "ConditionalCheckFailed" if (p["PK"], p["SK"]) in self.items else "None"} for p in puts]
        if any(r["Code"] != "None" for r in reasons):
            raise ClientError({"Error": {"Code": "TransactionCanceledException"}, "CancellationReasons": reasons},
                              "TransactWriteItems")
        for p in puts:
            self.items[(p["PK"], p["SK"])] = p


class FakeS3:
    def generate_presigned_post(self, **kwargs):
        self.kwargs = kwargs
        return {"url": "https://s3.example/upload", "fields": {"key": kwargs["Key"]}}


def event(groups, method="POST", body=None):
    return {
        "httpMethod": method,
        "body": json.dumps(body) if body is not None else None,
        "requestContext": {"authorizer": {"claims": {"sub": "creator-1", "cognito:groups": groups}}},
    }


def setup(items=None, existing=()):
    videos = load()
    videos._table, videos._s3, videos._ddb = FakeTable(items), FakeS3(), FakeDdb(existing)
    return videos


def written(videos, prefix):
    return next(item for key, item in videos._ddb.items.items() if key[0].startswith(prefix))


GOOD = {"title": "CloudFront and private S3", "contentType": "video/mp4", "fileSizeBytes": 50_000_000}


def test_creator_gets_signed_upload_and_lesson_record():
    videos = setup()
    res = videos.handler(event("[creators, educators]", body=GOOD), None)
    assert res["statusCode"] == 201
    item = written(videos, "VIDEO#")
    assert item["processingStatus"] == "UPLOADING"
    assert item["captionStatus"] == "PENDING" and item["objectivesStatus"] == "PENDING"
    assert item["GSI2PK"] == "CREATOR#creator-1"
    assert item["rawKey"].startswith("raw/") and item["rawKey"].endswith(".mp4")
    # S3 enforces the size limit and file type from the signed policy
    conditions = videos._s3.kwargs["Conditions"]
    assert ["content-length-range", 1, videos.MAX_BYTES] in conditions
    assert {"Content-Type": "video/mp4"} in conditions


def test_learner_cannot_upload():
    videos = setup()
    res = videos.handler(event("learners", body=GOOD), None)
    assert res["statusCode"] == 403
    assert videos._ddb.items == {}


def test_rejects_bad_input():
    videos = setup()
    for bad in [{**GOOD, "title": "x"}, {**GOOD, "contentType": "image/png"},
                {**GOOD, "fileSizeBytes": 3 * 1024 ** 3}, {**GOOD, "fileSizeBytes": "big"}]:
        assert videos.handler(event("creators", body=bad), None)["statusCode"] == 400


def test_lists_only_my_videos_newest_first():
    videos = setup(items=[{"videoId": "v1", "title": "Lesson", "processingStatus": "UPLOADING", "GSI2PK": "x"}])
    res = videos.handler(event("creators", method="GET"), None)
    body = json.loads(res["body"])
    assert body["videos"][0]["videoId"] == "v1"
    assert "GSI2PK" not in body["videos"][0]          # internal keys never leave the API


def test_list_includes_progress_details_as_plain_json():
    from decimal import Decimal
    videos = setup(items=[{"videoId": "v1", "title": "Lesson", "processingStatus": "READY", "captionStatus": "PENDING",
                           "subtitleLanguages": {"fr", "en"}, "objectiveCount": Decimal(2)}])   # what DynamoDB returns
    body = json.loads(videos.handler(event("creators", method="GET"), None)["body"])
    assert body["videos"][0]["subtitleLanguages"] == ["en", "fr"] and body["videos"][0]["objectiveCount"] == 2


# ---------------------------------------------------------------------------
# DELETE /videos/{videoId}
# ---------------------------------------------------------------------------
class FakeLessonTable:
    def __init__(self, item):
        self.item, self.updates, self.deleted = item, [], []

    def delete_item(self, **kwargs):                 # releasing the title reservation
        self.deleted.append(kwargs)

    def get_item(self, Key):
        return {"Item": dict(self.item)} if self.item else {}

    def update_item(self, **kwargs):
        if "attribute_not_exists(deletedAt)" in kwargs.get("ConditionExpression", "") and self.item.get("deletedAt"):
            raise RuntimeError("ConditionalCheckFailedException")
        self.updates.append(kwargs)
        self.item.update(deletedAt=kwargs["ExpressionAttributeValues"][":now"], deletedBy=kwargs["ExpressionAttributeValues"][":u"],
                         processingStatus="DELETED")
        for gsi in ("GSI1PK", "GSI1SK", "GSI2PK", "GSI2SK"):
            self.item.pop(gsi, None)


class FakeEvents:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def put_events(self, Entries):
        self.sent.extend(Entries)
        return {"FailedEntryCount": 1 if self.fail else 0}


def finished_lesson(**extra):
    return {"PK": "VIDEO#v1", "SK": "META", "title": "OAC explained", "creatorSub": "creator-1", "topicId": "cloud",
            "createdAt": "2026-11-01T10:00:00+00:00", "processingStartedAt": "2026-11-01T10:00:05+00:00",
            "processingStatus": "READY", "captionStatus": "READY", "objectivesStatus": "PUBLISHED",
            "GSI1PK": "CATALOGUE", "GSI1SK": "x", "GSI2PK": "CREATOR#creator-1", "GSI2SK": "y", **extra}


def delete_event(groups, sub="creator-1", body=None):
    return {"httpMethod": "DELETE", "pathParameters": {"videoId": "v1"}, "body": json.dumps(body) if body else None,
            "requestContext": {"authorizer": {"claims": {"sub": sub, "cognito:groups": groups}}}}


def setup_delete(item, fail=False):
    videos = load()
    videos._table, videos._events = FakeLessonTable(item), FakeEvents(fail)
    return videos


def test_creator_deletes_own_video_it_disappears_at_once_and_cleanup_is_announced():
    videos = setup_delete(finished_lesson())
    res = videos.handler(delete_event("[creators]"), None)
    assert res["statusCode"] == 202
    item = videos._table.item
    assert item["processingStatus"] == "DELETED" and "GSI1PK" not in item and "GSI2PK" not in item   # out of every list
    (sent,) = videos._events.sent
    detail = json.loads(sent["Detail"])
    assert sent["DetailType"] == "LessonDeleted" and detail["videoId"] == "v1" and detail["byEducator"] is False


def test_learners_cannot_delete_but_another_instructor_can_with_a_reason():
    videos = setup_delete(finished_lesson())
    assert videos.handler(delete_event("[learners]"), None)["statusCode"] == 403
    res = videos.handler(delete_event("[educators]", sub="edu-1", body={"reason": "Duplicate of lesson 3"}), None)
    assert res["statusCode"] == 202
    detail = json.loads(videos._events.sent[0]["Detail"])
    assert detail["byEducator"] is True and detail["reason"] == "Duplicate of lesson 3" and detail["creatorSub"] == "creator-1"


def test_cannot_delete_while_the_pipeline_is_still_working_on_it():
    from datetime import datetime, timezone
    just_now = datetime.now(timezone.utc).isoformat()
    busy = finished_lesson(processingStatus="PROCESSING", captionStatus="PENDING", objectivesStatus="PENDING",
                           createdAt=just_now, processingStartedAt=just_now)
    videos = setup_delete(busy)
    assert videos.handler(delete_event("[creators]"), None)["statusCode"] == 409
    assert videos._events.sent == []
    # an upload that never arrived, or a failed one, can be deleted straight away
    for status in ("UPLOADING", "FAILED"):
        videos = setup_delete({**busy, "processingStatus": status})
        assert videos.handler(delete_event("[creators]"), None)["statusCode"] == 202


def test_if_the_cleanup_event_fails_a_retry_resends_it():
    videos = setup_delete(finished_lesson(), fail=True)
    assert videos.handler(delete_event("[creators]"), None)["statusCode"] == 502       # hidden, but cleanup didn't start
    videos._events = FakeEvents()
    assert videos.handler(delete_event("[creators]"), None)["statusCode"] == 202       # already DELETED -> just re-announce
    assert len(videos._table.updates) == 1                                            # hidden only once


def test_unknown_video_is_404():
    videos = setup_delete(None)
    assert videos.handler(delete_event("[creators]"), None)["statusCode"] == 404


# ---- titles are unique across StreamDojo ----

def test_upload_reserves_its_title_in_the_same_transaction():
    videos = setup()
    assert videos.handler(event("creators", body=GOOD), None)["statusCode"] == 201
    reservation = written(videos, "TITLE#")
    assert reservation["PK"] == "TITLE#cloudfront and private s3"
    assert reservation["videoId"] == written(videos, "VIDEO#")["videoId"]


def test_a_title_already_in_use_is_refused_however_it_is_written():
    videos = setup(existing=[("TITLE#cloudfront and private s3", "TITLE")])
    for title in ("CloudFront and private S3", "cloudfront AND private s3!", "  CloudFront – and private   S3 "):
        res = videos.handler(event("creators", body={**GOOD, "title": title}), None)
        assert res["statusCode"] == 409 and json.loads(res["body"])["code"] == "TITLE_TAKEN"
    assert not any(key[0].startswith("VIDEO#") for key in videos._ddb.items)      # nothing half-written


def test_titles_compare_without_case_accents_or_punctuation():
    videos = load()
    assert videos.title_key("Catching Babies (Colombia)") == videos.title_key("catching babies - colombia")
    assert videos.title_key("Partería en Colombia") == videos.title_key("parteria en colombia")
    assert videos.title_key("Colombia v.9") != videos.title_key("Colombia v.10")


def test_deleting_a_video_frees_its_title():
    videos = setup_delete(finished_lesson())
    videos.handler(delete_event("[creators]"), None)
    (released,) = videos._table.deleted
    assert released["Key"] == {"PK": "TITLE#oac explained", "SK": "TITLE"}
    assert released["ExpressionAttributeValues"] == {":v": "v1"}                 # only if this lesson holds it


def test_about_this_film_is_saved_with_the_lesson_and_limited():
    videos = setup()
    about = "María is an Afro-Colombian partera in Buenaventura."
    assert videos.handler(event("creators", body={**GOOD, "about": f"  {about}  "}), None)["statusCode"] == 201
    assert written(videos, "VIDEO#")["about"] == about
    assert videos.handler(event("creators", body={**GOOD, "title": "Another", "about": "x" * 1501}), None)["statusCode"] == 400
    videos = setup()
    videos.handler(event("creators", body=GOOD), None)
    assert "about" not in written(videos, "VIDEO#")                               # optional: nothing stored when empty


# ---- subtitles the creator already has (.vtt): uploaded with the video ----

GL = "WEBVTT\n\n1\n00:00:23.000 --> 00:00:25.000\nSon Paula, son bióloga mariña.\n"
EN = "WEBVTT\n\n1\n00:00:23.000 --> 00:00:25.000\nI'm Paula, I'm a marine biologist.\n"


class FakeMediaS3:
    def __init__(self):
        self.puts = {}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.puts[Key] = Body.decode()


def test_uploaded_subtitles_are_stored_and_the_main_language_recorded():
    videos = setup()
    videos.MEDIA_BUCKET, videos._s3_media = "media", FakeMediaS3()
    body = {**GOOD, "subtitles": [{"lang": "gl", "text": "﻿" + GL, "main": True}, {"lang": "en", "text": EN}]}
    assert videos.handler(event("creators", body=body), None)["statusCode"] == 201
    lesson = written(videos, "VIDEO#")
    assert lesson["importedSubtitles"] == ["gl", "en"] and lesson["importMain"] == "gl"
    puts = videos._s3_media.puts
    assert puts[f"processed/{lesson['videoId']}/transcript/imported/gl.vtt"] == GL               # byte-order mark removed
    assert f"processed/{lesson['videoId']}/transcript/imported/en.vtt" in puts


def test_a_single_subtitle_file_is_the_main_one():
    videos = setup()
    videos.MEDIA_BUCKET, videos._s3_media = "media", FakeMediaS3()
    videos.handler(event("creators", body={**GOOD, "subtitles": [{"lang": "gl", "text": GL}]}), None)
    assert written(videos, "VIDEO#")["importMain"] == "gl"


def test_bad_subtitle_files_are_refused_before_anything_is_saved():
    for subs in ([{"lang": "Galician", "text": GL}], [{"lang": "gl", "text": "just words"}],
                 [{"lang": "gl", "text": GL, "main": True}, {"lang": "gl", "text": GL}],
                 [{"lang": "gl", "text": GL}, {"lang": "en", "text": EN}],                    # which one is spoken?
                 [{"lang": "gl", "text": GL, "main": True}, {"lang": "en", "text": EN, "main": True}],
                 [{"lang": "gl", "text": GL * 20000}]):
        videos = setup()
        videos.MEDIA_BUCKET, videos._s3_media = "media", FakeMediaS3()
        assert videos.handler(event("creators", body={**GOOD, "subtitles": subs}), None)["statusCode"] == 400
        assert videos._ddb.items == {} and videos._s3_media.puts == {}


def test_the_creator_can_say_which_language_is_spoken():
    videos = setup()
    videos.handler(event("creators", body={**GOOD, "spokenLanguage": "gl"}), None)
    assert written(videos, "VIDEO#")["spokenLanguage"] == "gl"
    videos = setup()
    assert videos.handler(event("creators", body={**GOOD, "spokenLanguage": "Galician"}), None)["statusCode"] == 400


def test_an_instructor_in_the_new_group_can_remove_a_lesson():
    # Step 11: the "instructors" group does what creators and educators used to
    videos = setup_delete(finished_lesson())
    assert videos.handler(delete_event("[instructors]", sub="inst-1", body={"reason": "Old version"}), None)["statusCode"] == 202
    assert videos.INSTRUCTOR_GROUPS == {"instructors", "educators", "creators"}
