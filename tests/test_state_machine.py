"""Checks on the ProcessVideo workflow definition (no AWS calls)."""
import json
from pathlib import Path

ASL = json.loads((Path(__file__).resolve().parent.parent / "statemachine" / "process_video.asl.json").read_text())
STATES = ASL["States"]


def test_starts_by_parsing_the_upload_event():
    # an upload event (no "reprocess" field) goes straight to the original first step
    assert ASL["StartAt"] == "IsReprocess"
    assert STATES["IsReprocess"]["Default"] == "ParseUploadEvent"
    assert STATES["ParseUploadEvent"]["Next"] == "MarkProcessing"


def test_a_reprocess_enters_past_the_transcode_and_keeps_the_safety_check():
    route = {c["StringEquals"]: c["Next"] for c in STATES["ReprocessRoute"]["Choices"]}
    assert route == {"draft": "MarkDrafting", "captions": "ResetCaptions"}
    assert STATES["ResetCaptions"]["Next"] == "StartTranscription"
    assert "REMOVE subtitleLanguages" in STATES["ResetCaptions"]["Parameters"]["UpdateExpression"]
    # Rekognition isn't re-run or overwritten: a re-process skips straight to drafting
    first = STATES["WasSafetyCheckStarted"]["Choices"][0]
    assert first == {"Variable": "$.reprocess", "IsPresent": True, "Next": "MarkDrafting"}
    # every choice target exists
    for name, state in STATES.items():
        for target in [c["Next"] for c in state.get("Choices", [])] + [state.get("Default")]:
            assert target is None or target in STATES, f"{name} -> {target}"


def test_the_transcribe_job_name_and_subtitle_version_travel_through_the_workflow():
    assert STATES["StartTranscription"]["ResultPath"] == "$.transcribe"
    assert STATES["CheckTranscription"]["Parameters"]["TranscriptionJobName.$"] == "$.transcribe.jobName"
    assert STATES["PrepareTranscript"]["Parameters"]["Payload.$"] == "$"
    assert STATES["TranslateAll"]["ItemSelector"]["version.$"] == "$.transcript.version"


def test_duplicate_events_stop_quietly():
    mark = STATES["MarkProcessing"]["Parameters"]
    assert mark["ConditionExpression"] == "processingStatus = :uploading"
    first_catch = STATES["MarkProcessing"]["Catch"][0]
    assert first_catch["ErrorEquals"] == ["DynamoDB.ConditionalCheckFailedException"]
    assert STATES[first_catch["Next"]]["Type"] == "Succeed"


def test_every_working_step_routes_failures_to_mark_failed():
    for name in ("MarkProcessing", "Transcode", "MarkReady"):
        targets = [c["Next"] for c in STATES[name]["Catch"]]
        assert "MarkFailed" in targets, name
    assert STATES["MarkFailed"]["Next"] == "ProcessingFailed"


def test_transcode_waits_for_mediaconvert_and_makes_three_renditions():
    transcode = STATES["Transcode"]
    assert transcode["Resource"].endswith("mediaconvert:createJob.sync")
    hls = transcode["Parameters"]["Settings"]["OutputGroups"][0]
    assert [o["NameModifier"] for o in hls["Outputs"]] == ["_360p", "_720p", "_1080p"]


def test_every_state_link_points_to_a_real_state():
    for name, state in STATES.items():
        for target in [state.get("Next")] + [c["Next"] for c in state.get("Catch", [])]:
            assert target is None or target in STATES, f"{name} -> {target}"



def test_caption_failures_never_mark_the_video_failed():
    # The video is already READY to stream; a captions problem only affects captionStatus
    for name in ("StartTranscription", "CheckTranscription", "PrepareTranscript"):
        targets = [c["Next"] for c in STATES[name]["Catch"]]
        assert targets == ["MarkCaptionsFailed"], name
    assert STATES["MarkReady"]["Next"] == "StartTranscription"


def test_translates_four_languages_in_parallel():
    translate = STATES["TranslateAll"]
    assert translate["Type"] == "Map" and translate["MaxConcurrency"] == 5   # 5 targets for a Galician film
    # the four languages come from PrepareTranscript: every StreamDojo language except the spoken one
    assert translate["ItemsPath"] == "$.transcript.languages"
    assert translate["ItemSelector"]["sourceLang.$"] == "$.transcript.sourceLang"
    assert "SetLanguages" not in STATES


def test_transcription_is_started_by_a_lambda_that_can_attach_vocabularies():
    # The job's settings (language detection, READY custom vocabularies) are built in
    # src/start_transcription - see tests/test_custom_vocabulary.py
    start = STATES["StartTranscription"]
    assert start["Resource"] == "arn:aws:states:::lambda:invoke"
    assert start["Parameters"]["FunctionName"] == "${StartTranscriptionFunctionArn}"
    assert start["Next"] == "IsImported"
    imported = STATES["IsImported"]
    assert imported["Choices"][0] == {"Variable": "$.transcribe.imported", "BooleanEquals": True, "Next": "PrepareTranscript"}
    assert imported["Default"] == "WaitForTranscription"
    prep = STATES["PrepareTranscript"]
    assert prep["ResultPath"] == "$.transcript"
    assert prep["ResultSelector"] == {"sourceLang.$": "$.Payload.sourceLang", "languages.$": "$.Payload.targets",
                                      "version.$": "$.Payload.version"}



def test_clipsensei_runs_after_captions_and_the_safety_check_and_its_failure_is_contained():
    assert STATES["MarkCaptionsReady"]["Next"] == "WasSafetyCheckStarted"     # captions -> collect safety check
    assert STATES["MarkCaptionsPartial"]["Next"] == "WasSafetyCheckStarted"
    assert STATES["RecordSafetyCheck"]["Next"] == "MarkDrafting"               # -> marker -> ClipSensei drafts
    assert STATES["MarkDrafting"]["Next"] == "GenerateObjectives"
    assert [c["Next"] for c in STATES["GenerateObjectives"]["Catch"]] == ["MarkObjectivesFailed"]
    assert STATES["MarkObjectivesFailed"]["Next"] == "Done"


def test_thumbnail_is_taken_five_seconds_in_not_the_black_first_frame():
    text = json.dumps(ASL)
    assert '"MaxCaptures": 2' in text and '"FramerateDenominator": 5' in text   # frames at 0s and 5s
    assert "thumb.0000001.jpg" in text and "thumb.0000000.jpg" not in text      # use the 5s one


def test_safety_check_starts_early_and_runs_alongside_transcoding():
    assert STATES["MarkProcessing"]["Next"] == "StartSafetyCheck"
    start = STATES["StartSafetyCheck"]
    assert start["Resource"].endswith("rekognition:startContentModeration")
    assert start["Parameters"]["Video"]["S3Object"] == {"Bucket.$": "$.bucket", "Name.$": "$.key"}   # the original upload
    assert start["Parameters"]["ClientRequestToken.$"] == "$.videoId"                               # a retry never starts a 2nd job
    assert start["Next"] == "Transcode"                                     # doesn't wait: it runs in parallel


def test_safety_check_can_never_stop_the_lesson():
    # couldn't start (e.g. not MP4/MOV H.264) -> still transcode, record UNCHECKED later
    assert STATES["StartSafetyCheck"]["Catch"][0]["Next"] == "SafetyCheckNotStarted"
    assert STATES["SafetyCheckNotStarted"]["Next"] == "Transcode"
    assert STATES["WasSafetyCheckStarted"]["Default"] == "RecordSafetyCheck"
    # polls like Transcribe, and any error goes on to record + ClipSensei
    assert STATES["IsSafetyCheckDone"]["Choices"][0]["Next"] == "WaitForSafetyCheck"
    assert STATES["WaitForSafetyCheck"]["Next"] == "CheckSafetyCheck"
    assert STATES["CheckSafetyCheck"]["Catch"][0]["Next"] == "RecordSafetyCheck"
    assert STATES["RecordSafetyCheck"]["Catch"][0]["Next"] == "MarkDrafting"


def test_every_stage_is_timestamped_for_the_creators_tracker():
    stages = {"MarkProcessing": "TRANSCODING", "MarkReady": "TRANSCRIBING", "MarkTranslating": "TRANSLATING",
              "MarkCaptionsReady": "SAFETY_CHECK", "MarkCaptionsPartial": "SAFETY_CHECK", "MarkDrafting": "DRAFTING"}
    for state, stage in stages.items():
        params = STATES[state]["Parameters"]
        assert "stage = :stage" in params["UpdateExpression"], state
        assert params["ExpressionAttributeValues"][":stage"] == {"S": stage}, state
    assert STATES["PrepareTranscript"]["Next"] == "MarkTranslating"
    assert STATES["Transcode"]["Parameters"]["StatusUpdateInterval"] == "SECONDS_10"     # live % every 10 s


def test_progress_markers_can_never_block_a_lesson():
    for state, nxt in (("MarkTranslating", "TranslateAll"), ("MarkDrafting", "GenerateObjectives")):
        assert STATES[state]["Catch"][0]["Next"] == nxt and STATES[state]["Next"] == nxt


def test_captions_are_ready_with_at_least_the_five_languages():
    # a Galician film has 6 subtitle tracks (Galician + the five StreamDojo languages)
    assert STATES["MarkCaptionsReady"]["Parameters"]["ConditionExpression"] == "size(subtitleLanguages) >= :all"
