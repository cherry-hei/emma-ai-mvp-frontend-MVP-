"""Apply the reviewed task tab to the NAAC dictionary only. Default is read-only."""
import argparse
from collections import Counter
import hashlib
import json
import os
import pathlib
import sys

from openpyxl import load_workbook

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from emma_core.importers.naac import load_task_codes

SHEET = "工作內容代號確認"
DIGEST = "cc7686fa833619ba71e5946639c0698c80cc8a2cac67c587877a6ed5a985f6b9"
PENDING = {"IP", "巡", "頌", "參"}
CORRECTIONS = {
    "m1": "會議 1", "ml": "會議", "dn": "房間活動",
    "©": "♥", "早©": "早♥", "午©": "午♥", "©1": "♥1", "©2": "♥2",
    "飯": "照顧舍友食飯", "家": "家屬會",
}
FIELDS = ("task_code", "task_name", "task_name_zh", "description", "task_category",
          "needs_location", "requires_audit", "active")


def task_row(code, label, timing, status, note):
    if status in {"已停用", "待確認"}:
        return None
    if status == "需更正":
        label = CORRECTIONS[code]
        timing = None
    elif status != "正確":
        raise ValueError("Unreviewed task status")
    elif code.startswith("執") and code[1:].isdigit():
        label = f"執房 {code[1:]}"
    elif code.startswith("d") and code[1:].isdigit():
        label = f"房{code[1:]}活動"
    elif code in {"pt", "st", "cp", "vp", "VMO"}:
        label = note
    elif code in {"*8", "*9", "^vp"}:
        label = note
        timing = {"*8": "08:00", "*9": "21:00"}.get(code)
    elif code in {"z1", "z2"}:
        label = "培訓 " + code[1:]
    elif "工作欄" in label or "待確認" in label:
        label = code
    if timing and ("未列" in timing or "未獨立" in timing or "待確認" in timing):
        timing = None
    hints = [v for v in (timing, note) if v and v != label]
    prior = load_task_codes().get(code)
    category = prior.category if prior else None
    if code in {"*8", "*9", "^vp", "考核藥"}:
        category = "medication"
    elif code in {"飯", "家"}:
        category = "care" if code == "飯" else "meeting"
    return dict(task_code=code, task_name=code, task_name_zh=label,
                description=" · ".join(hints) or None, task_category=f"naac:{category or 'task'}",
                needs_location=code == "f", requires_audit=category == "medication", active=True)


def reviewed_rows(path):
    book = load_workbook(path, read_only=True)
    try:
        rows = list(book[SHEET].iter_rows(min_row=2, values_only=True))
    finally:
        book.close()
    digest = hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()
    if digest != DIGEST:
        raise ValueError("Task tab changed. Review before importing.")
    counts = Counter(r[3] for r in rows)
    if (counts != {"正確": 82, "需更正": 10, "已停用": 27, "待確認": 4}
            or {r[0] for r in rows if r[3] == "待確認"} != PENDING
            or len({r[0] for r in rows}) != 123):
        raise ValueError("Unexpected task decisions")
    active = {r[0]: row for r in rows if (row := task_row(*r))}
    if len(active) != 92 or active.keys() & PENDING:
        raise ValueError("Unexpected active codes")
    return active


def read_state(db, facility, org):
    fields = ", ".join(FIELDS)
    rows = db.execute(f"""select {fields} from task_definitions
        where org_id = %s and facility_id = %s order by task_code""", (org, facility))
    result = {}
    for data in rows:
        if data[0] in result:
            raise ValueError("Multiple definitions for one code")
        result[data[0]] = dict(zip(FIELDS, data))
    return result


def sync(db, desired, backup=None, restore=None):
    homes = db.execute("select id, org_id from facilities where code = 'NAAC'").fetchall()
    if len(homes) != 1:
        raise ValueError("Expected one NAAC facility")
    facility, org = homes[0]
    if not org or db.execute("select count(*) from facilities where org_id = %s",
                             (org,)).fetchone()[0] != 1:
        raise ValueError("Review shared organisation before updating its dictionary")
    if db.execute("""select 1 from task_definitions where (facility_id is null and active)
        or (org_id = %s and (facility_id <> %s or required_rank is not null
        or unit_id is not null or is_restricted or shift_type is not null
        or required_qualification_json <> '{}'::jsonb))""", (org, facility)).fetchone():
        raise ValueError("Custom or shared task definitions require review")
    current = read_state(db, facility, org)
    if set(current) - load_task_codes().keys() - desired.keys():
        raise ValueError("Unexpected dictionary entries")
    target = {code: dict(row, active=False) for code, row in current.items()}
    target.update(desired)
    if restore:
        saved = json.loads(restore.read_text(encoding="utf8"))
        if saved["facility"] != str(facility) or current != saved["after"]:
            raise ValueError("Backup does not match this facility and dictionary")
        # Retain IDs for added codes, but remove them from the active list.
        target = {code: dict(row, active=False) for code, row in current.items()}
        target.update(saved["before"])
    changes = [row for code, row in target.items() if row != current.get(code)]
    if changes and db.execute("""select 1 from task_assignments where facility_id = %s
        union all select 1 from shift_assignments where facility_id = %s and cardinality(tasks)>0
        limit 1""", (facility, facility)).fetchone():
        raise ValueError("Existing tasks require a separate history review")
    print(f"Active before: {sum(r['active'] for r in current.values())}, "
          f"after: {sum(r['active'] for r in target.values())}, changed: {len(changes)}")
    if not changes or not (backup or restore):
        return
    if backup:
        with backup.open("x", encoding="utf8") as out:
            json.dump({"facility": str(facility), "before": current, "after": target}, out,
                      ensure_ascii=False)
        if json.loads(backup.read_text(encoding="utf8"))["before"] != current:
            raise ValueError("Backup verification failed")
    write_rows(db, facility, org, current, changes)
    if read_state(db, facility, org) != target:
        raise ValueError("Task verification failed")


def write_rows(db, facility, org, current, changes):
    assignments = ", ".join(f"{key} = %({key})s" for key in FIELDS[1:])
    fields = ", ".join(FIELDS)
    values = ", ".join(f"%({key})s" for key in FIELDS)
    with db.cursor() as cur:
        for existing in (True, False):
            rows = [dict(r, facility=facility, org=org) for r in changes
                    if (r["task_code"] in current) == existing]
            if not rows:
                continue
            sql = (f"""update task_definitions set {assignments} where facility_id = %(facility)s
                       and org_id = %(org)s and task_code = %(task_code)s""" if existing else
                   f"""insert into task_definitions (facility_id, org_id, {fields})
                       values (%(facility)s, %(org)s, {values})""")
            cur.executemany(sql, rows)


if __name__ == "__main__":
    import psycopg
    from dotenv import load_dotenv

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=pathlib.Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply-with-backup", type=pathlib.Path)
    mode.add_argument("--restore", type=pathlib.Path)
    args = parser.parse_args()
    load_dotenv(pathlib.Path(__file__).resolve().parents[1] / ".env")
    desired = reviewed_rows(args.workbook)
    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10) as conn:
        conn.execute("set transaction isolation level serializable")
        if not (args.apply_with_backup or args.restore):
            conn.execute("set transaction read only")
        conn.execute("set local statement_timeout = '10s'")
        sync(conn, desired, args.apply_with_backup, args.restore)
