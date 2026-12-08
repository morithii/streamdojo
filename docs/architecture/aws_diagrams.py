"""StreamDojo architecture diagrams in the style of AWS reference architectures:
official AWS icons, AWS Cloud and Region boundaries, hand-placed layout, straight arrows and numbered steps.

Re-generate (needs matplotlib and the `diagrams` package, used here only for its official icon files):
    pip install matplotlib diagrams
    python docs/architecture/aws_diagrams.py
Writes streamdojo-architecture.png and streamdojo-devsecops.png next to this file.
"""
import os
from pathlib import Path

import diagrams
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Circle

HERE = Path(__file__).parent
ICONS = Path(os.path.dirname(diagrams.__file__)).parent / "resources"
FONT = "DejaVu Sans"
INK, MUTED, LINE = "#232f3e", "#5f6b7a", "#545b64"
TEAL, ORANGE, PURPLE, PINK, GREEN = "#0f8b8d", "#d86613", "#7d4dd2", "#c7215d", "#3b8a3e"


def canvas(w, h):
    fig = plt.figure(figsize=(w, h), dpi=160)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, w); ax.set_ylim(0, h); ax.axis("off")
    return fig, ax


def icon(ax, path, x, y, label="", size=0.78, sub=""):
    img = plt.imread(ICONS / path)
    ax.imshow(img, extent=(x - size / 2, x + size / 2, y - size / 2, y + size / 2), zorder=4, interpolation="lanczos")
    if label:
        ax.text(x, y - size / 2 - 0.12, label, ha="center", va="top", fontsize=9.6, weight="bold", color=INK, family=FONT, zorder=5)
    if sub:
        ax.text(x, y - size / 2 - 0.36, sub, ha="center", va="top", fontsize=8.2, color=MUTED, family=FONT, zorder=5,
                linespacing=1.25)


def group(ax, x0, y0, x1, y1, title, edge, fill="none", dashed=False, title_color=None, lw=1.4):
    ax.add_patch(FancyBboxPatch((x0, y0), x1 - x0, y1 - y0, boxstyle="round,pad=0,rounding_size=0.08",
                                facecolor=fill, edgecolor=edge, lw=lw, ls=(0, (5, 3)) if dashed else "-", zorder=1))
    ax.text(x0 + 0.15, y1 - 0.12, title, ha="left", va="top", fontsize=10.5, weight="bold",
            color=title_color or edge, family=FONT, zorder=2)


def arrow(ax, points, color=LINE, label=None, at=None, lw=1.6, dashed=False, two_way=False):
    xs, ys = zip(*points)
    style = (0, (4, 3)) if dashed else "-"
    ax.plot(xs[:-1] + (xs[-1],), ys[:-1] + (ys[-1],), color=color, lw=lw, ls=style, zorder=3, solid_capstyle="round")
    ax.annotate("", xy=points[-1], xytext=points[-2], zorder=3,
                arrowprops=dict(arrowstyle="-|>", color=color, lw=lw, mutation_scale=13, shrinkA=0, shrinkB=0))
    if two_way:
        ax.annotate("", xy=points[0], xytext=points[1], zorder=3,
                    arrowprops=dict(arrowstyle="-|>", color=color, lw=lw, mutation_scale=13, shrinkA=0, shrinkB=0))
    if label:
        ax.text(*at, label, ha="center", va="center", fontsize=8.2, color=color, family=FONT, zorder=6,
                bbox=dict(facecolor="white", edgecolor="none", pad=1.5))


def step(ax, n, x, y, color=INK):
    ax.add_patch(Circle((x, y), 0.19, facecolor=color, edgecolor="white", lw=1.2, zorder=7))
    ax.text(x, y - 0.01, str(n), ha="center", va="center", fontsize=9.5, weight="bold", color="white", family=FONT, zorder=8)


def legend(ax, x, y, items, width):
    for n, (title, text, color) in enumerate(items, start=1):
        step(ax, n, x + 0.2, y, color)
        ax.text(x + 0.5, y + 0.11, title, ha="left", va="center", fontsize=9.8, weight="bold", color=INK, family=FONT)
        ax.text(x + 0.5, y - 0.12, text, ha="left", va="top", fontsize=8.6, color=MUTED, family=FONT, linespacing=1.3, wrap=True)
        y -= 1.12


# =====================================================================================================
# 1. Architecture
# =====================================================================================================
def architecture():
    W, H = 25.0, 14.0
    fig, ax = canvas(W, H)
    ax.text(0.5, H - 0.45, "StreamDojo  |  serverless video learning with ClipSensei", ha="left", va="center",
            fontsize=19, weight="bold", color=INK, family=FONT)
    ax.text(0.5, H - 0.9, "Reference architecture  ·  AWS eu-west-2 (London)  ·  everything deployed by one AWS SAM template",
            ha="left", va="center", fontsize=11, color=MUTED, family=FONT)

    # People (outside AWS)
    icon(ax, "onprem/client/users.png", 1.1, 9.4, "Instructors", 0.9, "upload, review,\nrun Live Dojo")
    icon(ax, "onprem/client/users.png", 1.1, 6.4, "Learners", 0.9, "watch, answer,\nreview, live class")

    # AWS Cloud + Region
    group(ax, 2.3, 0.45, 19.6, 12.85, "AWS Cloud", INK, lw=1.8)
    group(ax, 2.55, 0.65, 19.4, 12.4, "Region  eu-west-2", TEAL, dashed=True)

    # ---- Edge & identity
    group(ax, 2.8, 6.0, 5.4, 12.0, "Edge & identity", "#8c8c8c", fill="#f7f8f9", title_color=INK)
    icon(ax, "aws/network/cloudfront.png", 4.1, 10.5, "CloudFront", sub="/  ·  /api  ·  /media\nCSP · HSTS headers")
    icon(ax, "aws/security/cognito.png", 4.1, 7.6, "Cognito", sub="sign-in (PKCE)\ninstructors · learners")

    # ---- Application (API)
    group(ax, 5.8, 6.0, 13.0, 12.0, "Application", "#8c8c8c", fill="#f7f8f9", title_color=INK)
    icon(ax, "aws/storage/simple-storage-service-s3.png", 7.0, 10.5, "Website", sub="S3 · HTML/CSS/JS")
    icon(ax, "aws/network/api-gateway.png", 7.0, 7.6, "API Gateway", sub="REST · Cognito\nauthorizer")
    group(ax, 8.4, 6.3, 12.75, 11.6, "AWS Lambda  ·  Python 3.12 · arm64", ORANGE, fill="#fff8f1")
    icon(ax, "aws/compute/lambda.png", 9.2, 10.55, size=0.7)
    fns = [("catalogue", "courses"), ("learn", "practice · reviews"), ("marking", "ClipSensei marks"),
           ("Live Dojo", "live class (in marking)"), ("grading", "belts"), ("instructor", "review · publish · plans"),
           ("subtitles", "edit · vocabulary"), ("insights", "recall · leaderboard"), ("videos", "presigned upload"),
           ("notifications", "in-app bell")]
    for i, (name, what) in enumerate(fns):
        col, row = divmod(i, 5)
        tx, ty = 9.85 + col * 1.5 if col == 0 else 9.85 + 1.55, 10.85 - row * 0.86
        tx = 9.75 if col == 0 else 11.25
        ax.text(tx, ty if col == 0 else ty, name, ha="left", va="center", fontsize=9, weight="bold", color=INK, family=FONT, zorder=5)
        ax.text(tx, ty - 0.27, what, ha="left", va="center", fontsize=7.8, color=MUTED, family=FONT, zorder=5)

    # ---- Data & AI
    group(ax, 13.4, 6.0, 19.15, 12.0, "Data & AI", "#8c8c8c", fill="#f7f8f9", title_color=INK)
    icon(ax, "aws/database/dynamodb.png", 14.7, 10.5, "App table", sub="lessons · progress\nlive sessions (TTL)")
    icon(ax, "aws/database/dynamodb.png", 14.7, 7.6, "Answer keys", sub="separate table,\nIAM-isolated")
    icon(ax, "aws/ml/bedrock.png", 17.6, 9.05, "Amazon Bedrock", 0.95, "Claude Haiku 4.5\n= ClipSensei (EU profile)")

    # ---- Video pipeline
    group(ax, 2.8, 2.95, 19.15, 5.6, "Video pipeline  ·  event-driven", PURPLE, fill="#faf7ff")
    icon(ax, "aws/storage/simple-storage-service-s3.png", 4.1, 4.15, "Uploads", sub="S3 · private")
    icon(ax, "aws/integration/eventbridge.png", 6.1, 4.15, "EventBridge", sub="Object Created")
    icon(ax, "aws/integration/step-functions.png", 8.1, 4.15, "Step Functions", sub="process-video")
    icon(ax, "aws/media/elemental-mediaconvert.png", 10.1, 4.15, "MediaConvert", sub="HLS 360-1080p")
    icon(ax, "aws/ml/rekognition.png", 11.85, 4.15, "Rekognition", sub="safety check")
    icon(ax, "aws/ml/transcribe.png", 13.6, 4.15, "Transcribe", sub="any language\n+ vocabulary")
    icon(ax, "aws/ml/translate.png", 15.35, 4.15, "Translate", sub="(+ Claude)")
    icon(ax, "aws/compute/lambda.png", 17.6, 4.15, "ClipSensei drafts", sub="questions · notes\nlesson plan")

    # ---- Media, notifications & operations
    group(ax, 2.8, 0.85, 19.15, 2.65, "Operations, media & notifications", PINK, fill="#fff6f9")
    small = 0.56
    for path, x, name, what in [
            ("aws/management/cloudwatch.png", 4.1, "CloudWatch", "dashboard · X-Ray"),
            ("aws/management/cloudwatch-alarm.png", 5.75, "5 alarms", "errors · DLQ · Bedrock"),
            ("aws/integration/simple-notification-service-sns.png", 7.4, "SNS alerts", "KMS-encrypted"),
            ("aws/cost/budgets.png", 8.8, "Budget", "80% · 100% forecast"),
            ("aws/storage/simple-storage-service-s3.png", 10.1, "Media bucket", "HLS · subtitles"),
            ("aws/integration/simple-queue-service-sqs.png", 12.0, "SQS", "dead-letter queues"),
            ("aws/engagement/simple-email-service-ses.png", 13.8, "SES", "instructor emails"),
            ("aws/compute/lambda.png", 15.7, "notify", "who gets told"),
            ("aws/integration/eventbridge.png", 17.6, "Event bus", "business events")]:
        icon(ax, path, x, 2.0, size=small)
        ax.text(x, 1.6, name, ha="center", va="top", fontsize=8.8, weight="bold", color=INK, family=FONT, zorder=5)
        ax.text(x, 1.33, what, ha="center", va="top", fontsize=7.8, color=MUTED, family=FONT, zorder=5)

    # ---- Arrows (straight, never through a label)
    ax.plot([1.6, 2.0], [9.5, 9.5], color=TEAL, lw=1.6, zorder=3)
    ax.plot([1.6, 2.0, 2.0], [6.4, 6.4, 10.35], color=TEAL, lw=1.6, zorder=3)
    arrow(ax, [(2.0, 10.35), (3.65, 10.35)], TEAL)                              # people -> CloudFront
    arrow(ax, [(4.55, 10.6), (6.55, 10.6)], TEAL)                               # CloudFront -> website
    arrow(ax, [(4.55, 10.25), (5.6, 10.25), (5.6, 7.6), (6.55, 7.6)], TEAL)     # CloudFront /api -> API Gateway
    arrow(ax, [(4.1, 8.0), (4.1, 9.3)], TEAL, dashed=True, two_way=True)        # Cognito <-> sign-in
    arrow(ax, [(7.45, 7.6), (8.4, 7.6)], TEAL)                                  # API Gateway -> Lambda
    arrow(ax, [(12.75, 10.5), (14.25, 10.5)], LINE)                              # Lambda -> app table
    arrow(ax, [(12.75, 7.6), (14.25, 7.6)], LINE)                                # Lambda -> answer keys
    arrow(ax, [(12.75, 9.05), (17.1, 9.05)], PURPLE)                            # Lambda -> Bedrock
    ax.plot([0.62, 0.35, 0.35], [9.4, 9.4, 4.15], color=ORANGE, lw=1.6, zorder=3)
    arrow(ax, [(0.35, 4.15), (3.7, 4.15)], ORANGE)                              # instructors upload -> S3
    for x0, x1 in [(4.5, 5.7), (6.5, 7.7), (8.5, 9.7), (15.75, 17.2)]:
        arrow(ax, [(x0, 4.15), (x1, 4.15)], ORANGE)
    arrow(ax, [(17.6, 4.6), (17.6, 5.85), (18.4, 5.85), (18.4, 9.05), (18.1, 9.05)], PURPLE)   # drafts -> Bedrock
    arrow(ax, [(18.05, 4.15), (18.75, 4.15), (18.75, 10.5), (15.15, 10.5)], ORANGE)  # drafts -> app table
    arrow(ax, [(10.1, 3.18), (10.1, 2.3)], ORANGE)                              # MediaConvert -> media bucket
    arrow(ax, [(17.6, 2.98), (17.6, 2.3)], PINK)                                # draft ready -> event bus
    arrow(ax, [(17.3, 2.0), (16.0, 2.0)], PINK)                                 # bus -> notify
    arrow(ax, [(15.4, 2.0), (14.1, 2.0)], PINK)                                 # notify -> SES
    arrow(ax, [(4.4, 2.0), (5.45, 2.0)], LINE, dashed=True)                     # metrics -> alarms
    arrow(ax, [(6.05, 2.0), (7.1, 2.0)], LINE, dashed=True)                     # alarms -> SNS

    # Numbered steps
    step(ax, 1, 2.55, 4.55, ORANGE)
    step(ax, 2, 8.1, 5.05, PURPLE)
    step(ax, 3, 17.6, 5.05, PURPLE)
    step(ax, 4, 6.0, 9.95, TEAL)
    step(ax, 5, 16.2, 9.35, PURPLE)
    step(ax, 6, 18.05, 2.65, PINK)

    # Legend
    ax.text(20.1, 12.55, "How it works", ha="left", va="center", fontsize=13, weight="bold", color=INK, family=FONT)
    legend(ax, 20.0, 11.85, [
        ("Upload", "The browser sends the video straight\nto a private S3 bucket (presigned POST).", ORANGE),
        ("Process", "Step Functions: HD video, safety check,\nsubtitles in any language, translations.", PURPLE),
        ("Draft", "ClipSensei drafts questions, teacher\nnotes and a lesson plan to review.", PURPLE),
        ("Learn", "Learners watch through CloudFront\nand answer from memory, or live.", TEAL),
        ("Mark", "ClipSensei marks each key idea with\nquoted evidence; answers stay IAM-isolated.", PURPLE),
        ("Notify", "Business events reach the in-app bell\nand email, with dead-letter queues.", PINK),
    ], 4.5)
    ax.add_patch(FancyBboxPatch((19.95, 3.45), 4.6, 1.6, boxstyle="round,pad=0,rounding_size=0.08",
                                facecolor="#f7f8f9", edgecolor="#d5dbdb", lw=1, zorder=1))
    ax.text(20.15, 4.85, "Shipped by DevSecOps CI/CD", ha="left", va="top", fontsize=9.8, weight="bold", color=INK, family=FONT)
    ax.text(20.15, 4.5, "GitHub Actions over OIDC (no stored keys)\nsecrets · SAST · SCA · IaC scans gate\nevery deploy; DAST on the live site",
            ha="left", va="top", fontsize=8.4, color=MUTED, family=FONT, linespacing=1.35)
    for c, t, y in [(TEAL, "browser traffic", 2.55), (ORANGE, "video pipeline", 2.2), (PURPLE, "ClipSensei (Bedrock)", 1.85),
                    (PINK, "business events", 1.5), (LINE, "data", 1.15)]:
        ax.plot([20.15, 20.75], [y, y], color=c, lw=2.2)
        ax.text(20.9, y, t, ha="left", va="center", fontsize=8.6, color=INK, family=FONT)
    fig.savefig(HERE / "streamdojo-architecture.png", facecolor="white")
    plt.close(fig)


# =====================================================================================================
# 2. DevSecOps pipeline
# =====================================================================================================
def card(ax, x, y, w, h, title, lines, edge, fill="white", title_size=10.5):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=0.08", facecolor=fill,
                                edgecolor=edge, lw=1.6, zorder=2))
    ax.text(x + 0.18, y + h - 0.2, title, ha="left", va="top", fontsize=title_size, weight="bold", color=INK, family=FONT, zorder=5)
    for i, line in enumerate(lines):
        ax.text(x + 0.18, y + h - 0.58 - i * 0.3, line, ha="left", va="top", fontsize=8.6, color=MUTED, family=FONT, zorder=5)


def chip(ax, x, y, w, tool, what, color):
    ax.add_patch(FancyBboxPatch((x, y), w, 0.62, boxstyle="round,pad=0,rounding_size=0.08", facecolor="white",
                                edgecolor=color, lw=1.3, zorder=4))
    ax.add_patch(FancyBboxPatch((x, y), 0.09, 0.62, boxstyle="round,pad=0,rounding_size=0.03", facecolor=color,
                                edgecolor=color, lw=0, zorder=5))
    ax.text(x + 0.25, y + 0.42, tool, ha="left", va="center", fontsize=9.2, weight="bold", color=INK, family=FONT, zorder=6)
    ax.text(x + 0.25, y + 0.18, what, ha="left", va="center", fontsize=7.8, color=MUTED, family=FONT, zorder=6)


def devsecops():
    W, H = 25.0, 10.2
    fig, ax = canvas(W, H)
    ax.text(0.5, H - 0.45, "StreamDojo  |  DevSecOps pipeline", ha="left", va="center", fontsize=19, weight="bold",
            color=INK, family=FONT)
    ax.text(0.5, H - 0.9, "Security on every push: nothing reaches AWS unless the tests AND every security scan pass",
            ha="left", va="center", fontsize=11, color=MUTED, family=FONT)
    BLUE = "#1f6feb"

    # Developer
    icon(ax, "onprem/client/users.png", 1.1, 5.6, "Developer", 0.85, "git push main")

    # GitHub repository (always on)
    group(ax, 2.2, 1.0, 6.6, 8.75, "GitHub repository", INK, fill="#f6f8fa")
    icon(ax, "onprem/vcs/github.png", 4.4, 7.55, size=0.75)
    ax.text(4.4, 6.95, "morithii/streamdojo", ha="center", va="top", fontsize=9, weight="bold", color=INK, family=FONT)
    for i, (tool, what) in enumerate([("Push protection", "blocks secrets before they land"),
                                      ("Secret scanning", "whole history, always on"),
                                      ("CodeQL", "SAST: Python + JavaScript"),
                                      ("Dependabot", "SCA: fix PRs for packages + actions"),
                                      ("Branch ruleset", "no force push or deletion on main")]):
        chip(ax, 2.5, 5.85 - i * 0.92, 3.8, tool, what, BLUE)

    # GitHub Actions
    group(ax, 7.1, 1.0, 16.2, 8.75, "GitHub Actions  ·  every action pinned to a commit SHA", BLUE, fill="#f5f9ff")
    card(ax, 7.45, 6.35, 3.6, 1.75, "checks", ["pytest: 294 tests", "cfn-lint: SAM template"], "#8c8c8c")
    ax.add_patch(FancyBboxPatch((7.45, 1.3), 3.6, 4.7, boxstyle="round,pad=0,rounding_size=0.08", facecolor="white",
                                edgecolor="#8c8c8c", lw=1.6, zorder=2))
    ax.text(7.63, 5.8, "security", ha="left", va="top", fontsize=10.5, weight="bold", color=INK, family=FONT, zorder=5)
    ax.text(7.63, 5.45, "no AWS access · read-only", ha="left", va="top", fontsize=8.2, color=MUTED, family=FONT, zorder=5)
    for i, (tool, what, color) in enumerate([("Gitleaks", "secrets · every commit", PINK),
                                             ("Bandit", "SAST · Python", PURPLE),
                                             ("Checkov", "IaC · template.yaml", ORANGE),
                                             ("pip-audit", "SCA · known CVEs", GREEN),
                                             ("Syft SBOM", "SPDX ingredients list", TEAL)]):
        chip(ax, 7.65, 4.6 - i * 0.72, 3.2, tool, what, color)

    # Gate
    gx, gy = 12.0, 5.2
    ax.add_patch(plt.Polygon([(gx, gy + 0.55), (gx + 0.55, gy), (gx, gy - 0.55), (gx - 0.55, gy)], closed=True,
                             facecolor="#fff7e6", edgecolor=ORANGE, lw=1.6, zorder=4))
    ax.text(gx, gy, "both\npass?", ha="center", va="center", fontsize=8.4, weight="bold", color=INK, family=FONT, zorder=5)
    arrow(ax, [(11.05, 7.2), (12.0, 7.2), (12.0, 5.75)], LINE)
    arrow(ax, [(11.05, 3.65), (12.0, 3.65), (12.0, 4.65)], LINE)
    ax.text(12.15, 4.05, "no: stop", ha="left", va="center", fontsize=8, color="#c0392b", family=FONT)

    card(ax, 13.1, 4.3, 2.8, 1.8, "deploy", ["OIDC: short-lived", "credentials, no keys", "sam deploy"], "#8c8c8c")
    arrow(ax, [(12.55, 5.2), (13.1, 5.2)], TEAL, label="yes", at=(12.82, 5.45))
    card(ax, 13.1, 1.3, 2.8, 2.1, "dast", ["OWASP ZAP baseline", "passive scan of the", "LIVE site, after deploy"], "#8c8c8c")

    # AWS
    group(ax, 16.7, 1.0, 24.5, 8.75, "AWS Cloud  ·  eu-west-2", INK, lw=1.8)
    icon(ax, "aws/security/identity-and-access-management-iam-role.png", 17.9, 6.9, "IAM role", 0.72, "trusts only this\nrepo's main branch")
    icon(ax, "aws/management/cloudformation.png", 20.3, 6.9, "CloudFormation", 0.72, "SAM: whole app\nin one template")
    icon(ax, "aws/network/cloudfront.png", 22.9, 6.9, "CloudFront", 0.72, "website + CSP,\nHSTS headers")
    icon(ax, "aws/management/cloudwatch.png", 17.9, 3.4, "CloudWatch", 0.72, "logs · X-Ray\n5 alarms")
    icon(ax, "aws/integration/simple-notification-service-sns.png", 20.3, 3.4, "SNS", 0.72, "alerts by email\n(KMS-encrypted)")
    icon(ax, "aws/cost/budgets.png", 22.9, 3.4, "Budgets", 0.72, "80% actual\n100% forecast")
    arrow(ax, [(15.9, 5.6), (16.4, 5.6), (16.4, 6.9), (17.5, 6.9)], TEAL)
    arrow(ax, [(18.3, 6.9), (19.9, 6.9)], TEAL)
    arrow(ax, [(20.7, 6.9), (22.5, 6.9)], TEAL)
    arrow(ax, [(23.35, 6.9), (24.2, 6.9), (24.2, 1.25), (16.2, 1.25), (16.2, 2.35), (15.9, 2.35)], PINK,
          label="scan the live site", at=(20.3, 1.25))
    arrow(ax, [(18.3, 3.4), (19.9, 3.4)], LINE, dashed=True)

    # People in
    arrow(ax, [(1.55, 5.6), (2.2, 5.6)], LINE)
    arrow(ax, [(6.6, 7.55), (7.45, 7.55)], LINE, label="every push", at=(7.0, 7.85))
    arrow(ax, [(6.6, 3.0), (7.45, 3.0)], LINE)
    fig.savefig(HERE / "streamdojo-devsecops.png", facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    architecture()
    devsecops()
    print("wrote streamdojo-architecture.png and streamdojo-devsecops.png")
