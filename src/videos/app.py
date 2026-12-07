"""POST /videos and GET /videos - creators start uploads and list their own videos.
DELETE /videos/{videoId} - a creator deletes their own video, or an educator deletes any lesson.

POST returns a presigned POST: a short-lived, signed form that lets the browser
upload straight to S3. The video never passes through Lambda or API Gateway
(which have 6 MB / 10 MB limits), and S3 itself enforces the size limit and
file type written into the signed policy.
"""
import json
import os
import re
import unicodedata
import uuid
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.config import Config
from botocore.exceptions import ClientError

TABLE_NAME = os.environ.get("TABLE_NAME", "")
UPLOAD_BUCKET = os.environ.get("UPLOAD_BUCKET", "")
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*")
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "")
REGION = os.environ.get("AWS_REGION", "eu-west-2")

MAX_BYTES = 2 * 1024 ** 3                 # 2 GB per video
MAX_ABOUT = 1500                          # "About this film": the creator's background for ClipSensei
MEDIA_BUCKET = os.environ.get("MEDIA_BUCKET", "")
MAX_SUBTITLE_FILES = 8
MAX_SUBTITLE_CHARS = 500_000              # a WebVTT for a 1-hour film is ~100 KB
LANGUAGE_CODE = re.compile(r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$")   # any ISO 639 code: "gl", "es-US", "sgn"
URL_EXPIRES_SECONDS = 15 * 60             # the upload form is valid for 15 minutes
CONTENT_TYPES = {"video/mp4": "mp4", "video/quicktime": "mov"}

_table = None
_s3 = None
_events = None
_ddb = None
BUSY_MINUTES = 60                         # a video still in the pipeline after this long has stalled: deletable


def table():
    global _table
    if _table is None:
        _table = boto3.resource("dynamodb").Table(TABLE_NAME)
    return _table


_s3_media = None


def s3_media():
    """Plain S3 client for writing imported subtitles (the other one is set up for signing browser uploads)."""
    global _s3_media
    if _s3_media is None:
        _s3_media = boto3.client("s3")
    return _s3_media


def ddb():
    """Low-level DynamoDB client, for the transaction that writes a lesson and its title together."""
    global _ddb
    if _ddb is None:
        _ddb = boto3.client("dynamodb")
    return _ddb


def typed(item):
    serializer = TypeSerializer()
    return {name: serializer.serialize(value) for name, value in item.items()}


def title_key(title):
    """The form two titles are compared in: case, accents, punctuation and spacing don't count.
    "Catching Babies (Colombia)" == "catching babies - colombia" == "Catching Babies Colombia".
    The same function is in src/videos, src/educator and scripts/reserve_titles.py - keep them identical."""
    text = unicodedata.normalize("NFKD", str(title))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def title_taken(error):
    """True if the transaction failed because the title reservation (the 2nd write) already exists."""
    reasons = error.response.get("CancellationReasons") or []
    return (error.response["Error"]["Code"] == "TransactionCanceledException"
            and len(reasons) > 1 and reasons[1].get("Code") == "ConditionalCheckFailed")


def s3():
    """Regional endpoint + SigV4, so the signed form works in eu-west-2 without redirects."""
    global _s3
    if _s3 is None:
        _s3 = boto3.client(
            "s3",
            region_name=REGION,
            endpoint_url=f"https://s3.{REGION}.amazonaws.com",
            config=Config(signature_version="s3v4"),
        )
    return _s3


def response(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": ALLOWED_ORIGIN},
        "body": json.dumps(body),
    }


def caller(event):
    """The signed-in user's ID and groups, from the token API Gateway already verified."""
    claims = event["requestContext"]["authorizer"]["claims"]
    raw = claims.get("cognito:groups") or ""
    groups = raw if isinstance(raw, list) else raw.strip("[]").replace(",", " ").split()
    return claims["sub"], set(groups)


def validate(body):
    """Return (cleaned values, None) or (None, error message)."""
    title = str(body.get("title", "")).strip()
    content_type = body.get("contentType")
    size = body.get("fileSizeBytes")
    if not 3 <= len(title) <= 120:
        return None, "title must be 3-120 characters"
    if content_type not in CONTENT_TYPES:
        return None, "contentType must be video/mp4 or video/quicktime"
    if not isinstance(size, int) or not 0 < size <= MAX_BYTES:
        return None, "fileSizeBytes must be a whole number between 1 and 2 GB"
    about = str(body.get("about") or "").strip()
    if len(about) > MAX_ABOUT:
        return None, f"about must be at most {MAX_ABOUT} characters"
    subtitles, error = validate_subtitles(body.get("subtitles"))
    if error:
        return None, error
    spoken = str(body.get("spokenLanguage") or "").strip()       # "" = detect automatically
    if spoken and not LANGUAGE_CODE.match(spoken):
        return None, "spokenLanguage must be a language code such as gl, or empty to detect it"
    return {"title": title, "contentType": content_type, "fileSizeBytes": size, "about": about,
            "subtitles": subtitles, "spokenLanguage": spoken}, None


def validate_subtitles(raw):
    """Subtitles the creator already has (e.g. Lyfta's own .vtt files): [{lang, text, main}].
    With them, the pipeline skips Transcribe: nothing is misheard. Exactly one is the main text
    (the language spoken in the film), which ClipSensei reads and the other languages are translated from."""
    if not raw:
        return [], None
    if not isinstance(raw, list) or len(raw) > MAX_SUBTITLE_FILES:
        return None, f"up to {MAX_SUBTITLE_FILES} subtitle files"
    cleaned, seen = [], set()
    for item in raw:
        item = item if isinstance(item, dict) else {}
        lang, text = str(item.get("lang") or "").strip(), str(item.get("text") or "").lstrip("\ufeff")
        if not LANGUAGE_CODE.match(lang):
            return None, "each subtitle file needs a language code, e.g. gl or en"
        if lang in seen:
            return None, f"two subtitle files are both marked {lang}"
        if not text.startswith("WEBVTT") or "-->" not in text or len(text) > MAX_SUBTITLE_CHARS:
            return None, f"the {lang} subtitles aren't a WebVTT (.vtt) file with timed lines"
        seen.add(lang)
        cleaned.append({"lang": lang, "text": text, "main": item.get("main") is True})
    mains = [s for s in cleaned if s["main"]]
    if len(cleaned) == 1 and not mains:
        cleaned[0]["main"], mains = True, [cleaned[0]]
    if len(mains) != 1:
        return None, "mark exactly one subtitle file as the language spoken in the film"
    return cleaned, None


def create_video(user_id, body):
    values, error = validate(body)
    if error:
        return response(400, {"message": error})

    video_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    key = f"raw/{video_id}.{CONTENT_TYPES[values['contentType']]}"

    # Create the lesson record AND reserve its title in one transaction: both happen or neither does,
    # so two uploads with the same title at the same moment can't both get through
    lesson = {
        "PK": f"VIDEO#{video_id}",
        "SK": "META",
        "videoId": video_id,
        "title": values["title"],
        "creatorSub": user_id,
        "createdAt": now,
        "rawKey": key,
        "contentType": values["contentType"],
        "fileSizeBytes": values["fileSizeBytes"],
        "processingStatus": "UPLOADING",
        "captionStatus": "PENDING",
        "objectivesStatus": "PENDING",
        "GSI2PK": f"CREATOR#{user_id}",
        "GSI2SK": now,
    }
    if values["about"]:                       # trusted background ClipSensei may use (it never invents beyond it)
        lesson["about"] = values["about"]
    if values["spokenLanguage"]:              # the creator said which language is spoken: Transcribe doesn't guess
        lesson["spokenLanguage"] = values["spokenLanguage"]
    if values["subtitles"]:                   # the pipeline uses these instead of Transcribe
        lesson["importedSubtitles"] = [s["lang"] for s in values["subtitles"]]
        lesson["importMain"] = next(s["lang"] for s in values["subtitles"] if s["main"])
    reservation = {"PK": f"TITLE#{title_key(values['title'])}", "SK": "TITLE", "videoId": video_id,
                   "title": values["title"], "reservedAt": now}
    try:
        ddb().transact_write_items(TransactItems=[
            {"Put": {"TableName": TABLE_NAME, "Item": typed(lesson),
                     "ConditionExpression": "attribute_not_exists(PK)"}},       # never overwrite an existing lesson
            {"Put": {"TableName": TABLE_NAME, "Item": typed(reservation),
                     "ConditionExpression": "attribute_not_exists(PK)"}},       # the title isn't used by another lesson
        ])
    except ClientError as error:
        if title_taken(error):
            return response(409, {"code": "TITLE_TAKEN",
                                  "message": f"A lesson called “{values['title']}” already exists - choose a different title."})
        raise

    # Imported subtitles go next to the transcript; the pipeline picks them up after the transcode
    for sub in values["subtitles"]:
        s3_media().put_object(Bucket=MEDIA_BUCKET, Key=f"processed/{video_id}/transcript/imported/{sub['lang']}.vtt",
                              Body=sub["text"].encode("utf-8"), ContentType="text/vtt")

    # Signed upload form: S3 rejects anything bigger than 2 GB or of another type
    upload = s3().generate_presigned_post(
        Bucket=UPLOAD_BUCKET,
        Key=key,
        Fields={"Content-Type": values["contentType"]},
        Conditions=[
            {"Content-Type": values["contentType"]},
            ["content-length-range", 1, MAX_BYTES],
        ],
        ExpiresIn=URL_EXPIRES_SECONDS,
    )
    return response(201, {
        "videoId": video_id,
        "upload": upload,                                  # {"url": ..., "fields": {...}}
        "expiresInSeconds": URL_EXPIRES_SECONDS,
    })


def list_videos(user_id):
    result = table().query(
        IndexName="GSI2",
        KeyConditionExpression=Key("GSI2PK").eq(f"CREATOR#{user_id}"),
        ScanIndexForward=False,                            # newest first
        Limit=50,
    )
    fields = ["videoId", "title", "createdAt", "processingStartedAt", "processingStatus", "captionStatus", "objectivesStatus",
              "rejectionReason",
              # exact progress for the creator's tracker: which stage is running, and when each one started
              "stage", "processedAt", "translatingAt", "safetyCheckAt", "draftingAt", "draftReadyAt",
              "transcodePhase", "moderationStatus"]
    videos = []
    for item in result.get("Items", []):
        video = {f: item.get(f) for f in fields}
        # For the creator's progress tracker: which subtitle languages exist so far, and how many questions
        video["subtitleLanguages"] = sorted(item.get("subtitleLanguages", set()))     # a DynamoDB set -> JSON list
        video["objectiveCount"] = int(item.get("objectiveCount", 0))                  # a Decimal -> JSON number
        if item.get("transcodePercent") is not None:
            video["transcodePercent"] = int(item["transcodePercent"])                   # live %, from MediaConvert events
        videos.append(video)
    return response(200, {"videos": videos})


# ---------------------------------------------------------------------------
# Delete: hide the lesson NOW, then let the cleanup function remove everything else
# ---------------------------------------------------------------------------
def pipeline_busy(item, now):
    """True while Step Functions is still working on this video (deleting then would race the pipeline)."""
    if item.get("processingStatus") in ("UPLOADING", "FAILED", "DELETED"):
        return False
    if item.get("captionStatus") == "FAILED" or item.get("objectivesStatus") in ("DRAFT_READY", "PUBLISHED", "REJECTED", "FAILED"):
        return False                                                                # finished, one way or another
    started = item.get("processingStartedAt") or item.get("createdAt")
    minutes = (now - datetime.fromisoformat(started.replace("Z", "+00:00"))).total_seconds() / 60
    return minutes < BUSY_MINUTES


def events():
    global _events
    if _events is None:
        _events = boto3.client("events")
    return _events


def release_title(title, video_id):
    """Free a title - only if this lesson holds it (an older lesson may never have reserved one)."""
    if not title:
        return
    try:
        table().delete_item(Key={"PK": f"TITLE#{title_key(title)}", "SK": "TITLE"},
                            ConditionExpression="videoId = :v", ExpressionAttributeValues={":v": video_id})
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise


# Step 11: one "instructor" role makes, reviews and teaches. The old creators/educators groups still count,
# so existing accounts keep working; new instructors go in the "instructors" group.
INSTRUCTOR_GROUPS = {"instructors", "educators", "creators"}


def delete_video(user_id, groups, video_id, body):
    key = {"PK": f"VIDEO#{video_id}", "SK": "META"}
    item = table().get_item(Key=key).get("Item")
    if not item:
        return response(404, {"message": "Video not found"})
    if not groups & INSTRUCTOR_GROUPS:
        return response(403, {"message": "Only an instructor can delete a video"})
    is_owner = item.get("creatorSub") == user_id    # someone else deleting it: the uploader is told why
    reason = str(body.get("reason") or "").strip()[:500]
    now = datetime.now(timezone.utc)

    if not item.get("deletedAt"):                  # a retry after a failed announce skips straight to the event
        if pipeline_busy(item, now):
            return response(409, {"message": "This video is still being processed. Try again when the tracker shows it has finished."})
        try:
            # Gone from every list at once (catalogue, drafts queue, creator's uploads). DELETED also stops a
            # pipeline that hasn't started yet: its first step only claims videos that are still UPLOADING.
            table().update_item(
                Key=key,
                UpdateExpression=("SET deletedAt = :now, deletedBy = :u, processingStatus = :deleted "
                                  "REMOVE GSI1PK, GSI1SK, GSI2PK, GSI2SK"),
                ConditionExpression="attribute_not_exists(deletedAt)",
                ExpressionAttributeValues={":now": now.isoformat(timespec="seconds"), ":u": user_id, ":deleted": "DELETED"})
        except Exception as error:                 # noqa: BLE001
            if "ConditionalCheckFailed" not in type(error).__name__ + str(error):
                raise                              # someone else deleting it at the same moment is fine

    release_title(item.get("title"), video_id)     # the title can be used again, e.g. for a fixed re-upload
    detail = {"videoId": video_id, "title": item.get("title"), "creatorSub": item.get("creatorSub"),
              "topicId": item.get("topicId"), "deletedBy": item.get("deletedBy", user_id),
              "byEducator": not is_owner, "reason": reason}
    # Unlike notifications, this event MUST go out: it's what starts the cleanup
    result = events().put_events(Entries=[{"EventBusName": EVENT_BUS_NAME, "Source": "streamdojo",
                                           "DetailType": "LessonDeleted", "Detail": json.dumps(detail, default=str)}])
    if result.get("FailedEntryCount"):
        return response(502, {"message": "The video is hidden, but its cleanup didn't start. Please try deleting it again."})
    print(json.dumps({"level": "INFO", "message": "video deleted", "videoId": video_id, "by": user_id, "byEducator": not is_owner}))
    return response(202, {"videoId": video_id, "message": "Deleted. Its files and learner data are being removed."})


def handler(event, context):
    user_id, groups = caller(event)
    if event["httpMethod"] == "DELETE":
        try:
            body = json.loads(event.get("body") or "{}")
        except json.JSONDecodeError:
            body = {}
        return delete_video(user_id, groups, event["pathParameters"]["videoId"], body)
    if not groups & INSTRUCTOR_GROUPS:
        return response(403, {"message": "Only instructors can upload or list uploads"})

    if event["httpMethod"] == "GET":
        return list_videos(user_id)

    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return response(400, {"message": "Body must be valid JSON"})
    return create_video(user_id, body)
