"""StreamDojo user journeys: one swimlane per role, six steps each, AWS services under every step.

Re-generate:  python docs/architecture/user_journeys.py   -> docs/architecture/streamdojo-user-journeys.png
Needs only matplotlib (pip install matplotlib). Drawn by hand-placed coordinates (not Graphviz) so the
grey hand-off arrows run along the gaps BETWEEN the lanes instead of looping across the boxes.
"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")                      # draw to a file, no window
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

OUT = Path(__file__).with_name("streamdojo-user-journeys.png")

# ---- the content: (title, description lines, AWS services) for each step --------------------------
LANES = [
    {"name": "INSTRUCTOR  -  makes and publishes lessons", "ink": "#b35c00", "edge": "#e7871d", "fill": "#fff4ea", "line": "#f0c9a0",
     "steps": [
        ("1. Upload a lesson", ["video + background, or", "existing .vtt subtitles"], "S3 presigned POST · Cognito (PKCE)"),
        ("2. Watch it process", ["HD video, safety check,", "subtitles in any language"], "Step Functions · MediaConvert\nRekognition · Transcribe · Translate"),
        ("3. Fix the subtitles", ["Lines to check, vocabulary,", "edit while watching"], "Lambda · S3 versions · Bedrock"),
        ("4. Review ClipSensei's draft", ["questions, teacher notes,", "lesson plan (printable)"], "Bedrock (ClipSensei) · answer-keys table"),
        ("5. Publish", ["to a course; redraft or", "move back to draft"], "DynamoDB: DRAFTS → CATALOGUE"),
        ("6. Insights & leaderboard", ["recall per idea, who needs", "help, belts, ClipSensei's note"], "Lambda · DynamoDB counters · Bedrock"),
     ]},
    {"name": "LEARNER  -  watches, recalls, remembers, grades", "ink": "#16766d", "edge": "#2ec4b6", "fill": "#eefaf8", "line": "#a8e3dc",
     "steps": [
        ("1. My courses", ["progress + belt per course"], "CloudFront · Lambda · DynamoDB"),
        ("2. Watch lesson", ["HD video, subtitles in", "several languages"], "CloudFront + OAC · hls.js"),
        ("3. Answer from memory", ["video hidden on purpose"], "active recall"),
        ("4. Marked by ClipSensei", ["✓ per key idea, quoted as evidence", "0-3 dojo stars"], "Lambda · Bedrock · evidence check"),
        ("5. Spaced reviews", ["back in 1 → 3 → 7 → 14 → 30 days", "more points after a longer gap"], "DynamoDB schedule (GSI)"),
        ("6. Belt grading", ["timed exam on the whole course,", "white → black, one belt each"], "Lambda · Bedrock verdict · bell"),
     ]},
    {"name": "LIVE DOJO  -  listens along to a live class (Google Meet, Zoom or in the room)", "ink": "#5b3fa8", "edge": "#8a63d2", "fill": "#f4f0fc", "line": "#cdbff0",
     "steps": [
        ("1. Start & listen", ["join code; share the Meet tab", "with its audio"], "Transcribe streaming · DynamoDB (TTL)"),
        ("2. Questions suggested", ["key topics + learners'", "spoken (or typed) questions"], "Bedrock (ClipSensei) every 5 min"),
        ("3. Ask now", ["60-120 s countdown on", "the server's clock"], "Cognito · API polling every 2.5 s"),
        ("4. Marked live", ["each learner sees only", "their own feedback"], "same ClipSensei marking"),
        ("5. Class results", ["how many got each idea,", "leaderboard if shared"], "Lambda · DynamoDB"),
        ("6. Class quiz", ["built from the whole class;", "practised afterwards"], "Bedrock · answer-keys table"),
     ]},
]

# ---- layout (units are inches) --------------------------------------------------------------------
BOX_W, BOX_H, PITCH, X0 = 3.25, 1.55, 3.7, 2.6        # X0 = centre of the first column
BOX_Y = [12.0, 8.15, 4.3]                               # box centre per lane (instructor, learner, live dojo)
BAND = [(13.55, 10.95), (9.7, 7.05), (5.85, 2.3)]       # lane band top / bottom
LEFT, RIGHT = 0.55, X0 + 5 * PITCH + BOX_W / 2 + 0.3
HANDOFF = "#7a7a7a"

def cx(col):              # x centre of a column (0-based)
    return X0 + col * PITCH

def top(lane):    return BOX_Y[lane] + BOX_H / 2
def bottom(lane): return BOX_Y[lane] - BOX_H / 2

fig = plt.figure(figsize=(RIGHT + 0.6, 14.0), dpi=150)
ax = fig.add_axes([0, 0, 1, 1])
ax.set_xlim(0, RIGHT + 0.6); ax.set_ylim(1.0, 15.0); ax.axis("off")
font = "DejaVu Sans"

ax.text((RIGHT + 0.6) / 2, 14.35, "StreamDojo - user journeys", ha="center", va="center", fontsize=28, family=font)

for lane, spec in enumerate(LANES):
    top_y, bot_y = BAND[lane]
    ax.add_patch(FancyBboxPatch((LEFT, bot_y), RIGHT - LEFT, top_y - bot_y, boxstyle="round,pad=0,rounding_size=0.18",
                                facecolor=spec["fill"], edgecolor=spec["line"], linewidth=1.2, zorder=0))
    ax.text(LEFT + 0.55, top_y - 0.33, spec["name"], ha="left", va="center", fontsize=18, weight="bold",
            color=spec["ink"], family=font)
    y = BOX_Y[lane]
    for col, (title, lines, services) in enumerate(spec["steps"]):
        x = cx(col)
        ax.add_patch(FancyBboxPatch((x - BOX_W / 2, y - BOX_H / 2), BOX_W, BOX_H,
                                    boxstyle="round,pad=0,rounding_size=0.14", facecolor="white",
                                    edgecolor=spec["edge"], linewidth=2.2, zorder=2))
        rows = [(title, 12.5, "bold", "#111111")] + [(t, 11, "normal", "#222222") for t in lines] \
               + [(t, 9.2, "normal", "#6b6b6b") for t in services.split("\n")]
        step = 0.235
        start = y + step * (len(rows) - 1) / 2
        for i, (text, size, weight, colour) in enumerate(rows):
            ax.text(x, start - i * step, text, ha="center", va="center", fontsize=size, weight=weight,
                    color=colour, family=font, zorder=3)
        if col < 5:                                         # the role's own next step
            ax.annotate("", xy=(cx(col + 1) - BOX_W / 2, y), xytext=(x + BOX_W / 2, y), zorder=1,
                        arrowprops=dict(arrowstyle="-|>", color=spec["edge"], lw=2.2, mutation_scale=16))

def handoff(points, label=None, label_at=None, colour=HANDOFF, align="center"):
    """A dashed polyline with an arrowhead on its last segment."""
    xs, ys = zip(*points)
    ax.plot(xs[:-1], ys[:-1], color=colour, lw=2, ls=(0, (4, 3)), zorder=1, solid_capstyle="butt")
    ax.annotate("", xy=points[-1], xytext=points[-2], zorder=1,
                arrowprops=dict(arrowstyle="-|>", color=colour, lw=2, ls=(0, (4, 3)), mutation_scale=16,
                                shrinkA=0, shrinkB=0))
    if label:
        ax.text(*label_at, label, ha=align, va="center", fontsize=12, color="#444444" if colour == HANDOFF else colour,
                family=font, zorder=4, bbox=dict(facecolor="white", edgecolor="none", pad=2.5))

# Instructor -> Learner: published to a course (runs along the gap between the two lanes)
g1 = (BAND[0][1] + BAND[1][0]) / 2
SIDE = (LEFT + cx(0) - BOX_W / 2) / 2                   # the strip between a lane's edge and its first box
handoff([(cx(4), bottom(0)), (cx(4), g1), (SIDE, g1), (SIDE, BOX_Y[1]), (cx(0) - BOX_W / 2, BOX_Y[1])],
        "published to a course", (cx(2), g1))

# Learner -> Instructor: every attempt and grading feeds the insights (straight up, same column)
handoff([(cx(5), top(1)), (cx(5), bottom(0))], "every answer + belt", (cx(5) + 0.15, g1), align="left")

# Learner loop: spaced reviews bring the idea back with new wording (under the learner lane's boxes)
g3 = (BAND[1][1] + BAND[2][0]) / 2
handoff([(cx(4), bottom(1)), (cx(4), g3), (cx(2), g3), (cx(2), bottom(1))],
        "new question wording", (cx(3), g3), colour="#2ec4b6")

# Live Dojo loop: keep listening, ask the next question
g4 = bottom(2) - 0.55
handoff([(cx(4), bottom(2)), (cx(4), g4), (cx(1), g4), (cx(1), bottom(2))],
        "keep listening · next question", (cx(2.5), g4), colour="#8a63d2")

# Legend
ax.plot([LEFT + 0.1, LEFT + 0.8], [1.65, 1.65], color="#555555", lw=2.2)
ax.text(LEFT + 0.95, 1.65, "a role's own steps", va="center", fontsize=12, color="#444444", family=font)
ax.plot([LEFT + 3.6, LEFT + 4.3], [1.65, 1.65], color=HANDOFF, lw=2, ls=(0, (4, 3)))
ax.text(LEFT + 4.45, 1.65, "hand-off between roles", va="center", fontsize=12, color="#444444", family=font)

fig.savefig(OUT, facecolor="white")
print(f"wrote {OUT}")
