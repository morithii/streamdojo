"""StartTranscription - starts the Amazon Transcribe job for one lesson.

Transcribe detects the spoken language itself (one of StreamDojo's 5 languages, in 7 regional
variants) and writes WebVTT subtitles. If educators have saved a custom vocabulary for a language
(names like "partería" or "Tomaseca" that Transcribe would otherwise mishear), it is attached -
but ONLY if that vocabulary is READY. A vocabulary that is still being built, or that failed,
is skipped, so it can never stop a video getting subtitles.
"""
import json
import os

import boto3

MEDIA_BUCKET = os.environ.get("MEDIA_BUCKET", "")
TABLE_NAME = os.environ.get("TABLE_NAME", "")
ENVIRONMENT = os.environ.get("ENVIRONMENT", "dev")
# The 5 StreamDojo languages, plus Galician: Lyfta films from Galicia are spoken in it, and without the
# option Transcribe forces Galician into Spanish ("ninhos" -> "niños", "ovos" -> "osos")
LANGUAGE_OPTIONS = ["en-GB", "en-US", "es-ES", "es-US", "fr-FR", "it-IT", "el-GR", "gl-ES"]

_clients = {}


def transcribe():
    if "transcribe" not in _clients:
        _clients["transcribe"] = boto3.client("transcribe")
    return _clients["transcribe"]


def vocabulary_name(dialect):
    """es-ES -> streamdojo-dev-es-ES (the educator API creates them with the same names)."""
    return f"streamdojo-{ENVIRONMENT}-{dialect}"


def ready_vocabularies():
    """{"es-ES": {"VocabularyName": ...}, ...} for every vocabulary that exists and is READY."""
    settings = {}
    for dialect in LANGUAGE_OPTIONS:
        name = vocabulary_name(dialect)
        try:
            if transcribe().get_vocabulary(VocabularyName=name)["VocabularyState"] == "READY":
                settings[dialect] = {"VocabularyName": name}
        except Exception:                        # noqa: BLE001 - not created yet (or no access): just skip it
            continue
    return settings


def job_request(video_id, vocabularies, job_name=None):
    request = {
        "TranscriptionJobName": job_name or f"streamdojo-{video_id}",   # a re-process needs a new, unique name
        "IdentifyLanguage": True,
        "LanguageOptions": LANGUAGE_OPTIONS,
        "Media": {"MediaFileUri": f"s3://{MEDIA_BUCKET}/processed/{video_id}/audio.m4a"},
        "OutputBucketName": MEDIA_BUCKET,
        "OutputKey": f"processed/{video_id}/transcript/",
        "Subtitles": {"Formats": ["vtt"], "OutputStartIndex": 1},
    }
    if vocabularies:                             # only send it when there is something to send
        request["LanguageIdSettings"] = vocabularies
    return request


def imported_subtitles(video_id):
    """The languages of subtitle files the creator uploaded (empty if none) - then there's nothing to transcribe."""
    if "table" not in _clients:
        _clients["table"] = boto3.resource("dynamodb").Table(TABLE_NAME)
    item = _clients["table"].get_item(Key={"PK": f"VIDEO#{video_id}", "SK": "META"}).get("Item") or {}
    return list(item.get("importedSubtitles") or [])


def handler(event, context):
    """Called with the whole workflow state; a re-process adds its own jobName."""
    video_id = event["videoId"]
    imported = imported_subtitles(video_id)
    if imported:                                 # the creator's own subtitles: nothing is misheard, nothing to wait for
        print(json.dumps({"message": "using imported subtitles", "videoId": video_id, "languages": imported}))
        return {"videoId": video_id, "jobName": "", "imported": True, "vocabularies": []}
    vocabularies = ready_vocabularies()
    request = job_request(video_id, vocabularies, event.get("jobName"))
    transcribe().start_transcription_job(**request)
    print(json.dumps({"message": "transcription started", "videoId": video_id, "job": request["TranscriptionJobName"],
                      "vocabularies": sorted(vocabularies)}))
    return {"videoId": video_id, "jobName": request["TranscriptionJobName"], "imported": False,
            "vocabularies": sorted(vocabularies)}
