# AI Student Helper MVP

Small FastAPI + SQLite MVP for an AI student helper with three explicit backend components:

- `TraceIndexer`: parses and indexes the student's learning history.
- `GapDetector`: identifies weak, avoided, or decaying concepts.
- `NudgeEngine`: generates a direct actionable nudge with no explanation or solution.

## Run

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
.venv/bin/uvicorn main:app --reload
```

Open `http://127.0.0.1:8000/login`.

## Gemini

Set `GEMINI_API_KEY` in `.env`. If no key is present, the app uses deterministic MVP fallbacks so the flow still works locally.

## Pages

- `/login`: fake login with student and professor buttons.
- `/home`: student course list.
- `/{course_id}`: course exercises, scores, study-plan button, and latest nudge.
- `/study_plan`: current exercise, plan blocks, refresh, and answer submission.
- `/creation`: professor exercise creation with Gemini label suggestions.
- `/grade`: professor grading for exam exercises.
