"""Admin: clear every learner's practice of ONE lesson - for test practice, so the lesson can go back to draft.

Practice of a lesson leaves these items in the app table:
    VIDEO#<id> / LEARNER#<user>#OBJ#<obj>       each learner's review schedule for each idea
    VIDEO#<id> / STATS#<obj>                    the educator's recall stats
    USER#<user> / ATTEMPT#<id>#<obj>#<time>     every answer the learner gave
and adds dojo points to USER#<user>/PROFILE and TOPIC#<course>/POINTS#<user>.
This script deletes the first three and takes back the points those attempts earned.

Usage (dry run first - it prints what it would do and changes nothing):
    python scripts/clear_practice.py --table streamdojo-dev --video <videoId>
    python scripts/clear_practice.py --table streamdojo-dev --video <videoId> --write

Only use it on test practice: real learners lose their progress on this lesson.
"""
import argparse
from collections import defaultdict

import boto3
from boto3.dynamodb.conditions import Key


def query_all(table, pk, prefix):
    items, kwargs = [], {"KeyConditionExpression": Key("PK").eq(pk) & Key("SK").begins_with(prefix)}
    while True:
        page = table.query(**kwargs)
        items += [i for i in page["Items"] if i["SK"].startswith(prefix)]
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def find_practice(table, video_id):
    """(items to delete, {(user, topicId): points to take back})"""
    schedules = query_all(table, f"VIDEO#{video_id}", "LEARNER#")
    stats = query_all(table, f"VIDEO#{video_id}", "STATS#")
    learners = {s["SK"].split("#")[1] for s in schedules}
    attempts, points = [], defaultdict(int)
    for user in sorted(learners):
        for attempt in query_all(table, f"USER#{user}", f"ATTEMPT#{video_id}#"):
            attempts.append(attempt)
            points[(user, attempt.get("topicId"))] += int(attempt.get("dojoPoints") or 0)
    return schedules + stats + attempts, {k: v for k, v in points.items() if v > 0}


def take_back(table, key, points):
    """Subtract points, never going below zero."""
    current = int(table.get_item(Key=key).get("Item", {}).get("dojoPoints") or 0)
    if current:
        table.update_item(Key=key, UpdateExpression="SET dojoPoints = :p",
                          ExpressionAttributeValues={":p": max(0, current - points)})


def clear(table, video_id, write):
    items, points = find_practice(table, video_id)
    kinds = defaultdict(int)
    for item in items:
        kinds["schedule" if item["SK"].startswith("LEARNER#") else "stats" if item["SK"].startswith("STATS#") else "attempt"] += 1
    print(f"Lesson {video_id}: {kinds['schedule']} schedule(s), {kinds['stats']} stats item(s), {kinds['attempt']} attempt(s)")
    for (user, topic), earned in points.items():
        print(f"  learner {user}: take back {earned} dojo point(s)" + (f" (course {topic})" if topic else ""))
    if not write:
        print("Dry run - nothing changed. Add --write to clear it.")
        return items, points
    for item in items:
        table.delete_item(Key={"PK": item["PK"], "SK": item["SK"]})
    for (user, topic), earned in points.items():
        take_back(table, {"PK": f"USER#{user}", "SK": "PROFILE"}, earned)
        if topic:
            take_back(table, {"PK": f"TOPIC#{topic}", "SK": f"POINTS#{user}"}, earned)
    print("Cleared. The lesson can now be moved back to draft.")
    return items, points


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--table", required=True)
    parser.add_argument("--video", required=True, help="the lesson's videoId (in its review page address)")
    parser.add_argument("--profile")
    parser.add_argument("--region", default="eu-west-2")
    parser.add_argument("--write", action="store_true", help="actually delete and take back the points")
    args = parser.parse_args()
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    clear(session.resource("dynamodb").Table(args.table), args.video, args.write)


if __name__ == "__main__":
    main()
