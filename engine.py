from collections import defaultdict

import database as db
from llm import GeminiClient
from logging_utils import log_call, logger


STUDENT_ID = 1


class TraceIndexer:
    @log_call
    def build_trace(self, course_id: int, student_id: int = STUDENT_ID) -> dict:
        logger.info("Trace Indexer: fetching labels, exercises, and logs")
        labels = [dict(r) for r in db.rows("SELECT id, name FROM labels WHERE course_id = ? ORDER BY name", (course_id,))]
        exercises = [
            dict(r)
            for r in db.rows(
                """
                SELECT e.id, e.text, e.solution, e.difficulty, e.type, e.created,
                       GROUP_CONCAT(l.name) AS labels
                FROM exercise e
                LEFT JOIN exercise_label el ON el.exercise_id = e.id
                LEFT JOIN labels l ON l.id = el.label_id
                WHERE e.course_id = ?
                GROUP BY e.id
                ORDER BY e.id
                """,
                (course_id,),
            )
        ]
        logs = [
            dict(r)
            for r in db.rows(
                """
                SELECT el.id, el.exercise_id, el.execution_type, el.score, el.answer, el.created,
                       e.text, e.type, GROUP_CONCAT(l.name) AS labels
                FROM exercise_log el
                JOIN exercise e ON e.id = el.exercise_id
                LEFT JOIN exercise_label x ON x.exercise_id = e.id
                LEFT JOIN labels l ON l.id = x.label_id
                WHERE el.student_id = ? AND e.course_id = ?
                GROUP BY el.id
                ORDER BY el.created
                """,
                (student_id, course_id),
            )
        ]
        logger.info(
            "Trace Indexer: indexed %s labels, %s exercises, %s logs",
            len(labels),
            len(exercises),
            len(logs),
        )
        return {"labels": labels, "exercises": exercises, "logs": logs}


class GapDetector:
    @log_call
    def __init__(self, llm: GeminiClient | None = None):
        self.llm = llm or GeminiClient()

    @log_call
    def detect(self, trace: dict) -> list[dict]:
        logger.info("Gap Detector: asking LLM to score label strengths")
        fallback = self._fallback_strengths(trace)
        prompt = f"""
You are the Gap Detector in an AI student helper.
Architecture context:
1. Trace Indexer parsed the student's learning trace.
2. Gap Detector identifies weak, avoided, or decaying concepts.
3. Nudge Engine later creates a direct actionable provocation.

Compute one item for every label in the label-list.
Rules:
- score is mastery from 0 very bad to 100 excellent.
- exam questions are more important than practice/quiz questions.
- recent scores should influence the score more than old scores.
- topics without any completed exercise must have score 0.
- trend must be improving, declining, stable, or untried.
- llm_reasoning is private notes for future planning, concise and specific.

Return only valid JSON, a list of objects:
[{{"label":"Addition","score":30,"trend":"declining","llm_reasoning":"..."}}]

Trace:
{trace}
"""
        result = self.llm.generate_json(prompt, fallback)
        strengths = result if isinstance(result, list) else fallback
        return self._validate_strengths(strengths, trace)

    @log_call
    def _validate_strengths(self, strengths: list[dict], trace: dict) -> list[dict]:
        logs_by_label = defaultdict(list)
        for log in trace["logs"]:
            for label in (log.get("labels") or "").split(","):
                if label:
                    logs_by_label[label].append(log)

        strengths_by_label = {
            item.get("label"): dict(item)
            for item in strengths
            if item.get("label")
        }
        validated = []
        for label in trace["labels"]:
            label_name = label["name"]
            item = strengths_by_label.get(label_name)
            if not logs_by_label.get(label_name):
                validated.append(
                    {
                        "label": label_name,
                        "score": 0,
                        "trend": "untried",
                        "llm_reasoning": "No completed exercise log exists for this topic; backend validation overrode the LLM score.",
                    }
                )
                continue
            if not item:
                item = {
                    "label": label_name,
                    "score": 0,
                    "trend": "stable",
                    "llm_reasoning": "LLM omitted this label; backend validation inserted it.",
                }
            item["score"] = max(0, min(100, float(item.get("score", 0))))
            item["trend"] = item.get("trend") or "stable"
            item["llm_reasoning"] = item.get("llm_reasoning", item.get("reasoning", ""))
            validated.append(item)
        return validated

    @log_call
    def _fallback_strengths(self, trace: dict) -> list[dict]:
        logger.info("Gap Detector: computing fallback label strengths")
        by_label = defaultdict(list)
        for log in trace["logs"]:
            for label in (log.get("labels") or "").split(","):
                if label:
                    by_label[label].append(log)
        strengths = []
        for label in trace["labels"]:
            logs = by_label.get(label["name"], [])
            if not logs:
                strengths.append(
                    {
                        "label": label["name"],
                        "score": 0,
                        "trend": "untried",
                        "llm_reasoning": "No completed exercise for this topic.",
                    }
                )
                continue
            weighted_total = 0
            weight_sum = 0
            ordered = sorted(logs, key=lambda x: x["created"])
            for index, log in enumerate(ordered, start=1):
                exam_weight = 1.6 if log["execution_type"] == "exam" or log["type"] == "exam" else 1.0
                recency_weight = index / len(ordered)
                weight = exam_weight + recency_weight
                weighted_total += float(log["score"] or 0) * weight
                weight_sum += weight
            score = round(weighted_total / weight_sum)
            trend = "stable"
            if len(ordered) >= 2:
                trend = "improving" if ordered[-1]["score"] >= ordered[0]["score"] else "declining"
            strengths.append(
                {
                    "label": label["name"],
                    "score": score,
                    "trend": trend,
                    "llm_reasoning": f"{len(logs)} completed item(s); latest score {ordered[-1]['score']}.",
                }
            )
        return strengths


class StudyPlanner:
    @log_call
    def __init__(self, llm: GeminiClient | None = None):
        self.llm = llm or GeminiClient()

    @log_call
    def create(self, trace: dict, strengths: list[dict]) -> list[dict]:
        logger.info("Study Planner: asking LLM to create study blocks")
        fallback = self._fallback_plan(trace, strengths)
        solved_exercise_ids = sorted(
            {
                log["exercise_id"]
                for log in trace["logs"]
                if float(log.get("score") or 0) >= 100
            }
        )
        attempted_exercise_ids = sorted({log["exercise_id"] for log in trace["logs"]})
        prompt = f"""
Create a short MVP study plan from label strengths and available exercises.
Rules:
- Prioritize weak, avoided, or decaying labels.
- Use exercise_ids from the available exercises only.
- Do not suggest exercises already completed correctly.
- Avoid suggesting previously attempted exercises unless there are no unattempted exercises for that label.
- Do not overload topics the student practiced heavily recently.
- Return only valid JSON, a list of study blocks.
- Each block must contain label, title, and exercise_ids.

Label strengths:
{strengths}

Available exercises:
{trace["exercises"]}

Previously attempted exercise_ids:
{attempted_exercise_ids}

Completed-correct exercise_ids that must be excluded:
{solved_exercise_ids}
"""
        result = self.llm.generate_json(prompt, fallback)
        plan = result if isinstance(result, list) else fallback
        return self._filter_completed_exercises(plan, trace)

    @log_call
    def _filter_completed_exercises(self, plan: list[dict], trace: dict) -> list[dict]:
        solved_exercise_ids = {
            log["exercise_id"]
            for log in trace["logs"]
            if float(log.get("score") or 0) >= 100
        }
        filtered_plan = []
        for block in plan:
            exercise_ids = [
                exercise_id
                for exercise_id in block.get("exercise_ids", [])
                if exercise_id not in solved_exercise_ids
            ]
            if exercise_ids:
                filtered_block = dict(block)
                filtered_block["exercise_ids"] = exercise_ids
                filtered_plan.append(filtered_block)
        return filtered_plan

    @log_call
    def _fallback_plan(self, trace: dict, strengths: list[dict]) -> list[dict]:
        logger.info("Study Planner: computing fallback study plan")
        solved_exercise_ids = {
            log["exercise_id"]
            for log in trace["logs"]
            if float(log.get("score") or 0) >= 100
        }
        attempted_exercise_ids = {log["exercise_id"] for log in trace["logs"]}
        exercises_by_label = defaultdict(list)
        attempted_by_label = defaultdict(list)
        for exercise in trace["exercises"]:
            if exercise["id"] in solved_exercise_ids:
                continue
            for label in (exercise.get("labels") or "").split(","):
                if label:
                    if exercise["id"] in attempted_exercise_ids:
                        attempted_by_label[label].append(exercise["id"])
                    else:
                        exercises_by_label[label].append(exercise["id"])
        weak = sorted(strengths, key=lambda x: x.get("score", 0))[:3]
        plan = []
        for item in weak:
            ids = exercises_by_label.get(item["label"], [])[:2]
            if not ids:
                ids = attempted_by_label.get(item["label"], [])[:2]
            if ids:
                plan.append(
                    {
                        "label": item["label"],
                        "title": f"Repair {item['label']}",
                        "exercise_ids": ids,
                    }
                )
        return plan


class NudgeEngine:
    @log_call
    def __init__(self, llm: GeminiClient | None = None):
        self.llm = llm or GeminiClient()

    @log_call
    def nudge(self, strengths: list[dict], plan: list[dict]) -> str:
        logger.info("Nudge Engine: asking LLM to create actionable nudge")
        worst = min(strengths, key=lambda x: x.get("score", 0), default={"label": "practice"})
        first_exercise = None
        for block in plan:
            if block.get("label") == worst.get("label") and block.get("exercise_ids"):
                first_exercise = block["exercise_ids"][0]
                break
        first_exercise = first_exercise or (plan[0]["exercise_ids"][0] if plan and plan[0].get("exercise_ids") else "next")
        fallback = f"Do exercise {first_exercise} now."
        prompt = f"""
You are the Nudge Engine.
Generate one direct, actionable provocation to get the student to do one exercise.
No explanations. No solutions. No praise. Maximum 12 words.
Worst label: {worst}
Study plan: {plan}
"""
        return self.llm.generate_text(prompt, fallback)


@log_call
def run_pipeline(course_id: int, student_id: int = STUDENT_ID) -> int:
    logger.info("Running full study-plan pipeline")
    trace = TraceIndexer().build_trace(course_id, student_id)
    strengths = GapDetector().detect(trace)
    logger.info("Saving label strengths")
    db.replace_label_strengths(student_id, strengths)
    plan = StudyPlanner().create(trace, strengths)
    nudge = NudgeEngine().nudge(strengths, plan)
    logger.info("Saving study plan and nudge")
    return db.save_study_plan(course_id, student_id, plan, strengths, nudge)
