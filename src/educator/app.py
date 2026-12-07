"""Educator API - review ClipSensei's draft objectives, edit them, and publish the lesson.

GET  /lessons?status=DRAFT                            lessons waiting for review (oldest first)
GET  /lessons/{videoId}/objectives                    objectives with prompts AND answer keys
PUT  /lessons/{videoId}     {"title": ..., "position": n}   rename the lesson and/or set its place in the course
PUT  /lessons/{videoId}/objectives/{objectiveId}      save the educator's edits
POST /lessons/{videoId}/objectives                    add an objective ClipSensei didn't pick (max 5)
DELETE /lessons/{videoId}/objectives/{objectiveId}    remove a weak draft objective (drafts only, keep at least 1)
POST /lessons/{videoId}/reject      {"reason": ...}   send a draft back to its creator (reason required)
POST /lessons/{videoId}/publish   {"topic": "..."}    publish: DRAFTS queue -> CATALOGUE

Educators only. Nothing is shown to learners until an educator publishes it.
"""
import json
import os
import re
import unicodedata
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

TABLE_NAME = os.environ.get("TABLE_NAME", "")
KEYS_TABLE_NAME = os.environ.get("KEYS_TABLE_NAME", "")
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*")
TIMESTAMP = re.compile(r"^\d{1,3}:\d{2}$")
MEDIA_BUCKET = os.environ.get("MEDIA_BUCKET", "")
TRANSLATE_FUNCTION = os.environ.get("TRANSLATE_FUNCTION", "")
PIPELINE_ARN = os.environ.get("PIPELINE_ARN", "")
REPROCESS_MINUTES = 30                    # a second re-process can start after this, if the first got stuck
MEDIA_PREFIX = "/media/"             # CloudFront serves the media bucket here (same paths the learner player uses)
LANGUAGE_NAMES = {"en": "English", "fr": "Français", "es": "Español", "it": "Italiano", "el": "Ελληνικά", "gl": "Galego"}
MAX_OBJECTIVES = 5

_tables = {}


def table(name):
    if name not in _tables:
        _tables[name] = boto3.resource("dynamodb").Table(name)
    return _tables[name]


_clients = {}


def client(name):
    if name not in _clients:
        _clients[name] = boto3.client(name)
    return _clients[name]

# --- Step 20: business events -------------------------------------------------------------
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "")


def announce(detail_type, detail):
    """Tell the rest of StreamDojo what just happened, via EventBridge. Whoever cares (today: the
    notifier that fills the bell) subscribes with a rule. Never breaks the main action: if the event
    can't be sent, the lesson is still published / the answer is still marked, and we log it."""
    if not EVENT_BUS_NAME:
        return
    try:
        result = client("events").put_events(Entries=[{
            "EventBusName": EVENT_BUS_NAME, "Source": "streamdojo", "DetailType": detail_type,
            "Detail": json.dumps(detail, default=str)}])
        if result.get("FailedEntryCount"):
            print(json.dumps({"level": "WARNING", "message": "event not accepted", "detailType": detail_type,
                              "entries": result.get("Entries")}))
    except Exception as error:                        # noqa: BLE001 - notifications are best-effort
        print(json.dumps({"level": "WARNING", "message": "could not announce event", "detailType": detail_type,
                          "error": str(error)}))



def response(status, body):
    return {"statusCode": status,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": ALLOWED_ORIGIN},
            "body": json.dumps(body, default=lambda v: int(v) if v == int(v) else float(v))}   # DynamoDB Decimals


def caller(event):
    claims = event["requestContext"]["authorizer"]["claims"]
    raw = claims.get("cognito:groups") or ""
    groups = raw if isinstance(raw, list) else raw.strip("[]").replace(",", " ").split()
    return claims["sub"], set(groups)


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]


def list_drafts():
    result = table(TABLE_NAME).query(IndexName="GSI1", KeyConditionExpression=Key("GSI1PK").eq("DRAFTS"),
                                     ScanIndexForward=True, Limit=50)          # oldest first: a fair queue
    fields = ["videoId", "title", "createdAt", "captionStatus", "objectivesStatus", "objectiveCount", "moderationStatus",
              "draftWarning", "languageWarning"]
    lessons = []
    for item in result.get("Items", []):
        lesson = {f: item.get(f) for f in fields}
        lesson["progress"] = progress_of(item)          # so the dashboard can show a re-process as it runs
        lessons.append(lesson)
    return response(200, {"lessons": lessons})


def progress_of(lesson):
    """What a redraft / re-transcribe is doing right now (the same shape on the dashboard and the review page)."""
    return {"reprocessStartedAt": int(lesson["reprocessStartedAt"]) if lesson.get("reprocessStartedAt") else None,
            "reprocessMode": lesson.get("reprocessMode"), "stage": lesson.get("stage"),
            "captionStatus": lesson.get("captionStatus"), "objectivesStatus": lesson.get("objectivesStatus"),
            "languages": sorted(lesson.get("subtitleLanguages") or []),
            "durationMs": int(lesson["durationMs"]) if lesson.get("durationMs") else None}   # for the time estimate


def get_objectives(video_id):
    lesson = table(TABLE_NAME).get_item(Key={"PK": f"VIDEO#{video_id}", "SK": "META"}).get("Item")
    if not lesson:
        return response(404, {"message": "Lesson not found"})
    public = [i for i in table(TABLE_NAME).query(KeyConditionExpression=Key("PK").eq(f"VIDEO#{video_id}") & Key("SK").begins_with("OBJ#"))["Items"]
              if i["SK"].startswith("OBJ#")]
    keys = {k["objectiveId"]: k for k in table(KEYS_TABLE_NAME).query(KeyConditionExpression=Key("PK").eq(f"VIDEO#{video_id}"))["Items"]}
    objectives = []
    for p in sorted(public, key=lambda item: item["objectiveId"]):
        k = keys.get(p["objectiveId"], {})
        objectives.append({"objectiveId": p["objectiveId"], "objective": p["objective"], "prompts": p["prompts"],
                           "timestamp": p["timestamp"], "status": p["status"],
                           "essentialPoints": k.get("essentialPoints", []), "modelAnswer": k.get("modelAnswer"),
                           "hint": k.get("hint")})
    # The educator must be able to WATCH the draft before approving it: same HLS stream and subtitles
    # the learner will get. Drafts are already transcoded - only publishing is pending.
    languages = sorted(lesson.get("subtitleLanguages", set()), key=lambda l: (l != "en", l))   # English first
    subtitles = [{"lang": lang, "label": LANGUAGE_NAMES.get(lang, lang),
                  "url": MEDIA_PREFIX + subtitle_path(video_id, lang, lesson.get("subtitleVersion"))} for lang in languages]
    media = lambda key: MEDIA_PREFIX + lesson[key] if lesson.get(key) else None    # noqa: E731
    return response(200, {"videoId": video_id, "title": lesson.get("title"), "suggestedTitle": lesson.get("suggestedTitle"),
                          "position": lesson.get("position"), "topicName": lesson.get("topicName"),
                          "previousTopic": lesson.get("previousTopic") or "",
                          "objectivesStatus": lesson.get("objectivesStatus"), "objectives": objectives,
                          "sourceLanguage": lesson.get("sourceLanguage") or "en",          # the language actually spoken
                          "spokenLanguage": lesson.get("spokenLanguage") or "",            # "" = detected automatically
                          "languageWarning": lesson.get("languageWarning"),
                          # lines a teacher should listen to (Transcribe unsure / ClipSensei's sense-check), minus checked ones
                          "linesToCheck": [{**line, "index": int(line["index"])} for line in lesson.get("linesToCheck") or []
                                           if int(line["index"]) not in {int(i) for i in lesson.get("checkedLines") or []}],
                          # live progress of a redraft / re-transcribe, for the tracker on the review page
                          "progress": progress_of(lesson),
                          "subtitleVersion": int(lesson.get("subtitleVersion") or 0),     # sent back when saving edits
                          # ClipSensei's extras: a warning if the transcript was unusable, notes for the
                          # teacher (educators only - never sent to learners) and unmarked reflection questions
                          "draftWarning": lesson.get("draftWarning"), "teacherNotes": lesson.get("teacherNotes"),
                          "about": lesson.get("about") or "",                   # the creator's background for ClipSensei
                          "lessonPlan": lesson.get("lessonPlan"),               # ClipSensei's plan (educators only)
                          "reflectionQuestions": lesson.get("reflectionQuestions") or [],
                          "hlsUrl": media("hlsPath"), "thumbnailUrl": media("thumbnailPath"),
                          "durationMs": lesson.get("durationMs"), "subtitles": subtitles,
                          # Rekognition safety check: CLEAN / FLAGGED / UNCHECKED, with the flagged moments
                          "moderationStatus": lesson.get("moderationStatus"), "moderationNote": lesson.get("moderationNote"),
                          "moderationFlags": [{**f, "confidence": int(f.get("confidence", 0)),
                                               "startMs": int(f.get("startMs", 0)), "endMs": int(f.get("endMs", 0))}
                                              for f in lesson.get("moderationFlags") or []]})


def validate_edit(body):
    for field in ("objective", "modelAnswer", "hint"):
        if not isinstance(body.get(field), str) or not body[field].strip():
            return f"{field} is required"
    points, prompts = body.get("essentialPoints"), body.get("prompts")
    if not isinstance(points, list) or not 2 <= len(points) <= 4 or not all(isinstance(p, str) and p.strip() for p in points):
        return "essentialPoints must be a list of 2-4 non-empty points"
    if not isinstance(prompts, list) or len(prompts) != 3 or not all(isinstance(p, str) and p.strip() for p in prompts):
        return "prompts must be a list of 3 questions"
    if not TIMESTAMP.match(str(body.get("timestamp", ""))):
        return "timestamp must look like mm:ss"
    return None


def update_objective(video_id, objective_id, body, user_id):
    error = validate_edit(body)
    if error:
        return response(400, {"message": error})
    key = {"PK": f"VIDEO#{video_id}", "SK": f"OBJ#{objective_id}"}
    if "Item" not in table(TABLE_NAME).get_item(Key=key):
        return response(404, {"message": "Objective not found"})
    table(TABLE_NAME).update_item(
        Key=key, UpdateExpression="SET objective = :o, prompts = :p, #ts = :t, editedBy = :u, editedAt = :at",
        ExpressionAttributeNames={"#ts": "timestamp"},
        ExpressionAttributeValues={":o": body["objective"].strip(), ":p": [p.strip() for p in body["prompts"]],
                                   ":t": body["timestamp"], ":u": user_id, ":at": now()})
    table(KEYS_TABLE_NAME).update_item(
        Key=key, UpdateExpression="SET essentialPoints = :e, modelAnswer = :m, hint = :h",
        ExpressionAttributeValues={":e": [{"pointId": f"p{i}", "text": p.strip()} for i, p in enumerate(body["essentialPoints"], 1)],
                                   ":m": body["modelAnswer"].strip(), ":h": body["hint"].strip()})
    return response(200, {"message": "Saved", "objectiveId": objective_id})


MAX_REFLECTION_QUESTIONS = 3


def save_reflection_questions(video_id, questions, user_id):
    """Reflection questions are for discussion: 0-3 open questions, never marked or scored."""
    if not isinstance(questions, list) or len(questions) > MAX_REFLECTION_QUESTIONS \
            or not all(isinstance(q, str) and 5 <= len(q.strip()) <= 300 for q in questions):
        return response(400, {"message": f"reflectionQuestions must be up to {MAX_REFLECTION_QUESTIONS} questions of 5-300 characters"})
    lesson_key = {"PK": f"VIDEO#{video_id}", "SK": "META"}
    if "Item" not in table(TABLE_NAME).get_item(Key=lesson_key):
        return response(404, {"message": "Lesson not found"})
    table(TABLE_NAME).update_item(Key=lesson_key, UpdateExpression="SET reflectionQuestions = :q, editedBy = :u, editedAt = :at",
                                  ExpressionAttributeValues={":q": [q.strip() for q in questions], ":u": user_id, ":at": now()})
    return response(200, {"message": "Saved", "reflectionQuestions": [q.strip() for q in questions]})


def title_key(title):
    """The form two titles are compared in: case, accents, punctuation and spacing don't count.
    "Catching Babies (Colombia)" == "catching babies - colombia" == "Catching Babies Colombia".
    The same function is in src/videos, src/educator and scripts/reserve_titles.py - keep them identical."""
    text = unicodedata.normalize("NFKD", str(title))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def release_title(title, video_id):
    """Free a title held by this lesson (rejected or renamed). Older lessons may hold none: that's fine."""
    if not title:
        return
    try:
        table(TABLE_NAME).delete_item(Key={"PK": f"TITLE#{title_key(title)}", "SK": "TITLE"},
                                      ConditionExpression="videoId = :v", ExpressionAttributeValues={":v": video_id})
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise


def reserve_title(title, video_id):
    """Claim a title for this lesson. Returns False if another lesson already has it."""
    try:
        table(TABLE_NAME).put_item(Item={"PK": f"TITLE#{title_key(title)}", "SK": "TITLE", "videoId": video_id,
                                         "title": title, "reservedAt": now()},
                                   ConditionExpression="attribute_not_exists(PK) OR videoId = :v",
                                   ExpressionAttributeValues={":v": video_id})
        return True
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return False


MAX_ABOUT = 1500
MAX_NOTE_MOMENTS = 20


def clean_teacher_notes(notes):
    """(notes, error) - what an educator typed: age, context, and timestamped sensitive moments."""
    if not isinstance(notes, dict):
        return None, "teacherNotes must be an object"
    age, context = str(notes.get("suggestedAge") or "").strip(), str(notes.get("context") or "").strip()
    if len(age) > 120 or len(context) > 1500:
        return None, "suggested age is at most 120 characters and context at most 1500"
    moments = notes.get("sensitiveMoments") or []
    if not isinstance(moments, list) or len(moments) > MAX_NOTE_MOMENTS:
        return None, f"up to {MAX_NOTE_MOMENTS} sensitive moments"
    cleaned = []
    for moment in moments:
        moment = moment if isinstance(moment, dict) else {}
        stamp = str(moment.get("timestamp") or "").strip()
        topic, note = str(moment.get("topic") or "").strip(), str(moment.get("note") or "").strip()
        if not TIMESTAMP.match(stamp) or not 1 <= len(topic) <= 60 or not 1 <= len(note) <= 300:
            return None, "each sensitive moment needs a mm:ss time, a short topic and a note (up to 300 characters)"
        cleaned.append({"timestamp": stamp, "topic": topic, "note": note})
    return {"suggestedAge": age, "context": context, "sensitiveMoments": cleaned}, None


def clean_lesson_plan(plan):
    """(plan, error) - the lesson plan as an educator edited it. Empty steps and glossary rows are dropped;
    the total is always the sum of the steps."""
    if not isinstance(plan, dict):
        return None, "lessonPlan must be an object"
    steps, glossary, adaptations = plan.get("steps") or [], plan.get("glossary") or [], plan.get("adaptations") or []
    if not all(isinstance(x, list) for x in (steps, glossary, adaptations)) or len(steps) > 8 or len(glossary) > 12 or len(adaptations) > 5:
        return None, "a lesson plan has up to 8 steps, 12 glossary words and 5 tips"
    overview = str(plan.get("overview") or "").strip()
    if len(overview) > 600:
        return None, "the overview is at most 600 characters"
    clean_steps = []
    for step in steps:
        step = step if isinstance(step, dict) else {}
        title, activity = str(step.get("title") or "").strip(), str(step.get("activity") or "").strip()
        questions = [str(q).strip() for q in step.get("questions") or [] if str(q).strip()]
        if not (title or activity or questions):
            continue                                 # an empty step the educator added and never filled in
        minutes = step.get("minutes")
        if not title or len(title) > 120 or len(activity) > 1500 or len(questions) > 6 or any(len(q) > 300 for q in questions):
            return None, "each step needs a title (up to 120 characters), an activity up to 1500 and up to 6 questions"
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= 60:
            return None, f'"{title}" needs a time of 1 to 60 minutes'
        clean_steps.append({"title": title, "minutes": minutes, "activity": activity, "questions": questions})
    clean_glossary = []
    for row in glossary:
        row = row if isinstance(row, dict) else {}
        term, meaning = str(row.get("term") or "").strip(), str(row.get("meaning") or "").strip()
        if not (term or meaning):
            continue
        if not term or not meaning or len(term) > 80 or len(meaning) > 300:
            return None, "each glossary word needs a meaning (word up to 80 characters, meaning up to 300)"
        clean_glossary.append({"term": term, "meaning": meaning})
    tips = [str(a).strip() for a in adaptations if str(a).strip()]
    if any(len(a) > 300 for a in tips):
        return None, "each tip is at most 300 characters"
    return {"overview": overview, "steps": clean_steps, "totalMinutes": sum(s["minutes"] for s in clean_steps),
            "glossary": clean_glossary, "adaptations": tips}, None


# ---- Lesson-plan library: example plans ClipSensei copies the STYLE of, and what the platform offers ----
LIBRARY_KEY = {"PK": "PLANLIB", "SK": "LIBRARY"}
MAX_EXAMPLES, MAX_EXAMPLE_CHARS, MAX_PLATFORM_CHARS = 3, 15000, 600


def get_plan_library():
    item = table(TABLE_NAME).get_item(Key=LIBRARY_KEY).get("Item") or {}
    return response(200, {"examples": item.get("examples") or [], "platformActivities": item.get("platformActivities") or "",
                          "limits": {"examples": MAX_EXAMPLES, "exampleChars": MAX_EXAMPLE_CHARS, "platformChars": MAX_PLATFORM_CHARS}})


def save_plan_library(body, user_id):
    examples, platform = body.get("examples") or [], str(body.get("platformActivities") or "").strip()
    if not isinstance(examples, list) or len(examples) > MAX_EXAMPLES:
        return response(400, {"message": f"Up to {MAX_EXAMPLES} example plans"})
    if len(platform) > MAX_PLATFORM_CHARS:
        return response(400, {"message": f"What your platform offers is at most {MAX_PLATFORM_CHARS} characters"})
    cleaned = []
    for example in examples:
        example = example if isinstance(example, dict) else {}
        title, text = str(example.get("title") or "").strip(), str(example.get("text") or "").strip()
        if not (title or text):
            continue
        if not title or len(title) > 120 or not 50 <= len(text) <= MAX_EXAMPLE_CHARS:
            return response(400, {"message": f"Each example needs a title (up to 120 characters) and the plan itself (50 to {MAX_EXAMPLE_CHARS} characters)"})
        cleaned.append({"title": title, "text": text})
    table(TABLE_NAME).put_item(Item={**LIBRARY_KEY, "examples": cleaned, "platformActivities": platform,
                                     "editedBy": user_id, "editedAt": now()})
    return response(200, {"message": "Saved - ClipSensei uses these for the next lesson plans it drafts.",
                          "examples": cleaned, "platformActivities": platform})


def save_lesson_extras(video_id, body, user_id):
    """Teacher notes and "About this film": educator-only extras, saved without touching anything else."""
    parts, values = [], {":u": user_id, ":at": now()}
    if "teacherNotes" in body:
        notes, error = clean_teacher_notes(body["teacherNotes"])
        if error:
            return response(400, {"message": error})
        parts.append("teacherNotes = :notes")
        values[":notes"] = notes
    if "about" in body:
        about = str(body["about"] or "").strip()
        if len(about) > MAX_ABOUT:
            return response(400, {"message": f"About this film is at most {MAX_ABOUT} characters"})
        parts.append("about = :about")
        values[":about"] = about
    if "lessonPlan" in body:
        plan, error = clean_lesson_plan(body["lessonPlan"])
        if error:
            return response(400, {"message": error})
        parts.append("lessonPlan = :plan")
        values[":plan"] = plan
    lesson_key = {"PK": f"VIDEO#{video_id}", "SK": "META"}
    if "Item" not in table(TABLE_NAME).get_item(Key=lesson_key):
        return response(404, {"message": "Lesson not found"})
    table(TABLE_NAME).update_item(Key=lesson_key, UpdateExpression="SET " + ", ".join(parts + ["editedBy = :u", "editedAt = :at"]),
                                  ExpressionAttributeValues=values)
    return response(200, {"message": "Saved", **{k: v for k, v in (("teacherNotes", values.get(":notes")),
                                                                    ("about", values.get(":about")),
                                                                    ("lessonPlan", values.get(":plan"))) if v is not None}})


def mark_lines_checked(video_id, lines):
    """The educator listened and the line is right (or they fixed it): take it off "Lines to check"."""
    if not isinstance(lines, list) or not 1 <= len(lines) <= 200 or not all(isinstance(i, int) and not isinstance(i, bool) and i >= 0 for i in lines):
        return response(400, {"message": "checkedLines must be a list of line numbers"})
    table(TABLE_NAME).update_item(Key={"PK": f"VIDEO#{video_id}", "SK": "META"}, UpdateExpression="ADD checkedLines :lines",
                                  ExpressionAttributeValues={":lines": set(lines)})
    return response(200, {"message": "Marked as checked", "checkedLines": sorted(lines)})


def rename_lesson(video_id, body, user_id):
    if "checkedLines" in body and len(body) == 1:
        return mark_lines_checked(video_id, body["checkedLines"])
    if "reflectionQuestions" in body and "title" not in body and "position" not in body:
        return save_reflection_questions(video_id, body["reflectionQuestions"], user_id)
    if ("teacherNotes" in body or "about" in body or "lessonPlan" in body) and "title" not in body and "position" not in body:
        return save_lesson_extras(video_id, body, user_id)
    if "position" in body:                          # place in the course curriculum: 1 = first lesson
        position = body["position"]
        if not isinstance(position, int) or isinstance(position, bool) or not 1 <= position <= 999:
            return response(400, {"message": "position must be a whole number from 1 to 999"})
        lesson_key = {"PK": f"VIDEO#{video_id}", "SK": "META"}
        if "Item" not in table(TABLE_NAME).get_item(Key=lesson_key):
            return response(404, {"message": "Lesson not found"})
        table(TABLE_NAME).update_item(Key=lesson_key, UpdateExpression="SET #p = :p",
                                      ExpressionAttributeNames={"#p": "position"},     # "position" is a reserved word
                                      ExpressionAttributeValues={":p": position})
        if "title" not in body:
            return response(200, {"message": "Moved", "position": position})
    title = str(body.get("title", "")).strip()
    if not 3 <= len(title) <= 120:
        return response(400, {"message": "title must be 3-120 characters"})
    lesson_key = {"PK": f"VIDEO#{video_id}", "SK": "META"}
    lesson = table(TABLE_NAME).get_item(Key=lesson_key).get("Item")
    if not lesson:
        return response(404, {"message": "Lesson not found"})
    old_title = lesson.get("title") or ""
    if title_key(title) != title_key(old_title):   # a real change (not just capitals): the new title must be free
        if not reserve_title(title, video_id):
            return response(409, {"code": "TITLE_TAKEN",
                                  "message": f"Another lesson is already called “{title}” - choose a different title."})
        release_title(old_title, video_id)
    table(TABLE_NAME).update_item(Key=lesson_key, UpdateExpression="SET title = :t, editedBy = :u, editedAt = :at",
                                  ExpressionAttributeValues={":t": title, ":u": user_id, ":at": now()})
    if lesson.get("topicId"):                   # the topic's lesson list keeps a copy of the title too
        table(TABLE_NAME).update_item(Key={"PK": f"TOPIC#{lesson['topicId']}", "SK": f"LESSON#{video_id}"},
                                      UpdateExpression="SET title = :t", ExpressionAttributeValues={":t": title})
    return response(200, {"message": "Renamed", "title": title})


def lesson_objectives(video_id):
    query = Key("PK").eq(f"VIDEO#{video_id}") & Key("SK").begins_with("OBJ#")
    return [i for i in table(TABLE_NAME).query(KeyConditionExpression=query)["Items"] if i["SK"].startswith("OBJ#")]


def add_objective(video_id, body, user_id):
    error = validate_edit(body)
    if error:
        return response(400, {"message": error})
    lesson_key = {"PK": f"VIDEO#{video_id}", "SK": "META"}
    lesson = table(TABLE_NAME).get_item(Key=lesson_key).get("Item")
    if not lesson or lesson.get("objectivesStatus") not in ("DRAFT_READY", "PUBLISHED"):
        return response(404, {"message": "Lesson not found or ClipSensei hasn't drafted it yet"})
    existing = lesson_objectives(video_id)
    if len(existing) >= MAX_OBJECTIVES:
        return response(409, {"message": f"A lesson can have at most {MAX_OBJECTIVES} objectives"})
    number = max([int(o["objectiveId"][3:]) for o in existing] + [0]) + 1     # obj1, obj2... never reuse an id
    objective_id = f"obj{number}"
    # On a published lesson the new objective goes live straight away, under the lesson's topic
    status = "PUBLISHED" if lesson["objectivesStatus"] == "PUBLISHED" else "DRAFT"
    extra = {"topicId": lesson["topicId"]} if status == "PUBLISHED" else {}
    key = {"PK": f"VIDEO#{video_id}", "SK": f"OBJ#{objective_id}"}
    table(TABLE_NAME).put_item(Item={**key, **extra, "objectiveId": objective_id, "objective": body["objective"].strip(),
                                     "prompts": [p.strip() for p in body["prompts"]], "timestamp": body["timestamp"],
                                     "status": status, "createdBy": user_id, "editedAt": now()},
                               ConditionExpression="attribute_not_exists(PK)")
    table(KEYS_TABLE_NAME).put_item(Item={**key, **extra, "objectiveId": objective_id, "status": status,
        "essentialPoints": [{"pointId": f"p{i}", "text": p.strip()} for i, p in enumerate(body["essentialPoints"], 1)],
        "modelAnswer": body["modelAnswer"].strip(), "hint": body["hint"].strip()})
    table(TABLE_NAME).update_item(Key=lesson_key, UpdateExpression="ADD objectiveCount :one",
                                  ExpressionAttributeValues={":one": 1})
    return response(201, {"message": "Added", "objectiveId": objective_id, "status": status})


def delete_objective(video_id, objective_id):
    lesson_key = {"PK": f"VIDEO#{video_id}", "SK": "META"}
    lesson = table(TABLE_NAME).get_item(Key=lesson_key).get("Item")
    if not lesson:
        return response(404, {"message": "Lesson not found"})
    if lesson.get("objectivesStatus") != "DRAFT_READY":
        # Learners may already have reviews scheduled for a published objective: edit it instead
        return response(409, {"message": "Only draft objectives can be removed - edit a published one instead"})
    existing = [o["objectiveId"] for o in lesson_objectives(video_id)]
    if objective_id not in existing:
        return response(404, {"message": "Objective not found"})
    if len(existing) == 1:
        return response(409, {"message": "A lesson needs at least one objective"})
    key = {"PK": f"VIDEO#{video_id}", "SK": f"OBJ#{objective_id}"}
    table(TABLE_NAME).delete_item(Key=key)
    table(KEYS_TABLE_NAME).delete_item(Key=key)
    table(TABLE_NAME).update_item(Key=lesson_key, UpdateExpression="ADD objectiveCount :minus",
                                  ExpressionAttributeValues={":minus": -1})
    return response(200, {"message": "Removed", "objectiveId": objective_id})


def publish(video_id, body, user_id):
    topic = str(body.get("topic", "")).strip()
    if not 2 <= len(topic) <= 60 or not slug(topic):
        return response(400, {"message": "topic must be 2-60 characters, e.g. 'CloudFront & S3'"})
    lesson_key = {"PK": f"VIDEO#{video_id}", "SK": "META"}
    lesson = table(TABLE_NAME).get_item(Key=lesson_key).get("Item")
    if not lesson:
        return response(404, {"message": "Lesson not found"})
    if lesson.get("processingStatus") != "READY" or lesson.get("objectivesStatus") != "DRAFT_READY":
        return response(409, {"message": "Only a READY lesson with draft objectives can be published"})
    # The safety check flags, a person decides: a FLAGGED lesson needs the educator to confirm they watched it
    flagged = lesson.get("moderationStatus") == "FLAGGED"
    if flagged and body.get("confirmSafetyReview") is not True:
        return response(409, {"message": "The safety check flagged this lesson. Watch the flagged moments, then confirm it is suitable.",
                              "code": "SAFETY_REVIEW_REQUIRED"})

    topic_id, published_at = slug(topic), now()
    objectives = [i for i in table(TABLE_NAME).query(KeyConditionExpression=Key("PK").eq(f"VIDEO#{video_id}") & Key("SK").begins_with("OBJ#"))["Items"]
                  if i["SK"].startswith("OBJ#")]
    if not objectives:                          # e.g. ClipSensei couldn't use the transcript: a person must write one
        return response(409, {"message": "Add at least one objective before publishing - learners need something to practise.",
                              "code": "NO_OBJECTIVES"})
    for obj in objectives:                      # objectives first...
        for name in (TABLE_NAME, KEYS_TABLE_NAME):
            table(name).update_item(Key={"PK": obj["PK"], "SK": obj["SK"]}, UpdateExpression="SET #s = :p, topicId = :t",
                                    ExpressionAttributeNames={"#s": "status"},
                                    ExpressionAttributeValues={":p": "PUBLISHED", ":t": topic_id})
    table(TABLE_NAME).put_item(Item={"PK": f"TOPIC#{topic_id}", "SK": "META", "topicId": topic_id, "name": topic})
    table(TABLE_NAME).put_item(Item={"PK": f"TOPIC#{topic_id}", "SK": f"LESSON#{video_id}",
                                     "videoId": video_id, "title": lesson.get("title"), "publishedAt": published_at})
    # ...the lesson last: this single conditional write is what makes it visible (DRAFTS -> CATALOGUE)
    table(TABLE_NAME).update_item(
        Key=lesson_key,
        UpdateExpression=("SET objectivesStatus = :pub, topicId = :t, topicName = :tn, publishedBy = :u, "
                          "publishedAt = :at, GSI1PK = :cat, GSI1SK = :sk"
                          + (", safetyReviewedBy = :u, safetyReviewedAt = :at" if flagged else "")),   # who overrode the flag, and when
        ConditionExpression="objectivesStatus = :draft",
        ExpressionAttributeValues={":pub": "PUBLISHED", ":t": topic_id, ":tn": topic, ":u": user_id, ":at": published_at,
                                   ":cat": "CATALOGUE", ":sk": f"{published_at}#{video_id}", ":draft": "DRAFT_READY"})
    announce("LessonPublished", {"videoId": video_id, "title": lesson.get("title"), "topicName": topic,
                                 "creatorSub": lesson.get("creatorSub"), "educatorSub": user_id})
    return response(200, {"message": "Published", "videoId": video_id, "topicId": topic_id})


def unpublish(video_id, user_id):
    """Move a published lesson back to draft, so it can be redrafted - ONLY while no learner has practised it
    (their review schedules point at these exact objectives). It leaves the catalogue at once."""
    lesson_key = {"PK": f"VIDEO#{video_id}", "SK": "META"}
    lesson = table(TABLE_NAME).get_item(Key=lesson_key).get("Item")
    if not lesson:
        return response(404, {"message": "Lesson not found"})
    if lesson.get("objectivesStatus") != "PUBLISHED":
        return response(409, {"message": "Only a published lesson can be moved back to draft"})
    practised = table(TABLE_NAME).query(KeyConditionExpression=Key("PK").eq(f"VIDEO#{video_id}") & Key("SK").begins_with("LEARNER#"),
                                        Limit=1)["Items"]
    if [i for i in practised if i["SK"].startswith("LEARNER#")]:
        return response(409, {"code": "LEARNERS_STARTED",
                              "message": "Learners have already practised this lesson, so its questions can't be redrafted. Edit them instead."})
    try:
        # The lesson first: this single conditional write takes it out of the catalogue (CATALOGUE -> DRAFTS)
        table(TABLE_NAME).update_item(
            Key=lesson_key,
            UpdateExpression=("SET objectivesStatus = :draft, GSI1PK = :drafts, GSI1SK = :sk, previousTopic = :topic, "
                              "unpublishedBy = :u, unpublishedAt = :at REMOVE topicId, topicName, publishedAt, publishedBy"),
            ConditionExpression="objectivesStatus = :pub",
            ExpressionAttributeValues={":draft": "DRAFT_READY", ":drafts": "DRAFTS", ":pub": "PUBLISHED",
                                       ":sk": f"{lesson.get('createdAt', '')}#{video_id}", ":topic": lesson.get("topicName") or "",
                                       ":u": user_id, ":at": now()})
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return response(409, {"message": "Someone changed this lesson at the same moment - reload and try again."})
    for obj in lesson_objectives(video_id):          # ...then its objectives and answer keys go back to draft
        for name in (TABLE_NAME, KEYS_TABLE_NAME):
            table(name).update_item(Key={"PK": obj["PK"], "SK": obj["SK"]}, UpdateExpression="SET #s = :d REMOVE topicId",
                                    ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":d": "DRAFT"})
    if lesson.get("topicId"):                       # ...and it leaves its course's lesson list
        table(TABLE_NAME).delete_item(Key={"PK": f"TOPIC#{lesson['topicId']}", "SK": f"LESSON#{video_id}"})
    return response(200, {"message": "Back in draft - you can redraft it, then publish again.", "videoId": video_id})


def reject(video_id, body, user_id):
    """Business rule: only a draft can be rejected, and the creator must be told why."""
    reason = str(body.get("reason", "")).strip()
    if not 5 <= len(reason) <= 500:
        return response(400, {"message": "Give the creator a reason (5-500 characters)"})
    lesson_key = {"PK": f"VIDEO#{video_id}", "SK": "META"}
    lesson = table(TABLE_NAME).get_item(Key=lesson_key).get("Item")
    if not lesson:
        return response(404, {"message": "Lesson not found"})
    try:
        # Leaves the DRAFTS queue (REMOVE the sparse GSI1 keys) - only if it is still a draft
        table(TABLE_NAME).update_item(
            Key=lesson_key,
            UpdateExpression="SET objectivesStatus = :rej, rejectionReason = :r, rejectedBy = :u, rejectedAt = :at REMOVE GSI1PK, GSI1SK",
            ConditionExpression="objectivesStatus = :draft",
            ExpressionAttributeValues={":rej": "REJECTED", ":r": reason, ":u": user_id, ":at": now(), ":draft": "DRAFT_READY"})
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return response(409, {"message": "Only a draft waiting for review can be rejected"})
    release_title(lesson.get("title"), video_id)   # the creator may upload a fixed version with the same title
    announce("LessonRejected", {"videoId": video_id, "title": lesson.get("title"), "reason": reason,
                                "creatorSub": lesson.get("creatorSub"), "educatorSub": user_id})
    return response(200, {"message": "Rejected", "videoId": video_id})


# ---------------------------------------------------------------------------
# Custom vocabulary for Amazon Transcribe: words it would otherwise mishear
# (partería, Tomaseca, Buenaventura...). One list per StreamDojo language; each list becomes one
# Transcribe vocabulary per regional variant, because Transcribe needs a language code per vocabulary.
# ---------------------------------------------------------------------------
VOCAB_DIALECTS = {"en": ["en-GB", "en-US"], "es": ["es-ES", "es-US"], "fr": ["fr-FR"], "it": ["it-IT"], "el": ["el-GR"],
                  "gl": ["gl-ES"]}
MAX_TERMS = 300
# Letters in any alphabet (no digits), joined by hyphens, apostrophes or full stops: "Buenaventura",
# "los-de-allá", "O'Neill", "A.W.S." - characters Transcribe rejects would fail the whole vocabulary
TERM = re.compile(r"^[^\W\d_]+(?:[-'.][^\W\d_]+)*\.?$")


def vocabulary_name(dialect):
    return f"streamdojo-{os.environ.get('ENVIRONMENT', 'dev')}-{dialect}"


def clean_terms(raw):
    """Return (terms, error). Spaces become hyphens (Transcribe's way of writing a phrase)."""
    if not isinstance(raw, list) or len(raw) > MAX_TERMS:
        return None, f"terms must be a list of up to {MAX_TERMS} words or phrases"
    terms, seen = [], set()
    for item in raw:
        term = re.sub(r"\s+", "-", str(item).strip())
        if not term:
            continue
        if len(term) > 256 or not TERM.match(term):
            return None, f"“{item}” can only contain letters, spaces, hyphens, apostrophes and full stops (spell numbers out)"
        if term.lower() not in seen:
            seen.add(term.lower())
            terms.append(term)
    return terms, None


MAX_CORRECTIONS = 200


def clean_corrections(raw):
    """Return (corrections, error). Each is {"from": what Transcribe writes, "to": what it should say},
    applied by PrepareTranscript to the subtitles after Transcribe - guaranteed, unlike a vocabulary hint."""
    if raw is None:
        return [], None
    if not isinstance(raw, list) or len(raw) > MAX_CORRECTIONS:
        return None, f"corrections must be a list of up to {MAX_CORRECTIONS} fixes"
    fixes, seen = [], set()
    for item in raw:
        wrong = " ".join(str((item or {}).get("from", "")).split()) if isinstance(item, dict) else ""
        right = " ".join(str((item or {}).get("to", "")).split()) if isinstance(item, dict) else ""
        if not wrong and not right:
            continue
        if not 2 <= len(wrong) <= 100 or not 1 <= len(right) <= 100 or "-->" in wrong + right \
                or not any(ch.isalpha() for ch in wrong):
            return None, f"Each fix needs a wrong phrase and the right one, e.g. toma seca => Tomaseca (got “{wrong} => {right}”)"
        if wrong.lower() not in seen:
            seen.add(wrong.lower())
            fixes.append({"from": wrong, "to": right})
    return fixes, None


MAX_KEEP = 200


def clean_keep(raw):
    """Names and places Amazon Translate must leave exactly as they are (e.g. Tomaseca, Buenaventura)."""
    if raw is None:
        return [], None
    if not isinstance(raw, list) or len(raw) > MAX_KEEP:
        return None, f"never-translate must be a list of up to {MAX_KEEP} names"
    names, seen = [], set()
    for item in raw:
        name = " ".join(str(item).split())
        if not name:
            continue
        if len(name) > 100 or "<" in name or ">" in name or not any(ch.isalpha() for ch in name):
            return None, f"“{name}” isn't a name that can be kept untranslated"
        if name.lower() not in seen:
            seen.add(name.lower())
            names.append(name)
    return names, None


def vocabulary_state(dialect):
    try:
        found = client("transcribe").get_vocabulary(VocabularyName=vocabulary_name(dialect))
        return {"dialect": dialect, "state": found["VocabularyState"], "reason": found.get("FailureReason")}
    except Exception:                                # noqa: BLE001 - NotFound: never saved for this language
        return {"dialect": dialect, "state": "NONE", "reason": None}


def get_vocabulary():
    saved = {item["SK"].split("#", 1)[1]: item for item in
             table(TABLE_NAME).query(KeyConditionExpression=Key("PK").eq("VOCAB"))["Items"] if item["SK"].startswith("LANG#")}
    languages = [{"lang": lang, "label": LANGUAGE_NAMES.get(lang, lang),
                  "terms": [t.replace("-", " ") for t in saved.get(lang, {}).get("terms", [])],
                  "corrections": saved.get(lang, {}).get("corrections", []),
                  "keep": saved.get(lang, {}).get("keep", []),
                  "updatedAt": saved.get(lang, {}).get("updatedAt"),
                  "vocabularies": [vocabulary_state(d) for d in dialects]}
                 for lang, dialects in VOCAB_DIALECTS.items()]
    return response(200, {"languages": languages})


def save_vocabulary(lang, body, user_id):
    if lang not in VOCAB_DIALECTS:
        return response(400, {"message": "language must be one of " + ", ".join(VOCAB_DIALECTS)})
    key = {"PK": "VOCAB", "SK": f"LANG#{lang}"}
    previous = table(TABLE_NAME).get_item(Key=key).get("Item") or {}
    # A list that isn't in the request is KEPT as it is - so an older page (or a script) that only
    # sends some of the lists can never wipe the others by accident. Send [] to clear one on purpose.
    terms, error = clean_terms(body["terms"]) if "terms" in body else (list(previous.get("terms", [])), None)
    if error:
        return response(400, {"message": error})
    corrections, error = (clean_corrections(body["corrections"]) if "corrections" in body
                          else (list(previous.get("corrections", [])), None))
    if error:
        return response(400, {"message": error})
    keep, error = clean_keep(body["keep"]) if "keep" in body else (list(previous.get("keep", [])), None)
    if error:
        return response(400, {"message": error})
    words_changed = terms != previous.get("terms", [])
    transcribe = client("transcribe")
    for dialect in (VOCAB_DIALECTS[lang] if words_changed else []):   # only corrections changed: Transcribe untouched
        name, state = vocabulary_name(dialect), vocabulary_state(dialect)["state"]
        if not terms:                                # an empty list removes the vocabulary
            if state != "NONE":
                transcribe.delete_vocabulary(VocabularyName=name)
            continue
        if state == "PENDING":
            return response(409, {"message": "The last change is still being applied - try again in a few minutes."})
        call = transcribe.create_vocabulary if state == "NONE" else transcribe.update_vocabulary
        call(VocabularyName=name, LanguageCode=dialect, Phrases=terms)
    if terms or corrections or keep:
        table(TABLE_NAME).put_item(Item={**key, "terms": terms, "corrections": corrections, "keep": keep,
                                         "updatedBy": user_id, "updatedAt": now()})
    else:
        table(TABLE_NAME).delete_item(Key=key)
    message = ("Saved - Transcribe takes a few minutes to get the words ready." if words_changed
               else "Saved - corrections and never-translate names apply to the next upload.")
    return response(200, {"message": message, "lang": lang, "terms": [t.replace("-", " ") for t in terms],
                          "corrections": corrections, "keep": keep})


# ---------------------------------------------------------------------------
# Editable subtitles: an educator fixes lines Transcribe got wrong. Editing the ORIGINAL language rebuilds
# the 4 translations from the corrected text. Every save is a new version (subtitles.es.v2.vtt...) so no
# cache can serve an old line, and earlier versions stay as a history.
# ---------------------------------------------------------------------------
MAX_CUE_CHARS = 500


def subtitle_path(video_id, lang, version=None):
    name = f"subtitles.{lang}.vtt" if not version else f"subtitles.{lang}.v{int(version)}.vtt"
    return f"processed/{video_id}/transcript/{name}"


def parse_vtt(text):
    """-> (blocks, cue positions). blocks are the file's blank-line-separated parts; cue positions point at
    the ones with a timing line, in order - cue 0 is the first spoken line."""
    blocks = text.replace("\r\n", "\n").strip().split("\n\n")
    return blocks, [i for i, block in enumerate(blocks) if "-->" in block]


def cue_text(block):
    lines = block.split("\n")
    timing = next(i for i, line in enumerate(lines) if "-->" in line)
    return "\n".join(lines[timing + 1:])


def with_text(block, text):
    lines = block.split("\n")
    timing = next(i for i, line in enumerate(lines) if "-->" in line)
    return "\n".join(lines[: timing + 1] + [text])


def clean_cue(text):
    """One or two lines, never a blank line (that would end the cue) and never a timing arrow."""
    lines = [" ".join(line.split()) for line in str(text).replace("\r", "").split("\n")]
    return "\n".join(line for line in lines if line)


def mmss_from_timing(block):
    start = block.split("\n")[next(i for i, l in enumerate(block.split("\n")) if "-->" in l)].split("-->")[0].strip()
    parts = start.split(":")
    seconds = float(parts[-1]) + 60 * int(parts[-2]) + (3600 * int(parts[-3]) if len(parts) == 3 else 0)
    return f"{int(seconds) // 60:02d}:{int(seconds) % 60:02d}"


def media_put(key, body, content_type):
    client("s3").put_object(Bucket=MEDIA_BUCKET, Key=key, Body=body.encode("utf-8"), ContentType=content_type,
                            CacheControl="no-cache")


def save_subtitles(video_id, lang, body, user_id):
    lesson_key = {"PK": f"VIDEO#{video_id}", "SK": "META"}
    lesson = table(TABLE_NAME).get_item(Key=lesson_key).get("Item")
    if not lesson:
        return response(404, {"message": "Lesson not found"})
    languages = set(lesson.get("subtitleLanguages") or set())
    if lang not in languages:
        return response(404, {"message": "This lesson has no subtitles in that language yet"})
    version = int(lesson.get("subtitleVersion") or 0)
    if body.get("version") != version:
        return response(409, {"code": "SUBTITLES_CHANGED",
                              "message": "Someone saved subtitle changes after you opened this page - reload and try again."})
    edits = body.get("cues")
    if not isinstance(edits, list) or not 1 <= len(edits) <= 2000:
        return response(400, {"message": "cues must be a list of the lines you changed"})

    current = client("s3").get_object(Bucket=MEDIA_BUCKET, Key=subtitle_path(video_id, lang, version))["Body"].read().decode("utf-8")
    blocks, cues = parse_vtt(current)
    for edit in edits:
        index = edit.get("index") if isinstance(edit, dict) else None
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(cues):
            return response(400, {"message": f"line {index} doesn't exist in these subtitles"})
        text = clean_cue(edit.get("text", ""))
        if not text or len(text) > MAX_CUE_CHARS or "-->" in text:
            return response(400, {"message": f"line {index + 1} must be 1-{MAX_CUE_CHARS} characters"})
        blocks[cues[index]] = with_text(blocks[cues[index]], text)
    edited = "\n\n".join(blocks) + "\n"

    new_version = version + 1
    source = lesson.get("sourceLanguage") or "en"
    if lang == source:                              # fixed lines come off "Lines to check"
        table(TABLE_NAME).update_item(Key=lesson_key, UpdateExpression="ADD checkedLines :lines",
                                      ExpressionAttributeValues={":lines": {edit["index"] for edit in edits}})
    media_put(subtitle_path(video_id, lang, new_version), edited, "text/vtt")
    # Every other language moves to the new version too: copied now (so nothing goes missing), and - if the
    # ORIGINAL was edited - re-translated from the corrected text in the background
    retranslating = []
    for other in sorted(languages - {lang}):
        copy = client("s3").get_object(Bucket=MEDIA_BUCKET, Key=subtitle_path(video_id, other, version))["Body"].read().decode("utf-8")
        media_put(subtitle_path(video_id, other, new_version), copy, "text/vtt")
        if lang == source:
            client("lambda").invoke(FunctionName=TRANSLATE_FUNCTION, InvocationType="Event",
                                    Payload=json.dumps({"videoId": video_id, "lang": other, "sourceLang": source,
                                                        "version": new_version}).encode())
            retranslating.append(other)
    if lang == source and lesson.get("transcriptPath"):
        # ClipSensei's transcript follows the corrected original, so a re-draft (step 5) uses the right words
        _, new_cues = parse_vtt(edited)
        new_blocks = edited.strip().split("\n\n")
        segments = [{"start": mmss_from_timing(new_blocks[i]), "text": " ".join(cue_text(new_blocks[i]).split())} for i in new_cues]
        media_put(lesson["transcriptPath"], json.dumps({"text": " ".join(s["text"] for s in segments), "segments": segments,
                                                        "language": source, "editedBy": user_id}), "application/json")
    try:
        table(TABLE_NAME).update_item(
            Key=lesson_key,
            UpdateExpression="SET subtitleVersion = :new, subtitlesEditedAt = :at, subtitlesEditedBy = :u",
            ConditionExpression="attribute_not_exists(subtitleVersion) OR subtitleVersion = :old",
            ExpressionAttributeValues={":new": new_version, ":old": version, ":at": now(), ":u": user_id})
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return response(409, {"code": "SUBTITLES_CHANGED",
                              "message": "Someone saved subtitle changes at the same moment - reload and try again."})
    return response(200, {"message": "Saved." + (" The other languages are being re-translated - about a minute."
                                                  if retranslating else ""),
                          "version": new_version, "edited": len(edits), "retranslating": retranslating})


# ---------------------------------------------------------------------------
# Re-process a lesson that isn't published yet: redraft ClipSensei's questions from the (edited)
# transcript, or re-transcribe with today's vocabulary, corrections and never-translate names first.
# Runs the same pipeline as an upload, entering past the transcode; the safety check result is kept.
# ---------------------------------------------------------------------------
def reprocess(video_id, body, user_id):
    mode = body.get("mode")
    if mode not in ("draft", "captions"):
        return response(400, {"message": "mode must be 'draft' (redraft the questions) or 'captions' (re-transcribe, then redraft)"})
    lesson_key = {"PK": f"VIDEO#{video_id}", "SK": "META"}
    lesson = table(TABLE_NAME).get_item(Key=lesson_key).get("Item")
    if not lesson:
        return response(404, {"message": "Lesson not found"})
    if lesson.get("objectivesStatus") == "PUBLISHED":
        return response(409, {"message": "This lesson is published - learners' reviews depend on its questions. Edit them instead."})
    if lesson.get("processingStatus") != "READY" or lesson.get("deletedAt"):
        return response(409, {"message": "The video itself isn't ready, so it can't be re-processed. Upload it again."})
    if mode == "draft" and (lesson.get("captionStatus") not in ("READY", "PARTIAL") or not lesson.get("transcriptPath")):
        return response(409, {"message": "There's no transcript to redraft from yet - re-transcribe instead."})
    spoken = str(body.get("spokenLanguage") or "").strip()          # re-transcribe: "" = detect automatically
    if spoken and not re.match(r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$", spoken):
        return response(400, {"message": "spokenLanguage must be a language code such as gl"})
    started = datetime.now(timezone.utc)
    cutoff = (started.timestamp() - REPROCESS_MINUTES * 60)
    stamp = started.strftime("%Y%m%d%H%M%S")
    try:
        # One re-process at a time per lesson (a stuck one can be retried after REPROCESS_MINUTES)
        table(TABLE_NAME).update_item(
            Key=lesson_key,
            UpdateExpression=("SET reprocessStartedAt = :ts, reprocessMode = :m, reprocessBy = :u"
                              + ("" if mode != "captions" else (", spokenLanguage = :spoken" if spoken else " REMOVE spokenLanguage"))),
            ConditionExpression="attribute_not_exists(reprocessStartedAt) OR reprocessStartedAt < :cutoff",
            ExpressionAttributeValues={":ts": int(started.timestamp()), ":cutoff": int(cutoff), ":m": mode, ":u": user_id,
                                       **({":spoken": spoken} if mode == "captions" and spoken else {})})
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return response(409, {"message": "This lesson is already being re-processed - give it a few minutes."})
    run = {"videoId": video_id, "reprocess": mode}
    if mode == "captions":
        run["jobName"] = f"streamdojo-{video_id}-r{stamp}"                       # Transcribe job names must be unique
        run["subtitleVersion"] = int(lesson.get("subtitleVersion") or 0) + 1    # new files: no cache serves old lines
    client("stepfunctions").start_execution(stateMachineArn=PIPELINE_ARN, name=f"reprocess-{video_id[:8]}-{stamp}",
                                            input=json.dumps(run))
    return response(202, {"message": ("Re-transcribing, then ClipSensei redrafts - about 5 minutes." if mode == "captions"
                                      else "ClipSensei is redrafting - about a minute."), "mode": mode})


# Step 11: one "instructor" role makes, reviews and teaches. The old creators/educators groups still count,
# so existing accounts keep working; new instructors go in the "instructors" group.
INSTRUCTOR_GROUPS = {"instructors", "educators", "creators"}


def handler(event, context):
    user_id, groups = caller(event)
    if not groups & INSTRUCTOR_GROUPS:
        return response(403, {"message": "Only instructors can review and publish lessons"})
    route, params = f"{event['httpMethod']} {event['resource']}", event.get("pathParameters") or {}
    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return response(400, {"message": "Body must be valid JSON"})

    if route == "POST /lessons/{videoId}/unpublish":
        return unpublish(params["videoId"], user_id)
    if route == "POST /lessons/{videoId}/reprocess":
        return reprocess(params["videoId"], body, user_id)
    if route == "PUT /lessons/{videoId}/subtitles/{lang}":
        return save_subtitles(params["videoId"], params["lang"], body, user_id)
    if route == "GET /plan-library":
        return get_plan_library()
    if route == "PUT /plan-library":
        return save_plan_library(body, user_id)
    if route == "GET /vocabulary":
        return get_vocabulary()
    if route == "PUT /vocabulary/{lang}":
        return save_vocabulary(params["lang"], body, user_id)
    if route == "GET /lessons":
        return list_drafts()
    if route == "GET /lessons/{videoId}/objectives":
        return get_objectives(params["videoId"])
    if route == "PUT /lessons/{videoId}/objectives/{objectiveId}":
        return update_objective(params["videoId"], params["objectiveId"], body, user_id)
    if route == "PUT /lessons/{videoId}":
        return rename_lesson(params["videoId"], body, user_id)
    if route == "POST /lessons/{videoId}/objectives":
        return add_objective(params["videoId"], body, user_id)
    if route == "DELETE /lessons/{videoId}/objectives/{objectiveId}":
        return delete_objective(params["videoId"], params["objectiveId"])
    if route == "POST /lessons/{videoId}/reject":
        return reject(params["videoId"], body, user_id)
    if route == "POST /lessons/{videoId}/publish":
        return publish(params["videoId"], body, user_id)
    return response(404, {"message": "Unknown route"})
