"""Infrastructure tests: check template.yaml keeps the rules we agreed on."""
from pathlib import Path

import yaml

TEMPLATE = Path(__file__).resolve().parent.parent / "template.yaml"


class CfnLoader(yaml.SafeLoader):
    """YAML loader that understands CloudFormation short tags like !Ref and !Sub."""


def _cfn_tag(loader, tag_suffix, node):
    # Turn "!Ref X" into {"Ref": "X"}, "!Sub ..." into {"Fn::Sub": ...}, etc.
    name = "Ref" if tag_suffix == "Ref" else f"Fn::{tag_suffix}"
    if isinstance(node, yaml.ScalarNode):
        return {name: loader.construct_scalar(node)}
    if isinstance(node, yaml.SequenceNode):
        return {name: loader.construct_sequence(node, deep=True)}
    return {name: loader.construct_mapping(node, deep=True)}


CfnLoader.add_multi_constructor("!", _cfn_tag)


def load_template():
    return yaml.load(TEMPLATE.read_text(), Loader=CfnLoader)


def test_functions_default_to_arm64_python312_and_tracing():
    fn = load_template()["Globals"]["Function"]
    assert fn["Runtime"] == "python3.12"
    assert fn["Architectures"] == ["arm64"]
    assert fn["Tracing"] == "Active"


def test_alerts_topic_is_encrypted():
    topic = load_template()["Resources"]["AlertsTopic"]["Properties"]
    assert "KmsMasterKeyId" in topic


def test_alert_email_is_not_hardcoded():
    # The email must come in as a parameter (from a secret), never be committed
    params = load_template()["Parameters"]
    assert params["AlertEmail"]["Default"] == ""


def test_api_requires_cognito_by_default():
    auth = load_template()["Resources"]["StreamDojoApi"]["Properties"]["Auth"]
    assert auth["DefaultAuthorizer"] == "CognitoAuthorizer"


def test_web_client_has_no_secret_and_uses_code_flow():
    client = load_template()["Resources"]["UserPoolClient"]["Properties"]
    assert client["GenerateSecret"] is False
    assert client["AllowedOAuthFlows"] == ["code"]


def test_the_groups_exist():
    # Step 11: instructors (one role that makes, reviews and teaches) + learners; the older two are kept
    resources = load_template()["Resources"]
    names = {r["Properties"]["GroupName"] for r in resources.values() if r["Type"] == "AWS::Cognito::UserPoolGroup"}
    assert names == {"instructors", "creators", "educators", "learners"}



def test_upload_bucket_is_private_encrypted_and_https_only():
    resources = load_template()["Resources"]
    bucket = resources["UploadBucket"]["Properties"]
    assert all(bucket["PublicAccessBlockConfiguration"].values())
    assert "BucketEncryption" in bucket
    statement = resources["UploadBucketPolicy"]["Properties"]["PolicyDocument"]["Statement"][0]
    assert statement["Effect"] == "Deny" and statement["Condition"]["Bool"]["aws:SecureTransport"] == "false"


def test_tables_have_point_in_time_recovery():
    resources = load_template()["Resources"]
    for name in ("AppTable", "AnswerKeysTable"):
        assert resources[name]["Properties"]["PointInTimeRecoverySpecification"]["PointInTimeRecoveryEnabled"]



def test_upload_event_rule_only_watches_raw_prefix_and_has_dead_letter_queue():
    event = load_template()["Resources"]["ProcessVideoStateMachine"]["Properties"]["Events"]["VideoUploaded"]["Properties"]
    assert event["Pattern"]["detail"]["object"]["key"] == [{"prefix": "raw/"}]
    assert event["DeadLetterConfig"]["Type"] == "SQS"


def test_processed_bucket_is_private():
    bucket = load_template()["Resources"]["ProcessedBucket"]["Properties"]
    assert all(bucket["PublicAccessBlockConfiguration"].values())



def test_caption_functions_exist_with_least_privilege_translate():
    resources = load_template()["Resources"]
    translate = resources["TranslateSubtitlesFunction"]["Properties"]
    actions = [a for s in translate["Policies"][0]["Statement"] for a in ([s["Action"]] if isinstance(s["Action"], str) else s["Action"])]
    assert "translate:TranslateText" in actions
    assert "dynamodb:Scan" not in actions
    assert "PrepareTranscriptFunction" in resources



def test_bedrock_access_is_limited_to_the_chosen_model():
    resources = load_template()["Resources"]
    statements = resources["GenerateObjectivesFunction"]["Properties"]["Policies"][0]["Statement"]
    bedrock = [s for s in statements if s["Sid"] == "InvokeClipSenseiModel"][0]
    assert bedrock["Action"] == "bedrock:InvokeModel"
    assert "*" != bedrock["Resource"]
    assert "GenerationModelId" in load_template()["Parameters"]


def test_learner_facing_code_cannot_read_answer_keys():
    # Only these back-office functions (and marking, read-only) reference the answer-keys table
    resources = load_template()["Resources"]
    readers = [name for name, r in resources.items()
               if r["Type"] == "AWS::Serverless::Function" and "AnswerKeysTable" in str(r["Properties"].get("Policies", ""))]
    assert sorted(readers) == ["CleanupFunction", "EducatorFunction", "GenerateObjectivesFunction", "InsightsFunction",
                               "ListenFunction", "MarkingFunction"]
    # the cleanup function only ever deletes keys of a DELETED video - and it isn't reachable from the API
    cleanup = resources["CleanupFunction"]["Properties"]
    assert "Api" not in str(cleanup["Events"])



def test_learn_api_has_no_answer_key_access_but_marking_reads_only():
    resources = load_template()["Resources"]
    assert "AnswerKeysTable" not in str(resources["LearnFunction"]["Properties"]["Policies"])
    marking = resources["MarkingFunction"]["Properties"]["Policies"][0]["Statement"]
    keys = [s for s in marking if s["Sid"] == "ReadAnswerKeysOnly"][0]
    assert keys["Action"] == "dynamodb:GetItem"

def test_insights_is_read_only():
    statements = load_template()["Resources"]["InsightsFunction"]["Properties"]["Policies"][0]["Statement"]
    dynamo = [s["Action"] for s in statements if "dynamodb" in str(s["Action"])]
    assert dynamo == ["dynamodb:Query", "dynamodb:Query"]       # no Put/Update/Delete anywhere

def test_site_and_media_are_private_and_served_through_cloudfront_oac():
    resources = load_template()["Resources"]
    assert all(resources["SiteBucket"]["Properties"]["PublicAccessBlockConfiguration"].values())
    origins = {o["Id"]: o for o in resources["SiteDistribution"]["Properties"]["DistributionConfig"]["Origins"]}
    assert "OriginAccessControlId" in origins["site"] and "OriginAccessControlId" in origins["media"]
    assert origins["api"]["CustomOriginConfig"]["OriginProtocolPolicy"] == "https-only"


def test_cloudfront_can_only_read_player_files_from_the_media_bucket():
    statements = load_template()["Resources"]["ProcessedBucketPolicy"]["Properties"]["PolicyDocument"]["Statement"]
    allow = [s for s in statements if s["Sid"] == "AllowCloudFrontPlayerFilesOnly"][0]
    resources = str(allow["Resource"])
    assert "/hls/" in resources and "thumb" in resources and "subtitles." in resources
    assert "audio" not in resources and "clean.json" not in resources and "/transcript/*" not in resources
    assert "AWS:SourceArn" in allow["Condition"]["StringEquals"]


def test_api_responses_are_never_cached_by_cloudfront():
    behaviours = load_template()["Resources"]["SiteDistribution"]["Properties"]["DistributionConfig"]["CacheBehaviors"]
    api = [b for b in behaviours if b["PathPattern"] == "/api/*"][0]
    assert api["CachePolicyId"] == "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"     # Managed-CachingDisabled

def test_browser_uploads_allowed_only_from_our_site():
    cors = load_template()["Resources"]["UploadBucket"]["Properties"]["CorsConfiguration"]["CorsRules"][0]
    assert cors["AllowedMethods"] == ["POST"] and len(cors["AllowedOrigins"]) == 3
    assert "SiteDistribution.DomainName" in str(cors["AllowedOrigins"][1])
    assert "HasDomain" in str(cors["AllowedOrigins"][2])                # the custom domain, only when set up
    assert "*" not in str(cors["AllowedOrigins"])                     # never "any website"

def test_every_alarm_emails_the_alerts_topic():
    resources = load_template()["Resources"]
    alarms = {name: r for name, r in resources.items() if r["Type"] == "AWS::CloudWatch::Alarm"}
    assert len(alarms) >= 5
    for name, alarm in alarms.items():
        assert "AlertsTopic" in str(alarm["Properties"]["AlarmActions"]), name
        assert "SEARCH(" not in str(alarm["Properties"]), name          # alarms can't use SEARCH() - deploy would fail


def test_alerts_topic_uses_a_key_cloudwatch_can_use():
    resources = load_template()["Resources"]
    assert "alias/aws/sns" not in str(resources["AlertsTopic"]["Properties"])       # AWS-managed key blocks CloudWatch
    statements = resources["AlertsKey"]["Properties"]["KeyPolicy"]["Statement"]
    assert any(s.get("Principal", {}).get("Service") == "cloudwatch.amazonaws.com" for s in statements)
    assert resources["AlertsKey"]["Properties"]["EnableKeyRotation"] is True


def test_budget_warns_before_the_limit():
    budget = load_template()["Resources"]["MonthlyBudget"]["Properties"]
    notes = {(n["Notification"]["NotificationType"], n["Notification"]["Threshold"]) for n in budget["NotificationsWithSubscribers"]}
    assert notes == {("ACTUAL", 80), ("FORECASTED", 100)}


def test_dashboard_body_is_valid_json():
    import json
    import re
    body = load_template()["Resources"]["OperationsDashboard"]["Properties"]["DashboardBody"]["Fn::Sub"]
    widgets = json.loads(re.sub(r"\$\{[^}]+\}", "X", body))["widgets"]
    assert len(widgets) >= 10
    # CloudWatch's own rule (a deploy failed on it once): every metrics entry is a LIST - strings,
    # with at most one options object, and that object only as the last element
    for widget in widgets:
        for entry in widget.get("properties", {}).get("metrics", []):
            assert isinstance(entry, list), (widget["properties"]["title"], entry)
            assert all(isinstance(x, str) for x in entry[:-1]) and isinstance(entry[-1], (str, dict))

def test_only_the_four_publishers_can_announce_events_and_only_on_our_bus():
    resources = load_template()["Resources"]
    publishers = sorted(n for n, r in resources.items() if "events:PutEvents" in str(r.get("Properties", {}).get("Policies", "")))
    assert publishers == ["EducatorFunction", "GenerateObjectivesFunction", "MarkingFunction", "VideosFunction"]
    for name in publishers:
        statement = [s for s in resources[name]["Properties"]["Policies"][0]["Statement"]
                     if s["Sid"] in ("AnnounceBusinessEvents", "AnnounceDeletion")][0]
        assert "EventBus" in str(statement["Resource"])                      # never "*"


def test_notifier_can_only_write_user_notification_items():
    statements = load_template()["Resources"]["NotifyFunction"]["Properties"]["Policies"][0]["Statement"]
    # a conditional statement is {"Fn::If": [condition, statement, AWS::NoValue]}: look at the statement
    statements = [s["Fn::If"][1] if "Fn::If" in s else s for s in statements]
    write = [s for s in statements if s["Sid"] == "WriteNotificationsOnly"][0]
    assert write["Action"] == "dynamodb:PutItem"
    assert write["Condition"]["ForAllValues:StringLike"]["dynamodb:LeadingKeys"] == ["USER#*"]


def test_educator_email_is_optional_and_only_from_the_streamdojo_sender():
    resources = load_template()["Resources"]
    assert resources["EducatorEmailIdentity"]["Condition"] == "HasEducatorEmail"     # no sender = no SES at all
    (conditional,) = [s for s in resources["NotifyFunction"]["Properties"]["Policies"][0]["Statement"] if "Fn::If" in s]
    condition, send, otherwise = conditional["Fn::If"]
    assert condition == "HasEducatorEmail" and otherwise == {"Ref": "AWS::NoValue"}
    assert send["Action"] == "ses:SendEmail"
    assert send["Condition"]["StringEquals"]["ses:FromAddress"] == {"Ref": "EducatorEmailFrom"}


def test_safety_check_permissions_are_narrow():
    resources = load_template()["Resources"]
    machine = resources["ProcessVideoStateMachine"]["Properties"]
    assert "ModerationFunctionArn" in machine["DefinitionSubstitutions"]
    statements = {s["Sid"]: s for s in machine["Policies"][0]["Statement"]}
    assert set(statements["RunSafetyCheckJobs"]["Action"]) == {"rekognition:StartContentModeration", "rekognition:GetContentModeration"}
    assert statements["SafetyCheckReadsUpload"]["Action"] == "s3:GetObject"                  # read only, raw uploads only
    assert statements["SafetyCheckReadsUpload"]["Resource"]["Fn::Sub"].endswith("/raw/*")
    moderation = {s["Sid"]: s for s in resources["ModerationFunction"]["Properties"]["Policies"][0]["Statement"]}
    assert moderation["RecordSafetyCheck"]["Action"] == "dynamodb:UpdateItem"                # can't read or delete lessons
    assert moderation["ReadSafetyCheckResults"]["Action"] == "rekognition:GetContentModeration"


def test_transcode_progress_listens_only_to_streamdojo_status_updates():
    fn = load_template()["Resources"]["TranscodeProgressFunction"]["Properties"]
    pattern = fn["Events"]["TranscodeProgress"]["Properties"]["Pattern"]
    assert pattern["source"] == ["aws.mediaconvert"] and pattern["detail"]["status"] == ["STATUS_UPDATE"]
    assert pattern["detail"]["userMetadata"]["videoId"] == [{"exists": True}]
    (statement,) = fn["Policies"][0]["Statement"]
    assert statement["Action"] == "dynamodb:UpdateItem"                     # write-only, one table


def test_delete_route_and_cleanup_permissions_are_narrow():
    resources = load_template()["Resources"]
    videos = resources["VideosFunction"]["Properties"]
    assert videos["Events"]["DeleteVideo"]["Properties"]["Method"] == "delete"
    cleanup = {s["Sid"]: s for s in resources["CleanupFunction"]["Properties"]["Policies"][0]["Statement"]}
    assert cleanup["DeleteVideoFiles"]["Action"] == "s3:DeleteObject"                       # files under raw/ and processed/ only
    resources_ = [r["Fn::Sub"] for r in cleanup["DeleteVideoFiles"]["Resource"]]
    assert resources_[0].endswith("/raw/*") and resources_[1].endswith("/processed/*")
    assert cleanup["ListOnlyVideoFolders"]["Condition"]["StringLike"]["s3:prefix"] == ["raw/*", "processed/*"]
    assert "dynamodb:Scan" not in str(cleanup)                                              # targeted deletes, no scans
    rule = resources["CleanupFunction"]["Properties"]["Events"]["LessonDeleted"]["Properties"]
    assert rule["Pattern"]["detail-type"] == ["LessonDeleted"] and rule["DeadLetterConfig"]["Type"] == "SQS"


def test_vocabulary_permissions_are_limited_to_streamdojo_vocabularies():
    resources = load_template()["Resources"]

    def statements(name):
        return resources[name]["Properties"]["Policies"][0]["Statement"]

    starter = statements("StartTranscriptionFunction")
    assert {s["Sid"] for s in starter} == {"SeeIfSubtitlesWereImported", "StartTranscribeJobs",
                                           "CheckStreamDojoVocabularies", "TranscribeReadsAudioWritesTranscript"}
    vocab = next(s for s in starter if s["Sid"] == "CheckStreamDojoVocabularies")
    assert vocab["Action"] == "transcribe:GetVocabulary" and "vocabulary/streamdojo-${Environment}-*" in vocab["Resource"]["Fn::Sub"]
    manage = next(s for s in statements("EducatorFunction") if s["Sid"] == "ManageCustomVocabularies")
    assert "vocabulary/streamdojo-${Environment}-*" in manage["Resource"]["Fn::Sub"]
    # the workflow no longer starts jobs itself - it only polls them and invokes the starter
    workflow = statements("ProcessVideoStateMachine")
    actions = [a for s in workflow for a in ([s["Action"]] if isinstance(s["Action"], str) else s["Action"])]
    assert "transcribe:StartTranscriptionJob" not in actions and "transcribe:GetTranscriptionJob" in actions


def test_educator_reaches_the_pipeline_by_name_not_ref():
    # A !Ref to the state machine closes a circular dependency
    # (pipeline -> roles -> buckets -> CloudFront -> API -> educator function -> pipeline)
    educator = load_template()["Resources"]["EducatorFunction"]["Properties"]
    assert educator["Environment"]["Variables"]["PIPELINE_ARN"] != {"Ref": "ProcessVideoStateMachine"}
    assert "stateMachine:streamdojo-${Environment}-process-video" in educator["Environment"]["Variables"]["PIPELINE_ARN"]["Fn::Sub"]


def test_every_cloudfront_path_sends_streamdojos_security_headers():
    # Step 13 (DevSecOps): the website, the API and the videos all get CSP, HSTS, nosniff and no framing
    resources = load_template()["Resources"]
    distribution = resources["SiteDistribution"]["Properties"]["DistributionConfig"]
    behaviours = [distribution["DefaultCacheBehavior"], *distribution["CacheBehaviors"]]
    assert all(b.get("ResponseHeadersPolicyId") == {"Ref": "SecurityHeadersPolicy"} for b in behaviours)
    headers = resources["SecurityHeadersPolicy"]["Properties"]["ResponseHeadersPolicyConfig"]["SecurityHeadersConfig"]
    csp = str(headers["ContentSecurityPolicy"]["ContentSecurityPolicy"])
    for rule in ("default-src 'self'", "object-src 'none'", "frame-ancestors 'none'", "script-src 'self' https://cdn.jsdelivr.net"):
        assert rule in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert headers["StrictTransportSecurity"]["AccessControlMaxAgeSec"] >= 31536000


def test_the_custom_domain_is_optional_and_tls12_when_used():
    # Empty DomainName/CertificateArn = the *.cloudfront.net address; set = the domain with TLS 1.2+, a DNS alias
    # (only when the hosted zone is given), and Cognito + S3 uploads accepting the domain too.
    t = load_template()
    assert t["Parameters"]["DomainName"]["Default"] == "" and t["Parameters"]["CertificateArn"]["Default"] == ""
    cfg = t["Resources"]["SiteDistribution"]["Properties"]["DistributionConfig"]
    with_domain, without = cfg["ViewerCertificate"]["Fn::If"][1:]
    assert with_domain["MinimumProtocolVersion"] == "TLSv1.2_2021" and with_domain["SslSupportMethod"] == "sni-only"
    assert without == {"CloudFrontDefaultCertificate": True}
    for record in ("SiteDnsRecord", "SiteDnsRecordIpv6"):
        assert t["Resources"][record]["Condition"] == "HasDnsZone"
    callbacks = str(t["Resources"]["UserPoolClient"]["Properties"]["CallbackURLs"])
    assert "DomainName" in callbacks


def test_uploads_age_into_cheaper_storage():
    rules = {r["Id"]: r for r in load_template()["Resources"]["UploadBucket"]["Properties"]["LifecycleConfiguration"]["Rules"]}
    ageing = rules["AgeOriginals"]
    assert ageing["Prefix"] == "raw/"
    assert [(t["StorageClass"], t["TransitionInDays"]) for t in ageing["Transitions"]] == [("STANDARD_IA", 60), ("GLACIER", 180)]
    assert ageing["NoncurrentVersionExpiration"]["NoncurrentDays"] == 30
    assert rules["AbortIncompleteUploads"]["AbortIncompleteMultipartUpload"]["DaysAfterInitiation"] == 7


def test_streamed_media_never_goes_to_glacier():
    # CloudFront must be able to read every lesson instantly, so only Intelligent-Tiering is allowed
    rules = load_template()["Resources"]["ProcessedBucket"]["Properties"]["LifecycleConfiguration"]["Rules"]
    classes = {t["StorageClass"] for r in rules for t in r.get("Transitions", [])}
    assert classes == {"INTELLIGENT_TIERING"}
    assert all(r["Status"] == "Enabled" for r in rules)


def test_reprocess_never_reads_the_original_upload():
    # The uploads lifecycle relies on this: a re-process enters the pipeline past MediaConvert
    import json
    asl = json.loads((TEMPLATE.parent / "statemachine" / "process_video.asl.json").read_text())
    targets = {c["Next"] for c in asl["States"]["ReprocessRoute"]["Choices"]}
    assert "ParseUploadEvent" not in targets


def _statements(name):
    return load_template()["Resources"][name]["Properties"]["Policies"][0]["Statement"]


def test_live_listen_is_instructor_only_and_can_only_add_quiz_keys():
    # Listening along has its own role: it may PUT class-quiz keys (QUIZ#...), never read or change a lesson's keys
    keys = [s for s in _statements("ListenFunction") if "AnswerKeysTable" in str(s["Resource"])]
    assert len(keys) == 1 and keys[0]["Action"] == "dynamodb:PutItem"
    assert keys[0]["Condition"]["ForAllValues:StringLike"]["dynamodb:LeadingKeys"] == ["QUIZ#*"]
    # the marking function still only READS keys, and it can't open a Transcribe stream
    marking = str(_statements("MarkingFunction"))
    assert "transcribe:" not in marking
    assert [s["Action"] for s in _statements("MarkingFunction") if "AnswerKeysTable" in str(s["Resource"])] == ["dynamodb:GetItem"]


def test_the_page_may_stream_audio_to_transcribe_and_nowhere_else_new():
    csp = load_template()["Resources"]["SecurityHeadersPolicy"]["Properties"]["ResponseHeadersPolicyConfig"][
        "SecurityHeadersConfig"]["ContentSecurityPolicy"]["ContentSecurityPolicy"]["Fn::Sub"]
    connect = [d for d in csp.split(";") if d.strip().startswith("connect-src")][0]
    assert "wss://transcribestreaming.${AWS::Region}.amazonaws.com:8443" in connect
    assert "wss://*" not in connect and " * " not in connect
