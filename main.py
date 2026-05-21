from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

import database as db
from engine import STUDENT_ID, run_pipeline
from logging_utils import log_call, logger
from llm import GeminiClient


app = FastAPI(title="AI Student Helper MVP")
templates = Jinja2Templates(directory="templates")


class LabelSuggestion(BaseModel):
    labels: list[str]


def fallback_label_suggestions(text: str, existing: list[str]) -> list[str]:
    lower_text = text.lower()
    if any(keyword in lower_text for keyword in ["derivative", "differentiate", "slope", "rate of change"]):
        return ["Derivatives"] if "Derivatives" in existing else ["General"]
    keyword_map = {
        "Addition": ["add", "sum", "plus", "+"],
        "Subtraction": ["subtract", "minus", "difference", "-"],
        "Fractions": ["fraction", "/", "denominator", "numerator"],
        "Linear Equations": ["solve", "equation", "linear"],
    }
    suggestions = [
        label
        for label in existing
        if any(keyword in lower_text for keyword in keyword_map.get(label, [label.lower()]))
    ]
    return suggestions or ["General"]


@app.on_event("startup")
@log_call
def startup() -> None:
    db.init_db()


def render(request: Request, template: str, **context):
    return templates.TemplateResponse(request, template, context)


@app.get("/", response_class=HTMLResponse)
@log_call
def root():
    logger.info("Redirecting root page to login")
    return RedirectResponse("/login", status_code=303)


@app.get("/login", response_class=HTMLResponse)
@log_call
def login(request: Request):
    logger.info("Fetching login page")
    return render(request, "login.html")


@app.get("/home", response_class=HTMLResponse)
@log_call
def home(request: Request):
    logger.info("Fetching student home page and enrolled courses")
    courses = db.rows(
        """
        SELECT c.* FROM course c
        JOIN student_course sc ON sc.course_id = c.id
        WHERE sc.student_id = ?
        ORDER BY c.name
        """,
        (STUDENT_ID,),
    )
    return render(request, "home.html", courses=courses)


@app.get("/creation", response_class=HTMLResponse)
@log_call
def creation(request: Request, text: str = "", kind: str = "quiz"):
    logger.info("Fetching professor exercise creation page")
    labels = db.rows("SELECT * FROM labels WHERE course_id = 1 ORDER BY name")
    return render(request, "creation.html", labels=labels, suggested=[], exercise_text=text, kind=kind)


@app.post("/creation/suggest", response_class=HTMLResponse)
@log_call
def suggest_labels(request: Request, text: str = Form(...), kind: str = Form("quiz"), solution: str = Form("")):
    logger.info("Asking Gemini to suggest exercise labels")
    existing = [r["name"] for r in db.rows("SELECT name FROM labels WHERE course_id = 1 ORDER BY name")]
    fallback = {"labels": existing[:2] or ["General"]}
    prompt = f"""
Read this exercise and suggest labels. Prefer existing labels when they fit.
If no existing label fits, suggest one new concise label.
Return only JSON: {{"labels":["Label"]}}
Existing labels: {existing}
Exercise type: {kind}
Exercise: {text}
"""
    result = GeminiClient().generate_json(prompt, fallback)
    suggested = result.get("labels", []) if isinstance(result, dict) else []
    suggested = [label.strip() for label in suggested if isinstance(label, str) and label.strip()]
    if not suggested:
        logger.info("Gemini returned no labels; using local label fallback")
        suggested = fallback_label_suggestions(text, existing)
    labels = db.rows("SELECT * FROM labels WHERE course_id = 1 ORDER BY name")
    return render(request, "creation.html", labels=labels, suggested=suggested, exercise_text=text, solution=solution, kind=kind)


@app.post("/creation")
@log_call
def create_exercise(
    text: str = Form(...),
    solution: str = Form(""),
    kind: str = Form("quiz"),
    labels: str = Form(""),
):
    logger.info("Creating exercise and attaching accepted labels")
    exercise_id = db.execute(
        """
        INSERT INTO exercise (course_id, text, solution, difficulty, created, type)
        VALUES (1, ?, ?, 1, ?, ?)
        """,
        (text, solution, db.now_iso(), kind),
    )
    for label_name in [x.strip() for x in labels.split(",") if x.strip()]:
        label = db.row("SELECT id FROM labels WHERE course_id = 1 AND name = ?", (label_name,))
        label_id = label["id"] if label else db.execute(
            "INSERT INTO labels (name, course_id) VALUES (?, 1)",
            (label_name,),
        )
        db.execute("INSERT OR IGNORE INTO exercise_label VALUES (?, ?)", (exercise_id, label_id))
    return RedirectResponse("/creation", status_code=303)


@app.get("/grade", response_class=HTMLResponse)
@log_call
def grade(request: Request):
    logger.info("Fetching professor grading page")
    exercises = db.rows("SELECT * FROM exercise WHERE type = 'exam' ORDER BY id")
    logs = db.rows(
        """
        SELECT l.*, e.text FROM exercise_log l
        JOIN exercise e ON e.id = l.exercise_id
        WHERE l.execution_type = 'exam'
        ORDER BY l.created DESC
        """
    )
    return render(request, "grade.html", exercises=exercises, logs=logs)


@app.post("/grade")
@log_call
def submit_grade(exercise_id: int = Form(...), result: str = Form(...), answer: str = Form("")):
    score = 100 if result == "correct" else 0
    logger.info("Saving exam grade for exercise_id=%s result=%s", exercise_id, result)
    db.execute(
        """
        INSERT INTO exercise_log (exercise_id, student_id, execution_type, score, answer, created)
        VALUES (?, ?, 'exam', ?, ?, ?)
        """,
        (exercise_id, STUDENT_ID, score, answer, db.now_iso()),
    )
    return RedirectResponse("/grade", status_code=303)


@app.post("/study_plan/refresh")
@log_call
def refresh_study_plan(course_id: int = Form(1)):
    logger.info("Refreshing study plan for course_id=%s", course_id)
    run_pipeline(course_id, STUDENT_ID)
    return RedirectResponse("/study_plan", status_code=303)


@app.get("/study_plan", response_class=HTMLResponse)
@log_call
def study_plan(request: Request, exercise_id: int | None = None, result: str | None = None, next_exercise_id: int | None = None):
    logger.info("Fetching study plan page")
    plan = db.row("SELECT * FROM study_plan WHERE student_id = ? ORDER BY created DESC LIMIT 1", (STUDENT_ID,))
    if not plan:
        logger.info("No study plan found; generating one before rendering")
        run_pipeline(1, STUDENT_ID)
        plan = db.row("SELECT * FROM study_plan WHERE student_id = ? ORDER BY created DESC LIMIT 1", (STUDENT_ID,))
    blocks = db.rows(
        """
        SELECT sb.*, l.name AS label_name
        FROM study_block sb
        JOIN labels l ON l.id = sb.topic_id
        WHERE sb.study_plan_id = ?
        ORDER BY sb.block_order
        """,
        (plan["id"],),
    )
    block_items = []
    all_exercises = []
    unsolved_exercises = []
    for block in blocks:
        exercises = db.rows(
            """
            SELECT e.*,
                   CASE WHEN EXISTS (
                       SELECT 1 FROM exercise_log log
                       WHERE log.exercise_id = e.id
                         AND log.student_id = ?
                         AND log.execution_type = 'individual'
                         AND log.score >= 100
                   ) THEN 1 ELSE 0 END AS solved
            FROM exercise e
            JOIN study_block_exercise sbe ON sbe.exercise_id = e.id
            WHERE sbe.study_block_id = ?
            ORDER BY e.id
            """,
            (STUDENT_ID, block["id"]),
        )
        all_exercises.extend(exercises)
        unsolved_exercises.extend([exercise for exercise in exercises if not exercise["solved"]])
        if exercises:
            block_items.append({"block": block, "exercises": exercises})
    current = None
    if exercise_id:
        logger.info("Student selected exercise_id=%s as current exercise", exercise_id)
        current = db.row(
            """
            SELECT * FROM exercise e
            WHERE e.id = ?
              AND NOT EXISTS (
                  SELECT 1 FROM exercise_log log
                  WHERE log.exercise_id = e.id
                    AND log.student_id = ?
                    AND log.execution_type = 'individual'
                    AND log.score >= 100
              )
            """,
            (exercise_id, STUDENT_ID),
        )
    if current and current["id"] not in {exercise["id"] for exercise in unsolved_exercises}:
        logger.info("Selected exercise_id=%s is already solved; choosing next unsolved exercise", current["id"])
        current = None
    current = current or (unsolved_exercises[0] if unsolved_exercises else None)
    return render(
        request,
        "study_plan.html",
        plan=plan,
        blocks=block_items,
        current=current,
        result=result,
        next_exercise_id=next_exercise_id,
    )


@app.post("/study_plan/submit")
@log_call
def submit_solution(exercise_id: int = Form(...), answer: str = Form("")):
    logger.info("Submitting student solution for exercise_id=%s", exercise_id)
    exercise = db.row("SELECT * FROM exercise WHERE id = ?", (exercise_id,))
    correct = (answer or "").strip().lower() == (exercise["solution"] or "").strip().lower()
    logger.info("Auto-grade result for exercise_id=%s: %s", exercise_id, "correct" if correct else "incorrect")
    db.execute(
        """
        INSERT INTO exercise_log (exercise_id, student_id, execution_type, score, answer, created)
        VALUES (?, ?, 'individual', ?, ?, ?)
        """,
        (exercise_id, STUDENT_ID, 100 if correct else 0, answer, db.now_iso()),
    )
    plan = db.row("SELECT * FROM study_plan WHERE student_id = ? ORDER BY created DESC LIMIT 1", (STUDENT_ID,))
    next_item = None
    if correct:
        logger.info("Keeping solved exercise_id=%s in plan with Correct status", exercise_id)
        next_item = db.row(
            """
            SELECT e.id FROM exercise e
            JOIN study_block_exercise sbe ON sbe.exercise_id = e.id
            JOIN study_block sb ON sb.id = sbe.study_block_id
            WHERE sb.study_plan_id = ?
              AND NOT EXISTS (
                  SELECT 1 FROM exercise_log log
                  WHERE log.exercise_id = e.id
                    AND log.student_id = ?
                    AND log.execution_type = 'individual'
                    AND log.score >= 100
              )
            ORDER BY sb.block_order, e.id
            LIMIT 1
            """,
            (plan["id"], STUDENT_ID),
        )
    if correct and next_item:
        url = f"/study_plan?result=correct&next_exercise_id={next_item['id']}"
    elif correct:
        url = "/study_plan?result=correct"
    else:
        url = f"/study_plan?exercise_id={exercise_id}&result=incorrect"
    return RedirectResponse(url, status_code=303)


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


@app.get("/{course_id}", response_class=HTMLResponse)
@log_call
def course(request: Request, course_id: int):
    logger.info("Fetching course page for course_id=%s", course_id)
    course_row = db.row("SELECT * FROM course WHERE id = ?", (course_id,))
    exercises = db.rows(
        """
        SELECT e.*,
               MAX(l.score) AS score,
               MAX(l.created) AS last_done,
               GROUP_CONCAT(DISTINCT labels.name) AS labels
        FROM exercise e
        LEFT JOIN exercise_log l ON l.exercise_id = e.id AND l.student_id = ?
        LEFT JOIN exercise_label el ON el.exercise_id = e.id
        LEFT JOIN labels ON labels.id = el.label_id
        WHERE e.course_id = ?
        GROUP BY e.id
        ORDER BY e.id
        """,
        (STUDENT_ID, course_id),
    )
    plan = db.row("SELECT * FROM study_plan WHERE course_id = ? AND student_id = ? ORDER BY created DESC LIMIT 1", (course_id, STUDENT_ID))
    return render(request, "course.html", course=course_row, exercises=exercises, plan=plan)
