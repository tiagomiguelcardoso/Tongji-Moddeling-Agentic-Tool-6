import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from logging_utils import log_call


DB_PATH = Path(__file__).with_name("student_helper.db")


def now_iso() -> str:
    return datetime.utcnow().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS student (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT UNIQUE,
    created TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS course (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    professor TEXT
);

CREATE TABLE IF NOT EXISTS student_course (
    student_id INTEGER NOT NULL,
    course_id INTEGER NOT NULL,
    PRIMARY KEY (student_id, course_id),
    FOREIGN KEY (student_id) REFERENCES student(id),
    FOREIGN KEY (course_id) REFERENCES course(id)
);

CREATE TABLE IF NOT EXISTS labels (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    course_id INTEGER NOT NULL,
    UNIQUE(name, course_id),
    FOREIGN KEY (course_id) REFERENCES course(id)
);

CREATE TABLE IF NOT EXISTS exam (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL,
    created TEXT NOT NULL,
    FOREIGN KEY (course_id) REFERENCES course(id)
);

CREATE TABLE IF NOT EXISTS exercise (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    solution TEXT,
    difficulty INTEGER,
    created TEXT NOT NULL,
    type TEXT CHECK(type IN ('exam', 'quiz')),
    FOREIGN KEY (course_id) REFERENCES course(id)
);

CREATE TABLE IF NOT EXISTS exam_exercise (
    exam_id INTEGER NOT NULL,
    exercise_id INTEGER NOT NULL,
    PRIMARY KEY (exam_id, exercise_id),
    FOREIGN KEY (exam_id) REFERENCES exam(id),
    FOREIGN KEY (exercise_id) REFERENCES exercise(id)
);

CREATE TABLE IF NOT EXISTS exercise_label (
    exercise_id INTEGER NOT NULL,
    label_id INTEGER NOT NULL,
    PRIMARY KEY (exercise_id, label_id),
    FOREIGN KEY (exercise_id) REFERENCES exercise(id),
    FOREIGN KEY (label_id) REFERENCES labels(id)
);

CREATE TABLE IF NOT EXISTS exercise_log (
    id INTEGER PRIMARY KEY,
    exercise_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    execution_type TEXT CHECK(execution_type IN ('exam', 'individual')),
    score REAL,
    answer TEXT,
    created TEXT NOT NULL,
    FOREIGN KEY (exercise_id) REFERENCES exercise(id),
    FOREIGN KEY (student_id) REFERENCES student(id)
);

CREATE TABLE IF NOT EXISTS label_strength (
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL,
    label_id INTEGER NOT NULL,
    score REAL,
    trend TEXT,
    llm_reasoning TEXT,
    updated TEXT NOT NULL,
    UNIQUE(student_id, label_id),
    FOREIGN KEY (student_id) REFERENCES student(id),
    FOREIGN KEY (label_id) REFERENCES labels(id)
);

CREATE TABLE IF NOT EXISTS study_plan (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    created TEXT NOT NULL,
    nudge TEXT,
    raw_strengths TEXT,
    raw_plan TEXT,
    FOREIGN KEY (course_id) REFERENCES course(id),
    FOREIGN KEY (student_id) REFERENCES student(id)
);

CREATE TABLE IF NOT EXISTS study_block (
    id INTEGER PRIMARY KEY,
    study_plan_id INTEGER NOT NULL,
    block_order INTEGER NOT NULL,
    topic_id INTEGER NOT NULL,
    title TEXT,
    FOREIGN KEY (study_plan_id) REFERENCES study_plan(id),
    FOREIGN KEY (topic_id) REFERENCES labels(id)
);

CREATE TABLE IF NOT EXISTS study_block_exercise (
    study_block_id INTEGER NOT NULL,
    exercise_id INTEGER NOT NULL,
    PRIMARY KEY (study_block_id, exercise_id),
    FOREIGN KEY (study_block_id) REFERENCES study_block(id),
    FOREIGN KEY (exercise_id) REFERENCES exercise(id)
);
"""


@log_call
def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        if conn.execute("SELECT COUNT(*) FROM student").fetchone()[0] == 0:
            seed(conn)


@log_call
def seed(conn: sqlite3.Connection) -> None:
    created = now_iso()
    conn.execute(
        "INSERT INTO student (id, name, email, created) VALUES (1, ?, ?, ?)",
        ("Alex Student", "alex@example.com", created),
    )
    conn.execute(
        "INSERT INTO course (id, name, professor) VALUES (1, ?, ?)",
        ("Foundations of Algebra", "Prof. Chen"),
    )
    conn.execute("INSERT INTO student_course VALUES (1, 1)")
    labels = ["Addition", "Subtraction", "Fractions", "Linear Equations"]
    for index, label in enumerate(labels, start=1):
        conn.execute(
            "INSERT INTO labels (id, name, course_id) VALUES (?, ?, 1)",
            (index, label),
        )

    exercises = [
        (1, "Add 17 + 28.", "45", 1, "quiz", [1]),
        (2, "Subtract 52 - 19.", "33", 1, "quiz", [2]),
        (3, "Compute 1/2 + 1/4.", "3/4", 2, "quiz", [3, 1]),
        (4, "Solve x + 7 = 12.", "5", 2, "exam", [4, 2]),
        (5, "Solve 3x = 18.", "6", 2, "quiz", [4]),
        (6, "Compute 5/6 - 1/3.", "1/2", 3, "exam", [3, 2]),
    ]
    for exercise_id, text, solution, difficulty, kind, label_ids in exercises:
        conn.execute(
            """
            INSERT INTO exercise (id, course_id, text, solution, difficulty, created, type)
            VALUES (?, 1, ?, ?, ?, ?, ?)
            """,
            (exercise_id, text, solution, difficulty, created, kind),
        )
        for label_id in label_ids:
            conn.execute(
                "INSERT INTO exercise_label (exercise_id, label_id) VALUES (?, ?)",
                (exercise_id, label_id),
            )

    history = [
        (1, 1, "individual", 90, "45", datetime.utcnow() - timedelta(days=12)),
        (2, 2, "individual", 45, "31", datetime.utcnow() - timedelta(days=6)),
        (3, 4, "exam", 55, "4", datetime.utcnow() - timedelta(days=3)),
        (4, 3, "individual", 30, "2/6", datetime.utcnow() - timedelta(days=1)),
    ]
    for log_id, exercise_id, execution_type, score, answer, created_at in history:
        conn.execute(
            """
            INSERT INTO exercise_log
            (id, exercise_id, student_id, execution_type, score, answer, created)
            VALUES (?, ?, 1, ?, ?, ?, ?)
            """,
            (log_id, exercise_id, execution_type, score, answer, created_at.isoformat(timespec="seconds")),
        )


def rows(query: str, params: tuple = ()) -> list[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(query, params).fetchall()


def row(query: str, params: tuple = ()) -> sqlite3.Row | None:
    with connect() as conn:
        return conn.execute(query, params).fetchone()


def execute(query: str, params: tuple = ()) -> int:
    with connect() as conn:
        cur = conn.execute(query, params)
        conn.commit()
        return cur.lastrowid


@log_call
def replace_label_strengths(student_id: int, strengths: list[dict]) -> None:
    with connect() as conn:
        for item in strengths:
            label = conn.execute(
                "SELECT id FROM labels WHERE name = ?",
                (item["label"],),
            ).fetchone()
            if not label:
                continue
            conn.execute(
                """
                INSERT INTO label_strength
                (student_id, label_id, score, trend, llm_reasoning, updated)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(student_id, label_id) DO UPDATE SET
                    score = excluded.score,
                    trend = excluded.trend,
                    llm_reasoning = excluded.llm_reasoning,
                    updated = excluded.updated
                """,
                (
                    student_id,
                    label["id"],
                    float(item.get("score", 0)),
                    str(item.get("trend", "stable")),
                    item.get("llm_reasoning", item.get("reasoning", "")),
                    now_iso(),
                ),
            )


@log_call
def save_study_plan(course_id: int, student_id: int, plan: list[dict], strengths: list[dict], nudge: str) -> int:
    with connect() as conn:
        plan_id = conn.execute(
            """
            INSERT INTO study_plan (course_id, student_id, created, nudge, raw_strengths, raw_plan)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (course_id, student_id, now_iso(), nudge, json.dumps(strengths), json.dumps(plan)),
        ).lastrowid
        for order, block in enumerate(plan, start=1):
            topic_name = block.get("label") or block.get("topic") or "General"
            topic = conn.execute(
                "SELECT id FROM labels WHERE course_id = ? AND name = ?",
                (course_id, topic_name),
            ).fetchone()
            if not topic:
                continue
            block_id = conn.execute(
                """
                INSERT INTO study_block (study_plan_id, block_order, topic_id, title)
                VALUES (?, ?, ?, ?)
                """,
                (plan_id, order, topic["id"], block.get("title", topic_name)),
            ).lastrowid
            for exercise_id in block.get("exercise_ids", []):
                exists = conn.execute(
                    "SELECT id FROM exercise WHERE id = ? AND course_id = ?",
                    (exercise_id, course_id),
                ).fetchone()
                if exists:
                    conn.execute(
                        "INSERT OR IGNORE INTO study_block_exercise VALUES (?, ?)",
                        (block_id, exercise_id),
                    )
        conn.commit()
        return plan_id
