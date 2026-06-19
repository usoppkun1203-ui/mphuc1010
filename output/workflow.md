# EdTech Reading Diagnostic System Workflow

## 1. System Goal

Build an interpretable reading diagnostic system that:

- Diagnoses reading skills at concept level.
- Detects prerequisite weaknesses.
- Generates personalized practice paths.
- Supports low-data environments.
- Uses Knowledge Graph + BKT + adaptive practice.

---

# 2. Overall Architecture

```text
Question Bank
        ↓
Question → Skill Mapping
        ↓
Reading Core Knowledge Graph
        ↓
Student Attempts
        ↓
Mastery Estimation (BKT)
        ↓
Weak Skill Detection
        ↓
Graph-based Root Cause Analysis
        ↓
Adaptive Practice Recommendation
        ↓
Retest
        ↓
Progress Tracking
```

---

# 3. Reading Core Knowledge Graph

## Domains

```text
Vocabulary
Sentence Understanding
Detail Comprehension
Main Idea & Summary
Inference
Author & Critical Reading
```

---

## Vocabulary

```text
WORD_MEANING
CONTEXT_CLUES
WORD_RELATION
```

---

## Sentence Understanding

```text
PRONOUN_REFERENCE
CONNECTOR_MEANING
SENTENCE_PARAPHRASE
```

---

## Detail Comprehension

```text
LOCATE_INFORMATION
IDENTIFY_DETAILS
SEQUENCE_EVENTS
```

---

## Main Idea & Summary

```text
MAIN_IDEA
BEST_TITLE
SUMMARY
```

---

## Inference

```text
INFER_REASON
INFER_FEELING
INFER_CHARACTER_MOTIVATION
DRAW_CONCLUSION
```

---

## Author & Critical Reading

```text
AUTHOR_PURPOSE
TONE_ATTITUDE
FACT_VS_OPINION
```

---

# 4. Prerequisite Graph

```text
WORD_MEANING → CONTEXT_CLUES
WORD_MEANING → WORD_RELATION
WORD_MEANING → SENTENCE_PARAPHRASE

WORD_RELATION → SENTENCE_PARAPHRASE
CONTEXT_CLUES → SENTENCE_PARAPHRASE
PRONOUN_REFERENCE → SENTENCE_PARAPHRASE
CONNECTOR_MEANING → SENTENCE_PARAPHRASE

SENTENCE_PARAPHRASE → IDENTIFY_DETAILS
LOCATE_INFORMATION → IDENTIFY_DETAILS

IDENTIFY_DETAILS → SEQUENCE_EVENTS
CONNECTOR_MEANING → SEQUENCE_EVENTS

IDENTIFY_DETAILS → MAIN_IDEA
SENTENCE_PARAPHRASE → MAIN_IDEA

MAIN_IDEA → BEST_TITLE
MAIN_IDEA → SUMMARY

IDENTIFY_DETAILS → DRAW_CONCLUSION
IDENTIFY_DETAILS → INFER_FEELING
IDENTIFY_DETAILS → INFER_REASON

SENTENCE_PARAPHRASE → INFER_FEELING
CONNECTOR_MEANING → INFER_REASON
MAIN_IDEA → INFER_REASON

INFER_REASON → INFER_CHARACTER_MOTIVATION
INFER_FEELING → INFER_CHARACTER_MOTIVATION

INFER_REASON → AUTHOR_PURPOSE
INFER_FEELING → TONE_ATTITUDE
TONE_ATTITUDE → AUTHOR_PURPOSE

FACT_VS_OPINION → AUTHOR_PURPOSE
```

---

# 5. Question Bank

Each question contains:

```text
question_id
passage_id
difficulty
grade_level
target_skill
secondary_skills
correct_answer
```

Example:

```json
{
  "question_id": "Q102",
  "target_skill": "INFER_REASON",
  "secondary_skills": [
    "IDENTIFY_DETAILS"
  ]
}
```

---

# 6. Student Attempt Log

```text
student_id
question_id
result
timestamp
attempt_order
time_spent
```

Example:

```json
{
  "student_id": "S001",
  "question_id": "Q102",
  "result": false,
  "time_spent": 42
}
```

---

# 7. Concept-Level Diagnosis

Aggregate attempts by skill.

Example:

| Skill | Accuracy |
|--------|----------|
| Vocabulary | 82% |
| Main Idea | 58% |
| Inference | 41% |

---

# 8. Root Cause Analysis

Example:

```text
INFER_REASON weak
↓
Check prerequisites

MAIN_IDEA weak
↓
Check prerequisites

IDENTIFY_DETAILS strong
```

Conclusion:

```text
Root cause = MAIN_IDEA
```

---

# 9. Bayesian Knowledge Tracing

For each skill:

```text
P(L0)
P(T)
P(G)
P(S)
```

Output:

```text
P(skill mastered)
```

Example:

```text
MAIN_IDEA = 0.74
INFER_REASON = 0.39
```

---

# 10. Adaptive Practice

Practice distribution:

```text
70% weak skill
20% related skill
10% review skill
```

Example:

Weak:

```text
INFER_REASON
```

Practice:

```text
70% INFER_REASON
20% MAIN_IDEA
10% IDENTIFY_DETAILS
```

---

# 11. Retest

Requirements:

- Same skill
- Same difficulty
- Different question
- Different passage

Avoid memorization effects.

---

# 12. Progress Tracking

```text
Improvement = Retest Score - Initial Score
```

Example:

| Skill | Initial | Retest |
|--------|---------|--------|
| Main Idea | 45% | 75% |
| Inference | 30% | 55% |

---

# 13. Teacher Dashboard

Display:

```text
Class average by skill
Weakest concepts
Student mastery distribution
```

---

# 14. Student Dashboard

Display only:

```text
Strengths
Weak skills
Recommended practice
```

No graph visualization required.

---

# 15. Research Scope

Domain:

```text
English Reading Comprehension
```

Core Components:

```text
Knowledge Graph
Question Mapping
BKT
Adaptive Practice
Progress Tracking
```

---

# 16. Future Extensions

Possible upgrades:

- DKT
- GKT
- GRKT
- LLM explanation module
- Error Pattern Graph
- Multi-grade support