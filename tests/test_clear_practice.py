import importlib.util
from pathlib import Path


def load():
    spec = importlib.util.spec_from_file_location("clear_practice", Path(__file__).parent.parent / "scripts/clear_practice.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Table:
    def __init__(self, items):
        self.items = {(i["PK"], i["SK"]): dict(i) for i in items}

    def query(self, KeyConditionExpression):
        values = KeyConditionExpression.get_expression()["values"]
        pk, prefix = values[0].get_expression()["values"][1], values[1].get_expression()["values"][1]
        return {"Items": [dict(i) for k, i in self.items.items() if k[0] == pk and k[1].startswith(prefix)]}

    def get_item(self, Key):
        item = self.items.get((Key["PK"], Key["SK"]))
        return {"Item": dict(item)} if item else {}

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues):
        self.items[(Key["PK"], Key["SK"])]["dojoPoints"] = ExpressionAttributeValues[":p"]

    def delete_item(self, Key):
        del self.items[(Key["PK"], Key["SK"])]


ITEMS = [{"PK": "VIDEO#v1", "SK": "META"},
         {"PK": "VIDEO#v1", "SK": "LEARNER#u1#OBJ#obj1"}, {"PK": "VIDEO#v1", "SK": "STATS#obj1"},
         {"PK": "USER#u1", "SK": "ATTEMPT#v1#obj1#2026-12-01T10:00:00Z", "dojoPoints": 3, "topicId": "paula"},
         {"PK": "USER#u1", "SK": "ATTEMPT#v2#obj1#2026-12-01T10:00:00Z", "dojoPoints": 5},      # another lesson: kept
         {"PK": "USER#u1", "SK": "PROFILE", "dojoPoints": 8},
         {"PK": "TOPIC#paula", "SK": "POINTS#u1", "dojoPoints": 3}]


def test_dry_run_changes_nothing():
    table = Table(ITEMS)
    load().clear(table, "v1", write=False)
    assert len(table.items) == len(ITEMS)


def test_clears_only_this_lessons_practice_and_takes_back_its_points():
    table = Table(ITEMS)
    load().clear(table, "v1", write=True)
    assert set(table.items) == {("VIDEO#v1", "META"), ("USER#u1", "ATTEMPT#v2#obj1#2026-12-01T10:00:00Z"),
                                ("USER#u1", "PROFILE"), ("TOPIC#paula", "POINTS#u1")}
    assert table.items[("USER#u1", "PROFILE")]["dojoPoints"] == 5 and table.items[("TOPIC#paula", "POINTS#u1")]["dojoPoints"] == 0
