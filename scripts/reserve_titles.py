"""One-off: reserve the titles of lessons that existed before titles had to be unique.

From this change on, every upload writes a reservation in the same transaction as the lesson:
    TITLE#<normalised title> / TITLE     videoId, title
so no two lessons can share a title. Lessons uploaded BEFORE that have no reservation yet.
This script adds one for each of them - the oldest lesson keeps a shared title - and lists every
duplicate, so an educator can rename the newer copies (or delete the test uploads).

Usage (dry run first - it prints what it would do and changes nothing):
    python scripts/reserve_titles.py --table streamdojo-dev
    python scripts/reserve_titles.py --table streamdojo-dev --write

Credentials: as for backfill_leaderboard.py (--profile, or the AWS_* environment variables).
Safe to run more than once. It uses a Scan - fine for a one-off admin job, never for an API request.
"""
import argparse
import re
import unicodedata
from collections import defaultdict

import boto3
from boto3.dynamodb.conditions import Attr
from botocore.exceptions import ClientError


def title_key(title):
    """The form two titles are compared in: case, accents, punctuation and spacing don't count.
    The same function is in src/videos, src/educator and scripts/reserve_titles.py - keep them identical."""
    text = unicodedata.normalize("NFKD", str(title))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def live_lessons(table):
    """Every lesson that still counts: not deleted, not rejected (those titles are free again)."""
    items, kwargs = [], {"FilterExpression": Attr("SK").eq("META") & Attr("PK").begins_with("VIDEO#")}
    while True:
        page = table.scan(**kwargs)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    return [i for i in items if not i.get("deletedAt") and i.get("objectivesStatus") != "REJECTED" and i.get("title")]


def plan(lessons):
    """{normalised title: [lessons, oldest first]}"""
    groups = defaultdict(list)
    for lesson in lessons:
        groups[title_key(lesson["title"])].append(lesson)
    for group in groups.values():
        group.sort(key=lambda lesson: lesson.get("createdAt", ""))
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--table", required=True)
    parser.add_argument("--profile")
    parser.add_argument("--region", default="eu-west-2")
    parser.add_argument("--write", action="store_true", help="actually write the reservations")
    args = parser.parse_args()
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    table = session.resource("dynamodb").Table(args.table)

    groups = plan(live_lessons(table))
    reserved = duplicates = 0
    for key, group in sorted(groups.items()):
        keeper = group[0]
        if args.write:
            try:
                table.put_item(Item={"PK": f"TITLE#{key}", "SK": "TITLE", "videoId": keeper["videoId"],
                                     "title": keeper["title"], "reservedAt": keeper.get("createdAt", "")},
                               ConditionExpression="attribute_not_exists(PK) OR videoId = :v",
                               ExpressionAttributeValues={":v": keeper["videoId"]})
                reserved += 1
            except ClientError as error:
                if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
                print(f"  already reserved by another lesson: {keeper['title']!r}")
        else:
            reserved += 1
        for other in group[1:]:
            duplicates += 1
            print(f"DUPLICATE  {other['title']!r}  videoId={other['videoId']}  "
                  f"(same as {keeper['title']!r}, {keeper['videoId']}, which keeps the title)")
    action = "Reserved" if args.write else "Would reserve"
    print(f"\n{action} {reserved} title(s). {duplicates} duplicate lesson(s) to rename or delete.")
    if not args.write:
        print("Dry run - nothing changed. Add --write to save the reservations.")


if __name__ == "__main__":
    main()
