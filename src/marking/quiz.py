"""Class quizzes - what a Live Dojo becomes after the class, so learners remember it.

The instructor-only listen function (listen.py) builds and publishes a quiz; this file is the LEARNER side,
in the marking function because it is the only learner-facing function allowed to read answer keys.

Routes (served by the marking function):
  GET  /quizzes                     everyone: published class quizzes, newest first
  GET  /quizzes/{quizId}            everyone: the questions and your own results (the instructor also sees the class)
  POST /quizzes/{quizId}/answer     learner: answer one question; ClipSensei marks it   {index, answer}

Data
  QUIZZES / createdAt#quizId        the list (one small item per quiz)
  QUIZ#id / META                    title, instructor, class code, question count
  QUIZ#id / Q#01..                  the question only - its key ideas and model answer are in the ANSWER KEYS table
  QUIZ#id / RESULT#sub#01           a learner's latest answer, marks and stars (trying again overwrites it)
Class quizzes don't expire (unlike the live session) and don't touch dojo points, belts or review schedules.
"""
from boto3.dynamodb.conditions import Key


class Quizzes:
    def __init__(self, m):
        self.m = m

    def _t(self):
        return self.m.table(self.m.TABLE_NAME)

    def _query(self, pk, prefix):
        items, kwargs = [], {"KeyConditionExpression": Key("PK").eq(pk) & Key("SK").begins_with(prefix)}
        while True:
            page = self._t().query(**kwargs)
            items += [i for i in page.get("Items", []) if i["SK"].startswith(prefix)]
            if "LastEvaluatedKey" not in page:
                return items
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    @staticmethod
    def _id(quiz_id):
        quiz_id = str(quiz_id or "")
        return quiz_id if quiz_id.isalnum() and len(quiz_id) <= 32 else ""

    def list(self):
        rows = sorted(self._query("QUIZZES", "2"), key=lambda i: i["SK"], reverse=True)[:50]   # SK starts with the year
        return self.m.response(200, {"quizzes": [{"quizId": r["quizId"], "title": r["title"], "hostName": r.get("hostName"),
                                                  "questionCount": int(r.get("questionCount") or 0), "createdAt": r.get("createdAt")}
                                                 for r in rows]})

    def _result(self, r):
        return {"index": int(r["index"]), "answer": r["answer"], "stars": int(r.get("stars") or 0), "status": r.get("status", "MARKED"),
                "pointResults": r.get("pointResults") or [], "feedback": r.get("feedback", ""), "modelAnswer": r.get("modelAnswer", "")}

    def get(self, quiz_id, user_id):
        quiz_id = self._id(quiz_id)
        meta = self._t().get_item(Key={"PK": f"QUIZ#{quiz_id}", "SK": "META"}).get("Item") if quiz_id else None
        if not meta:
            return self.m.response(404, {"message": "No class quiz with that link"})
        questions = sorted(self._query(f"QUIZ#{quiz_id}", "Q#"), key=lambda i: i["SK"])
        mine = self._query(f"QUIZ#{quiz_id}", f"RESULT#{user_id}#")
        view = {"quizId": quiz_id, "title": meta["title"], "hostName": meta.get("hostName"), "createdAt": meta.get("createdAt"),
                "questions": [{"index": int(q["index"]), "question": q["question"], "source": q.get("source", "topic")} for q in questions],
                "mine": [self._result(r) for r in sorted(mine, key=lambda r: r["SK"])], "isHost": meta.get("hostId") == user_id}
        if view["isHost"]:                               # the instructor sees how the class is doing, question by question
            results = self._query(f"QUIZ#{quiz_id}", "RESULT#")
            view["class"] = {"learners": len({r["learnerSub"] for r in results}),
                             "perQuestion": [{"index": int(q["index"]),
                                              "answered": sum(int(r["index"]) == int(q["index"]) for r in results),
                                              "threeStars": sum(int(r["index"]) == int(q["index"]) and int(r.get("stars") or 0) == 3 for r in results)}
                                             for q in questions]}
        return self.m.response(200, view)

    def answer(self, quiz_id, user_id, name, body, now):
        quiz_id = self._id(quiz_id)
        index, text = body.get("index"), str(body.get("answer") or "").strip()[: self.m.MAX_ANSWER_CHARS]
        if not quiz_id or not isinstance(index, int) or isinstance(index, bool) or not 1 <= index <= 99:
            return self.m.response(400, {"message": "Choose a question"})
        if not text:
            return self.m.response(400, {"message": "Write an answer first"})
        key = {"PK": f"QUIZ#{quiz_id}", "SK": f"Q#{index:02d}"}
        question = self._t().get_item(Key=key).get("Item")
        answer_key = self.m.table(self.m.KEYS_TABLE_NAME).get_item(Key=key).get("Item")
        if not question or not answer_key:
            return self.m.response(404, {"message": "No such question in this quiz"})
        points = answer_key["essentialPoints"]
        try:
            marks, tokens = self.m.mark_with_clipsensei(question["question"], points, text)
            results, needs_review = self.m.check_marks(points, marks, text)
            status, feedback = "MARKED", str(marks.get("feedback") or "")[:500]
        except Exception as error:                       # noqa: BLE001 - keep the answer; they can try again
            print({"level": "WARNING", "message": "quiz marking failed", "quizId": quiz_id, "error": str(error)})
            results, needs_review, tokens, status, feedback = [], False, {}, "UNMARKED", ""
        stars = self.m.stars_for(results, False, False) if results else 0
        item = {"PK": f"QUIZ#{quiz_id}", "SK": f"RESULT#{user_id}#{index:02d}", "index": index, "learnerSub": user_id,
                "name": name, "answer": text, "status": status, "pointResults": results, "feedback": feedback, "stars": stars,
                "needsReview": needs_review, "modelAnswer": answer_key.get("modelAnswer", ""), "answeredAt": self.m.iso(now),
                "inputTokens": tokens.get("inputTokens", 0), "outputTokens": tokens.get("outputTokens", 0)}
        self._t().put_item(Item=item)
        return self.m.response(200, self._result(item))
