<div align="center">

<img src="web/img/clipsensei.svg" width="130" alt="ClipSensei, StreamDojo's AI teaching assistant">

# StreamDojo

**Watch a lesson. Practise with ClipSensei. See what stuck.**

An AI teaching assistant for video courses, built serverless on AWS.

[![CI/CD](https://github.com/morithii/streamdojo/actions/workflows/deploy.yml/badge.svg)](https://github.com/morithii/streamdojo/actions/workflows/deploy.yml)
![DevSecOps](https://img.shields.io/badge/DevSecOps-SAST%20·%20SCA%20·%20IaC%20·%20secrets%20·%20DAST-2ea44f)
![AWS SAM](https://img.shields.io/badge/IaC-AWS%20SAM-FF9900?logo=amazonaws&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Amazon Bedrock](https://img.shields.io/badge/GenAI-Amazon%20Bedrock-2ec4b6)
![Region](https://img.shields.io/badge/region-eu--west--2%20London-232F3E)

[**Live demo**](https://streamdojo.cloudclub.io) · [Live Dojo](#live-dojo-questions-during-a-live-class) · [Architecture](#architecture) · [DevSecOps](#devsecops-pipeline) · [Design decisions](#design-decisions) · [Roadmap](#roadmap)

</div>

---

StreamDojo turns any lesson video into active practice. An instructor uploads a video; within minutes it's streaming in HD with subtitles, and **ClipSensei**, StreamDojo's AI teaching assistant, has drafted the practice questions, the teacher notes and a ready-to-teach lesson plan. Learners answer from memory, ClipSensei marks every answer against the instructor's key ideas and brings each idea back just as it starts to fade, and the instructor sees which ideas are sticking and who needs help.

And in a **live class**, on Google Meet, Zoom or in the room, **Live Dojo** listens along, suggests questions from what's said (including learners' own questions), and every learner answers on their own device, marked by ClipSensei in seconds. Afterwards the class becomes a quiz to practise.

| 18 | 318 | any | 0 | 5 | ~$2 |
|:---:|:---:|:---:|:---:|:---:|:---:|
| Lambda functions | automated tests | spoken language | stored AWS keys | security scans on every push | to process a 10-minute lesson |

<!--
## Screenshots

| Practising with ClipSensei | Evidence-checked marking |
|---|---|
| ![Practice](docs/screenshots/practice.png) | ![Marking](docs/screenshots/marking.png) |

| Instructor review | Live pipeline progress |
|---|---|
| ![Review](docs/screenshots/review.png) | ![Progress](docs/screenshots/progress.png) |
-->

## Contents

- [The problem](#the-problem)
- [Who it's for](#who-its-for)
- [How it works](#how-it-works)
- [Live Dojo: questions during a live class](#live-dojo-questions-during-a-live-class)
- [What makes it different](#what-makes-it-different)
- [Architecture](#architecture)
- [Design decisions](#design-decisions)
- [Security](#security)
- [DevSecOps pipeline](#devsecops-pipeline)
- [Operations](#operations)
- [Disaster recovery](#disaster-recovery)
- [Cost](#cost)
- [Challenges and what I learned](#challenges-and-what-i-learned)
- [Run it yourself](#run-it-yourself)
- [Limitations](#limitations)
- [Roadmap](#roadmap)

## The problem

**Instructors spend their time on the wrong things.** Writing quizzes and marking answers takes hours, and that's time not spent on what matters most: finding out where each learner is strong and where they're struggling.

**Learners forget what they watch.** Watching a lesson feels like learning, but most of it fades within days. Re-watching doesn't fix that; recalling does.

StreamDojo is built on two of the best-proven techniques in learning science:

- **Active recall:** learners explain each idea from memory, with the video hidden, before they see the answer.
- **Spaced repetition:** each idea comes back after 1 → 3 → 7 → 14 → 30 days, just as it's starting to fade.

ClipSensei does the time-consuming work (writing questions, marking, scheduling reviews), so the instructor can spend their time on the learners who need them.

## Who it's for

StreamDojo is bought by **an instructor or training provider**, such as someone running an online course or a school, and used by **their learners**.

| Role | Who that is | What they do |
|---|---|---|
| **Instructor** | The instructor, or their teaching assistants | Uploads lessons, fixes subtitles, reviews ClipSensei's draft and lesson plan, publishes courses, reads insights, runs Live Dojo |
| **Learner** | The instructor's students | Watches, answers from memory, does reviews when they're due, earns belts, answers live questions in class |

One Cognito group per role. (Earlier versions split Instructor into Creator and Educator; those groups still work, so older accounts keep their access.)

## How it works

![StreamDojo user journeys: instructor, learner and Live Dojo, six steps each](docs/architecture/streamdojo-user-journeys.png)

**What happens to an uploaded lesson:**

```mermaid
flowchart LR
    U["Instructor uploads<br/>a video"] -->|presigned POST| S3[("S3<br/>private uploads")]
    S3 -->|Object Created| EB["EventBridge"]
    EB --> SF{{"Step Functions"}}
    SF --> RK["Rekognition<br/>safety check"]
    SF --> MC["MediaConvert<br/>HLS 360/720/1080p"]
    MC --> TS["Transcribe<br/>any spoken language<br/>+ custom vocabulary"]
    TS --> TL["Translate<br/>(Claude for languages<br/>Translate lacks)"]
    TL --> BR["Bedrock: ClipSensei<br/>questions · notes<br/>lesson plan"]
    RK --> BR
    BR --> ED["Instructor reviews<br/>and publishes"]
    ED --> LN["Learners practise<br/>from memory"]
```

1. **Upload.** The browser sends the video straight to a private S3 bucket; nothing large passes through Lambda.
2. **Process.** One Step Functions workflow per upload transcodes to adaptive HLS, runs a Rekognition safety check, transcribes the spoken language (detected, or chosen by the instructor for films that mix languages), and translates the subtitles in parallel. The instructor can also import subtitles they already have (`.vtt`). Progress shows live, with a percentage.
3. **Fix the subtitles.** A custom vocabulary teaches Transcribe names and places; corrections and never-translate words are applied automatically. **Lines to check** points at the lines most likely to be misheard (Transcribe's low-confidence words plus a ClipSensei sense-check), and the instructor edits any line while watching. The other languages rebuild from the fix.
4. **Draft.** ClipSensei (Claude Haiku 4.5 on Amazon Bedrock) drafts each key idea with its essential points, a model answer, a hint and the moment to rewatch; teacher notes with a content-based age suggestion and sensitive moments; reflection questions; and a **lesson plan** (starter, focus questions while watching, discussion, close, glossary, tips) written in the style of the school's own example plans. A separate, focused call scans for sensitive moments.
5. **Review.** The instructor edits everything, prints the lesson plan, redrafts after fixing subtitles, then publishes. A published lesson can move back to draft until a learner has practised it.
6. **Practise.** The video is hidden and the learner explains each idea in their own words. ClipSensei marks every point as covered, partial or missing, quotes the learner's words as evidence, and points to the moment to rewatch.
7. **Remember.** Each idea comes back on a spaced-repetition schedule. Remembering after a longer gap earns more dojo points.
8. **Grade.** When a course is practised, the learner can sit a timed grading on the whole course to earn the next belt.
9. **Coach.** The instructor sees each idea's recall rate, the most-missed idea, who needs help and a per-course leaderboard, plus a three-bullet ClipSensei summary that never sees names or answers.

## Live Dojo: questions during a live class

Built for instructors who teach live, on Zoom, Teams or in a room. StreamDojo runs **alongside** the video call, so it works with any platform.

1. **Start a session.** The instructor gets a 6-character join code (no 0/O or 1/I, easy to read off a projector) and a direct link for the chat.
2. **Listen along.** The instructor shares their Google Meet (or Zoom / Teams) tab with its audio, and their microphone is mixed in. The audio goes **straight from the browser to Amazon Transcribe streaming** over a WebSocket signed by Lambda for 5 minutes: it never passes through StreamDojo's servers and isn't recorded. Every 5 minutes (or on *Suggest now*) ClipSensei reads what was just said and suggests key-topic questions, **plus any question a learner asked out loud**. The instructor taps *Ask now*, *Save for quiz* or *Skip*. Learners who'd rather not speak can type a question instead, which only the instructor sees.
3. **Or questions from notes.** Paste the session's notes or slides and ClipSensei drafts 3-10 open questions with key ideas, a model answer and a time limit. Edit them, or write your own.
3. **Ask when it fits the lesson.** Every learner's screen shows the question and a countdown kept on the server's clock. They answer on their own phone or laptop.
4. **Marked live.** The same evidence-checked ClipSensei marking as practice. Each learner sees only their own result.
5. **See what landed.** The instructor's screen shows how many answered and how many got each key idea, ready to discuss. Individual answers stay hidden unless the instructor opens them (keep them closed when the screen is shared). The leaderboard is private unless shared.
6. **A class quiz for afterwards.** At the end, ClipSensei reads the whole class and builds a quiz: the questions the instructor saved, the best of the learners' questions (duplicates merged) and the key topics from start to finish. It flags any answer that wasn't given in class. The instructor edits and publishes it; learners practise it later, marked key idea by key idea, and the instructor sees how the class is doing on each question.

Listening along runs in its **own Lambda function with its own role**: it's the only one allowed to open a Transcribe stream and to *write* class-quiz answer keys (PutItem on `QUIZ#` keys only). The learner-facing marking function can still only *read* keys, and a quiz's questions are stored apart from what a good answer contains. The transcript lives in its own DynamoDB partition, so the 2.5-second polling never reads it.

Live answers never touch dojo points, belts or reviews, and every session (with its transcript) deletes itself after 3 days (DynamoDB TTL); published class quizzes stay. Screens poll the API every 2.5 seconds; for a class of 10-20 that feels instant and is far simpler than WebSockets, which are the upgrade path for large audiences. One answer per learner per question is enforced by a DynamoDB conditional write.

## What makes it different

**Marking you can trust.** ClipSensei must quote the learner's exact words as evidence for every point it marks as covered, and code checks that each quote really appears in the answer. If it doesn't, the mark becomes *uncertain* and is flagged for the instructor. Keyword-stuffing doesn't work either: listing the right terms without explaining them is marked as missing the idea.

**Answers learners can't reach.** Model answers live in their own DynamoDB table that learner-facing functions have **no IAM permission** to read, so even a bug can't leak an answer.

**Belts mean knowledge you've kept.** A belt is earned by recalling ideas after a time gap and passing a grading, not by watching lessons or finishing a course.

<p align="center">
  <img src="web/img/belts/belt-white.png" height="72" alt="White belt">
  <img src="web/img/belts/belt-yellow.png" height="72" alt="Yellow belt">
  <img src="web/img/belts/belt-orange.png" height="72" alt="Orange belt">
  <img src="web/img/belts/belt-green.png" height="72" alt="Green belt">
  <img src="web/img/belts/belt-blue.png" height="72" alt="Blue belt">
  <img src="web/img/belts/belt-brown.png" height="72" alt="Brown belt">
  <img src="web/img/belts/belt-black.png" height="72" alt="Black belt">
</p>

**Lesson plans in your school's style.** Instructors paste up to three example plans they like; ClipSensei copies their structure and tone, never their content, and an example for the same film is always left out.

**Subtitles you can trust, in any language.** Built with Lyfta-style storyworlds in mind: Transcribe in any supported language, Claude for languages Amazon Translate doesn't cover (such as Galician), a vocabulary per language, and a check that never "corrects" a neighbouring language into the transcript's one.

**Built for real courses.** Adaptive HD streaming, a safety check on every upload, email and in-app notifications, and clean deletion of a video's data, files and cached copies.

## Architecture

![StreamDojo overview: instructors and learners sign in through one Cognito user pool, then CloudFront routes the site, the API and the video; the API runs on Lambda with DynamoDB and ClipSensei on Amazon Bedrock](docs/architecture/streamdojo-1-overview-v4.png)

**How it works** (numbers match the badges on the diagram):

**Path A · Requests** (steps 1–7, solid lines)

1. **Open the site:** the browser looks up `streamdojo.cloudclub.io` in Route 53, which points it at CloudFront (TLS 1.2+ via ACM, security headers on every response). CloudFront serves the website (`/`) and the video (`/media/*`) from private S3 buckets through Origin Access Control.
2. **Sign in:** the site sends instructors and learners to the same Cognito user pool's Hosted UI, straight from the browser. Cognito returns an authorization code, which the browser exchanges for tokens using PKCE. The group they're in, Instructors or Learners, decides what the API lets them do, in the app and in Live Dojo.
3. **`/api/*` + token:** every API call carries the token, and CloudFront sends it to API Gateway.
4. **Validate JWT:** API Gateway's Cognito authorizer checks the token's signature against Cognito's published signing keys and rejects any request without a valid token before code runs.
5. **Invoke:** Lambda functions handle the catalogue, practice, marking, instructor review, insights and Live Dojo (with an instructor-only function for listening along). Functions with role-specific actions check the caller's Cognito group (Instructors or Learners) first: Cognito says who you are, the function decides what you may do.
6. **Read / write:** lessons, attempts, schedules and belts live in the app table. The answer keys live in a separate, IAM-isolated table that only the functions that need them can reach (Live Dojo's listen function may only add class-quiz keys), so learner-facing functions have no permission to read them.
7. **Mark answers:** ClipSensei (Amazon Bedrock, EU inference profile) marks each answer against the instructor's key ideas.

**Path B · Upload and drafting** (step 8 is a direct HTTPS upload; steps 9–11 are asynchronous, dashed lines)

8. **Upload:** the instructor's browser asks the API for a presigned POST (the videos function signs it), then uploads the video straight to S3 with it, so large files never pass through Lambda or API Gateway.
9. **Start:** the S3 *Object Created* event starts a Step Functions run. It moderates the video (Rekognition), transcodes it to HLS (MediaConvert), creates subtitles (Transcribe) and translates them (Translate), writing the results to the processed-media bucket and the lesson's status to DynamoDB.
10. **Draft questions:** a Lambda asks ClipSensei to draft the questions, key ideas and lesson plan.
11. **Draft ready:** an event on StreamDojo's custom EventBridge bus triggers the Notify Lambda, which emails the instructor (SES) and rings the in-app bell. The API functions publish their lesson events to the same bus.

**Path C · Live Dojo listens along** (shown in view 7 of the interactive version)

12. **Listen:** the instructor's browser shares the Meet/Zoom tab's audio (plus their microphone) and streams it over a WebSocket **straight to Amazon Transcribe streaming**, using a 5-minute address signed by the instructor-only listen Lambda. Finished lines go to the session in DynamoDB every 10 seconds.
13. **Suggest and curate:** every 5 minutes the listen Lambda asks ClipSensei for key-topic questions and for questions learners asked aloud; at the end it builds the class quiz, whose answers it writes to the answer-keys table (its only write there). Learners then practise the quiz through the marking function, like any other answer.

Arrows without a number (DNS alias, lesson status, API events, video output) support one of the numbered steps. The *Security, observability & cost* box applies to every component rather than being a step.

**[Open the interactive version](https://claude.ai/artifact/A5Y4noaHKmHAB327KCBaUg)**: click any numbered box to zoom into that layer (edge and identity, API, video pipeline, ClipSensei, events, data, DevSecOps and Live Dojo), each with its own numbered walk-through. The same page is in [`docs/architecture/streamdojo-architecture.html`](docs/architecture/streamdojo-architecture.html).

### Video pipeline

![StreamDojo video pipeline: an S3 upload triggers a Step Functions run through Rekognition moderation, MediaConvert HLS, Transcribe, Translate and a ClipSensei draft, then notifies the instructor](docs/architecture/streamdojo-2-pipeline.png)

**How it works** (numbers match the badges):

1. **Upload:** the instructor's browser sends the video straight to the private uploads bucket with a presigned POST.
2. **Start run:** S3's *Object Created* event, on the default EventBridge bus, starts one Step Functions run. Its first step starts a Rekognition safety check that runs in the background. An event that can't start the pipeline after three retries waits in an SQS dead-letter queue, and a duplicate event is skipped by a conditional write.
3. **Transcode:** MediaConvert creates adaptive HLS (360p, 720p, 1080p), an audio track and a thumbnail. The instructor sees the transcode percentage live.
4. **Subtitles:** Transcribe detects the spoken language and uses the instructor's custom vocabulary; a Lambda cleans the transcript and publishes subtitles in that language.
5. **Translate:** a Map state translates the subtitles into the other four languages, up to five at once. Amazon Bedrock handles any language Amazon Translate doesn't support.
6. **Check:** the safety result is recorded, and any flagged moments wait for the instructor to confirm before publishing.
7. **Draft:** a Lambda asks ClipSensei to draft the questions, key ideas and lesson plan.
8. **Draft ready:** an event on the custom EventBridge bus tells the Notify Lambda to email the instructor and ring the in-app bell (see events and operations).

Every step writes the lesson's status to DynamoDB, and the outputs (HLS, audio, VTT subtitles, transcript) land in the processed-media bucket. The instructor can reprocess a lesson (redraft, or re-transcribe after fixing subtitles), which re-enters the same state machine and skips the steps it doesn't need. Only a failed transcode fails the run and raises an alarm; a failed subtitle, translation or draft step keeps the lesson and lets the instructor retry.

### Events and operations

![StreamDojo events and operations: an EventBridge bus feeds the Notify Lambda (SES email, in-app bell) and the Cleanup Lambda (S3, DynamoDB, CloudFront invalidation); CloudWatch alarms and AWS Budgets alert by email through a KMS-encrypted SNS topic](docs/architecture/streamdojo-3-operations.png)

**How it works** (numbers match the badges):

1. **API events:** the videos, instructor and marking functions publish *published*, *rejected*, *practice completed*, *belt awarded* and *deleted* events to StreamDojo's custom EventBridge bus.
2. **Draft ready:** the pipeline's draft-lesson function publishes *draft ready* to the same bus.
3. **Notify:** one rule sends all six event types to the Notify Lambda, which looks up who to tell in Cognito, adds an in-app bell item for each person in DynamoDB, and emails instructors through SES.
4. **Clean up:** a second rule sends *deleted* events to the Cleanup Lambda, which removes the lesson's rows from both tables, its files from both buckets, and its cached copies from CloudFront.
5. **Alarm:** CloudWatch alarms (failed pipeline runs, dead-letter messages, API 5xx errors, Lambda errors, Bedrock throttling) publish to an SNS topic encrypted with a customer-managed KMS key, which emails the on-call address.
6. **Cost alert:** AWS Budgets emails at 80% of actual and 100% of forecast monthly spend.

Events that can't be delivered after retries wait in a dead-letter queue per rule, never lost. Because features react to events instead of calling each other, a new reaction (a stats update, a Slack message) is one more rule, with no change to the code that raised the event.

| Layer | AWS services | Role |
|---|---|---|
| Front door | Route 53, ACM, CloudFront, Cognito | One HTTPS address, streamdojo.cloudclub.io, for the site (`/`), API (`/api`) and video (`/media`) with security headers (CSP, HSTS); PKCE sign-in; groups are roles |
| API | API Gateway, Lambda (Python 3.12, arm64) | Catalogue, practice, reviews, gradings, instructor review, subtitles and vocabulary, insights, leaderboard, notifications, **Live Dojo** |
| Live Dojo | Amazon Transcribe streaming (WebSocket from the browser), Lambda, Bedrock, DynamoDB (TTL) | Listens along to the class, suggests questions (including learners' spoken ones), marks live answers, builds the class quiz |
| Video pipeline | S3, EventBridge, Step Functions, MediaConvert, Rekognition, Transcribe, Translate | Upload → HLS → safety check → subtitles (any spoken language, versioned) → ClipSensei's draft; re-process on demand |
| ClipSensei | Amazon Bedrock, Claude Haiku 4.5 via an EU inference profile | Drafts lessons, notes and lesson plans, checks subtitle lines, translates what Translate can't, marks answers (also live), writes grading verdicts and instructor summaries |
| Events | EventBridge custom bus, SQS dead-letter queues, SES | Draft ready, published, rejected, belt awarded → in-app bell and email |
| Data | DynamoDB (on-demand, point-in-time recovery), S3 (private, encrypted) | Lessons, schedules, attempts, belts and stats; video, thumbnails, subtitles |

The data model, every access pattern and the trade-offs are in [`docs/data-model.md`](docs/data-model.md).

The static diagrams are one editable [draw.io](https://www.drawio.com) file, [`docs/architecture/streamdojo.drawio`](docs/architecture/streamdojo.drawio) (four pages, official AWS icons). The interactive page and the older diagrams are generated from code in [`docs/architecture/aws_diagrams.py`](docs/architecture/aws_diagrams.py).

## Design decisions

| Decision | Why | Alternative rejected |
|---|---|---|
| **Serverless throughout** | Almost no cost when idle; scales with a class; nothing to patch | Containers on ECS: always-on cost for a spiky workload |
| **Step Functions for the pipeline** | Every stage is visible, retried and timed; the safety check runs while the video transcodes, and translations run in parallel | Chained Lambdas: harder to retry and to show progress |
| **Direct uploads to S3** | Videos up to 2 GB never touch Lambda or API Gateway | Upload through the API: payload limits and extra cost |
| **One CloudFront address** | No CORS between the site, API and video (only the direct S3 upload needs a CORS rule), one certificate, and S3 stays private behind Origin Access Control | Separate domains for site, API and media |
| **Answer keys in their own table** | IAM, not application code, keeps answers from learners | One table: IAM can't restrict by sort key |
| **Claude Haiku 4.5, EU inference profile** | Fast and cheap enough to mark every answer; requests stay in the EU | A larger model: slower and several times the cost per answer |
| **Evidence-checked marking** | A mark only counts if its quoted evidence is really in the answer | Trusting the model's verdict: invented evidence goes unnoticed |
| **EventBridge business events** | New reactions (bell, email, stats) plug in without touching the code that raised the event | Direct calls between functions |
| **AWS SAM** | Concise serverless resources on CloudFormation | CDK or Terraform first (a Terraform version is planned) |
| **Plain HTML, CSS and JavaScript** | No build step; the focus is the cloud architecture | React (planned) |
| **Browser streams audio straight to Transcribe** | No audio through Lambda or API Gateway (which can't hold a WebSocket open for an hour); the browser gets a 5-minute signed address, never AWS keys | A Lambda or container relaying audio: always-on cost and a hop that adds delay |
| **Live Dojo by polling** | 10-20 learners every 2.5 s is cheap and robust; reuses the marking function | API Gateway WebSockets: more moving parts for a small class (the upgrade path) |
| **S3 lifecycle rules by access pattern** | Originals are read once, so they move to Standard-IA at 60 days and Glacier at 180; streamed lessons use Intelligent-Tiering, never Glacier, so playback stays instant | One rule for every bucket: Glacier would break playback |
| **Scanners gate the deploy** | A secret, a vulnerable package or a risky template setting stops the release, not a person's memory | Scanning only on a schedule: problems are already live |

## Security

- **Identity:** Cognito with authorization code + PKCE; tokens kept in session storage. API Gateway rejects requests without a valid token, and role-specific routes check the caller's group.
- **Least privilege:** every function has its own IAM policy. Learner-facing functions can't read answer keys. Bedrock access is limited to Anthropic models through the configured EU inference profile.
- **Private storage:** every bucket blocks public access and is encrypted at rest. CloudFront can read only the player files; uploads, audio and raw transcripts stay private. Plain-HTTP requests to media are denied.
- **AI safety:** structured output at temperature 0, evidence checks on every mark, low-confidence marks flagged for a human, and ClipSensei's instructor summary never sees names or answers.
- **Content safety:** Rekognition checks every upload; flagged moments must be confirmed by the instructor before publishing.
- **No stored keys:** GitHub Actions deploys through OIDC roles limited to this repository's `main` branch.
- **Security headers on every response** (site, API and video): a strict Content-Security-Policy (scripts only from StreamDojo and a hash-pinned hls.js; connections only to the API, Cognito and S3; no framing), HSTS for a year, nosniff, a strict referrer policy and a Permissions-Policy.
- **Encrypted alerts:** a customer-managed KMS key (with rotation) for the alerts topic.
- **Reporting a vulnerability:** see [`SECURITY.md`](SECURITY.md) (private vulnerability reporting is on).

## DevSecOps pipeline

![DevSecOps pipeline: the checks and security jobs must both pass before an OIDC deploy to AWS, then OWASP ZAP scans the live site](docs/architecture/streamdojo-4-cicd.png)

Security is part of every push, not a review at the end. **Nothing reaches AWS unless the tests and every pre-deploy security scan pass;** OWASP ZAP then scans the live site after each deploy.

**How it works** (numbers match the badges):

1. **Push** to `main`.
2. **Two jobs run in parallel:** (2a) *checks*, with `cfn-lint` and 294 unit tests, and (2b) *security*, with Gitleaks, Bandit, Checkov, pip-audit and an SBOM.
3. **Both must pass** before the *deploy* job starts.
4. **Assume role (OIDC):** the deploy job gets short-lived credentials for a GitHub deploy role that trusts only this repository's `main` branch. No AWS keys are stored.
5. **`sam deploy`:** CloudFormation updates the `streamdojo-dev` stack using its own, separate execution role.
6. **Publish site:** the website is copied to S3 and CloudFront's cache is invalidated.
7. **Scan live site:** the *dast* job runs an OWASP ZAP baseline scan against the live site.

Branch protection, push protection, CodeQL and Dependabot are always on in GitHub. Pull requests run *checks* and *security* with no AWS access.

| Practice | Tool | What it catches | When |
|---|---|---|---|
| **Secrets scanning** | Gitleaks (whole git history) + GitHub push protection | AWS keys or tokens committed by mistake; push protection blocks them before they reach GitHub | Every push |
| **SAST** (static code analysis) | Bandit (Python) + GitHub CodeQL (Python and JavaScript) | Unsafe calls, injection, insecure URLs, DOM risks | Every push |
| **SCA** (third-party vulnerabilities) | pip-audit + Dependabot alerts and security updates | Packages with known CVEs; Dependabot opens the fix as a pull request | Every push + continuously |
| **IaC scanning** | Checkov on `template.yaml` | IAM wildcards, unencrypted storage, missing logging, over-open settings | Every push |
| **SBOM** | Syft (SPDX), attached to every run | An exact "ingredients list" of what shipped, to check against new CVEs | Every push |
| **DAST** | OWASP ZAP baseline against the live site | Missing headers, cookie and redirect issues | After every deploy |
| **Supply chain** | Every GitHub Action pinned to a commit SHA; Dependabot keeps pins current | A hijacked action tag changing what runs | Every push + weekly |
| **Branch protection** | GitHub ruleset on `main` | Force pushes, deletion, merging without passing checks | Always |

**Accepted risks are written down.** Every Checkov finding that's a deliberate choice (for example, no VPC for Lambdas: it would add a NAT Gateway at ~£30/month for nothing private to reach) is listed in [`.checkov.yaml`](.checkov.yaml) with its reason and the roadmap step that revisits it. Anything not in that list fails the pipeline. Tests in [`tests/test_pipeline.py`](tests/test_pipeline.py) fail if a scanner is removed, an action is unpinned or a skip has no reason.

## Operations

- **CI/CD:** pull requests run the tests, `cfn-lint` and the security scans with no AWS access. Pushes to `main` run them, then `sam validate`, `sam build` and `sam deploy`, publish the website, invalidate the CloudFront cache and DAST-scan the result.
- **Observability:** structured JSON logs, X-Ray tracing on every function and the API, and a CloudWatch dashboard.
- **Alarms** (email via SNS): failed pipeline runs, dead-letter queue messages, API 5xx errors, Lambda errors and Bedrock throttling.
- **Budget:** an AWS Budget alerts at 80% of actual and 100% of forecast monthly spend.
- **Tests:** 319 tests cover every Lambda function with fake AWS clients, the SAM template's security settings, the pipeline's security rules, and the frontend (every page script must parse as a browser module; no browser pop-ups).

## Disaster recovery

*Designed, not yet built.* StreamDojo runs in one Region (London, eu-west-2). This is the plan for surviving the loss of that Region, and why it's this plan.

**Start from the business, not the technology.** A learning platform is not a bank: if it's down for a few hours, learners practise later and spaced reviews simply wait a day. Losing data is worse than downtime, because learners' progress, belts and the instructors' reviewed questions took real effort. So the targets are:

| Objective | Target | Why |
|---|---|---|
| **RPO** (how much data we may lose) | about 1 hour | progress and reviewed questions are the valuable part |
| **RTO** (how long we may be down) | under 4 hours | nobody's safety or money depends on it; a live class can move to another day |

**What already protects StreamDojo inside one Region**

- **DynamoDB point-in-time recovery** on both tables: restore to any second in the last 35 days. This covers the most likely disaster, a bug or a mistake that deletes or corrupts data.
- **Versioned original uploads** (kept 30 days after replacement or deletion), so a lesson can always be processed again.
- **Everything else is code:** the whole stack redeploys from `template.yaml`, and the website from Git.
- **Serverless and Multi-AZ by default:** Lambda, API Gateway, DynamoDB and S3 already survive the loss of an Availability Zone. That's high availability, not disaster recovery: it doesn't help if the Region is lost.

**The four AWS strategies, applied to StreamDojo**

| Strategy | What it would mean here | RPO / RTO | Extra cost |
|---|---|---|---|
| **Backup and restore** | S3 Cross-Region Replication of uploads and media to Ireland (eu-west-1); AWS Backup copies DynamoDB to Ireland every hour; on failover, deploy the stack there and restore | about 1 hour / a few hours | storage only: a few pounds a month |
| **Pilot light** | as above, plus DynamoDB global tables and the stack already deployed in Ireland but receiving no traffic; Route 53 fails over | seconds / under an hour | low: serverless costs almost nothing while idle |
| **Warm standby** | pilot light, but serving a little real traffic so it's proven to work | seconds / minutes | low to medium |
| **Multi-site active/active** | both Regions serve learners at once | near zero / near zero | high, and DynamoDB writes from two Regions need conflict rules |

The first three are *active/passive* (one Region serves, the other waits); the last is *active/active*.

**The choice: backup and restore first, then pilot light.** Backup and restore meets both targets for a few pounds a month, so that's the first step. Pilot light is the upgrade if StreamDojo is ever sold to schools with a contractual uptime target. Because the platform is serverless, a dormant second stack costs almost nothing, which makes pilot light unusually cheap here. Active/active isn't worth the cost and complexity for a learning platform.

**Gaps to close first** (whichever strategy is chosen)

- **Cognito users can't be replicated to another Region.** After a Region loss, learners would need new accounts. The fix: export users on a schedule, or move sign-in to a provider that is already multi-Region.
- **The tables and buckets have no `DeletionPolicy: Retain`,** so deleting the CloudFormation stack would delete the data with it. This is a one-line fix per resource, and the first thing to do.
- **The processed-media bucket isn't versioned** (Cross-Region Replication needs versioning). Everything in it can be rebuilt by running the pipeline again on the originals, so it's lower risk.
- **A plan that has never been tested is a guess:** the build would include a scripted drill that restores into Ireland, times it, and records the real RTO and RPO here.

## Cost

Almost no fixed cost: when nobody's using it, StreamDojo costs a few dollars a month (a KMS key, the dashboard and alarms). Everything else is pay-per-use. Storage gets cheaper as it ages: S3 lifecycle rules move original uploads to Standard-IA and then Glacier, lessons nobody is watching drop to a cheaper Intelligent-Tiering tier, and half-finished uploads are cleaned up after 7 days.

<details>
<summary><b>Cost to process one 10-minute lesson</b> (about $2)</summary>

<br>

Indicative AWS list prices; London is slightly higher.

| Step | Roughly |
|---|---|
| MediaConvert: 3 HLS renditions + audio | ~$0.40 |
| Rekognition safety check | ~$1.00 |
| Transcribe (subtitles, language detected) | ~$0.24 |
| Translate into 4 languages | ~$0.50 |
| Bedrock: draft the questions | < $0.01 |
| **Total** | **about $2** |

Marking one learner answer with Claude Haiku 4.5 costs well under a cent. Listening along to a live class costs roughly $0.60-1.50 per hour (Transcribe streaming, priced per second, plus a few ClipSensei calls). The biggest levers if costs grow: make the safety check optional for trusted instructors and translate only the languages a course needs.

</details>

## Challenges and what I learned

- **AI that could invent evidence.** A language model can confidently "quote" words the learner never wrote. A better prompt wasn't enough on its own: code now checks every quote against the answer, and anything it can't verify is marked *uncertain* for a human.
- **Retries that inflated progress.** Pressing "Try again" was counting towards progress and the review schedule. Only first, counted attempts now move a learner forward, which made the instructor's insights trustworthy.
- **Alarms that couldn't alert.** CloudWatch alarms can't publish to an SNS topic encrypted with the AWS-managed key, so the alerts topic now uses a customer-managed KMS key.
- **Keyless deploys that broke.** GitHub moved to immutable OIDC subject claims (with owner and repository IDs). Matching them in the deploy role fixed deployments and means a recreated repository with the same name can't deploy.
- **Starting the pipeline exactly once.** S3 events can be delivered more than once, so the workflow checks whether a lesson is already processing before doing any work.
- **A test fake that was kinder than DynamoDB.** Live Dojo's instructor screen asked DynamoDB for keys that "begin with" an empty string; my fake allowed it, the real service rejects it. The fake is now as strict as DynamoDB.
- **A Content-Security-Policy that would have broken uploads.** Uploads go straight from the browser to S3, so S3 had to be an allowed connection. Reading the code before writing the policy caught it before it shipped.
- **Languages are harder than translation.** A Galician film was transcribed as Spanish, and the subtitle check then "corrected" good Galician into Spanish. Fixes: choose the spoken language, Claude for languages Translate lacks, and a check that never converts a neighbouring language.
- **Scanners have dependencies too.** Auditing the test tools and the scanners as one install failed when Dependabot updated boto3. Each is now audited separately; the scanners never ship, so their findings are reported, not blocking.

## Run it yourself

<details>
<summary><b>Prerequisites, deployment and tear-down</b></summary>

<br>

**You'll need:** an AWS account with Bedrock access to Claude Haiku 4.5 in your region, the AWS CLI and SAM CLI, Python 3.12, and a fork of this repository.

**1. Create the deploy roles (once per account).** This lets GitHub Actions deploy without access keys.

```bash
aws cloudformation deploy \
  --template-file bootstrap/github-oidc-role.yaml \
  --stack-name streamdojo-github-oidc \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides SubjectPrefix="repo:<owner>@<owner-id>/<repo>@<repo-id>" CreateOIDCProvider=true
```

Use `CreateOIDCProvider=false` if the account already has a GitHub OIDC provider. Find your subject prefix with `gh api repos/<owner>/<repo>/actions/oidc/customization/sub`.

**2. Add the repository secrets:**

| Secret | Value |
|---|---|
| `AWS_DEPLOY_ROLE_ARN` | The bootstrap stack's `GitHubDeployRoleArn` output |
| `AWS_CFN_EXEC_ROLE_ARN` | The bootstrap stack's `CloudFormationExecutionRoleArn` output |
| `ALERT_EMAIL` | Where alarms and budget alerts go |
| `EDUCATOR_EMAIL_FROM` | Optional: sender address for instructor emails |

**3. Push to `main`.** The pipeline tests, deploys and publishes the website. The stack's `SiteUrl` output is your StreamDojo address. Confirm the SNS subscription email so alerts reach you.

**4. Create demo accounts (optional).** Reviewer accounts at `example.com` with strong random passwords, printed only in your terminal:

```bash
bash scripts/create_demo_accounts.sh
```

**Instructor emails (optional).** Set `EDUCATOR_EMAIL_FROM` to an address you own and deploy; SES sends it a verification link. While the account is in the SES sandbox, verify each recipient too, or request production access. Without the secret, instructors still get in-app notifications.

**Run the tests:**

```bash
pip install -r requirements-dev.txt
pytest -q
```

**Tear it down:** empty the website, media and upload buckets, then:

```bash
sam delete --stack-name streamdojo-dev --region eu-west-2
```

</details>

<details>
<summary><b>Project layout</b></summary>

<br>

```text
template.yaml            the whole application (AWS SAM)
statemachine/            the video pipeline (Step Functions)
src/<function>/          one folder per Lambda function (17)
web/                     the website: plain HTML, CSS and JavaScript
tests/                   pytest suite (+ tests/web for frontend tests)
bootstrap/               one-off GitHub OIDC deploy roles
scripts/                 demo accounts, terminal upload, leaderboard backfill
docs/                    data model and architecture diagrams (drawn as code)
SECURITY.md, .checkov.yaml  security policy and the accepted-risk register
.github/workflows/       CI/CD pipeline
```

</details>

## Limitations

This version is deliberately scoped:

- **One instructor team per deployment;** there's no separation between schools or instructors yet.
- **Demo navigation:** one account can switch between Instructor and Learner to show every journey.
- **Listening along is English only for now** (UK, US or Australian accent) and needs **Chrome or Edge on a computer** (tab audio sharing), and the transcript has no speaker names yet, so ClipSensei spots learners' questions from how they're phrased.
- **Video URLs aren't signed yet:** sign-in protects the app, but not the stream URLs themselves (signed cookies are next on the roadmap).

## Roadmap

- [x] **Instructor role:** Creator and Educator merged into one Instructor area
- [x] **Live Dojo:** questions during a live class, marked live
- [x] **DevSecOps:** secrets, SAST, SCA, IaC and DAST scans gating every deploy; SBOM; security headers
- [x] **Live Dojo listens along:** the Meet/Zoom tab's audio straight to Amazon Transcribe streaming; ClipSensei suggests key-topic questions and picks up learners' spoken questions (typed as a fallback)
- [x] **Class quiz from the live class:** ClipSensei curates saved, learners' and key-topic questions; the instructor publishes; learners practise afterwards
- [ ] **Class quizzes into spaced repetition** (today they're practised on demand), and speaker labels so ClipSensei knows who asked
- [ ] **Class recordings become lessons:** a Zoom "recording completed" webhook starts the pipeline automatically
- [ ] **Two editions from one codebase:** a School edition (review before publishing, safety checks, language tools, lesson plans) and a Creator edition (publish straight away, Live Dojo first)
- [ ] **ClipSensei sees the frames,** not just the words, and a measurement set that scores its drafts against real teachers' plans
- [ ] **Learners' own sign-in** and course invite links
- [ ] **Protect the videos:** CloudFront signed cookies after sign-in, then AES-128 encrypted HLS
- [x] **Custom domain:** streamdojo.cloudclub.io (Route 53 subdomain delegated from the cloudclub.io account, ACM certificate in us-east-1, TLS 1.2+)
- [ ] **Disaster recovery** ([designed](#disaster-recovery)): `DeletionPolicy: Retain`, S3 Cross-Region Replication and AWS Backup copies to Ireland, a timed recovery drill; pilot light later
- [x] **S3 lifecycle rules:** originals to Standard-IA (60 days) and Glacier (180 days); streamed media to Intelligent-Tiering
- [ ] **Optimizations:** Bedrock prompt caching, Lambda Power Tuning
- [ ] **Multi-tenancy:** a separate space per instructor or school
- [ ] **Terraform version** alongside SAM
- [ ] **Search across lessons** (RAG over transcripts) and a React frontend
- [ ] **Future consideration:** multi-DRM through a SPEKE key provider, once there's paid content to protect

---

<div align="center">

Built by [@morithii](https://github.com/morithii).<br>
Questions and feedback are welcome through [GitHub issues](https://github.com/morithii/streamdojo/issues).

</div>
