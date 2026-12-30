"""Quiz package payloads shared by the quiz screens and other apps."""


def format_size(size):
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{round(size / 1024)} KB"
    return f"{size} B"


def serialize_quiz(quiz):
    """A quiz package as the quiz screens read it."""
    return {
        "id": quiz.id,
        "title": quiz.title,
        "programmeId": quiz.programme_id,
        "module": quiz.module,
        "programme": quiz.programme,
        "version": quiz.version,
        "questions": quiz.questions,
        "defaultQuestionType": quiz.default_question_type,
        "assessmentType": quiz.assessment_type,
        "weekId": quiz.week_id,
        "freeCourseWeekId": quiz.free_course_week_id or None,
        "status": quiz.status,
        "packageType": quiz.package_type,
        "fileName": quiz.file_name,
        "fileSize": quiz.file_size,
        "displaySize": format_size(quiz.file_size),
        "schemaValid": quiz.schema_valid,
        "validationMessage": quiz.validation_message,
        "mappedComponents": quiz.mapped_components,
        "author": quiz.author,
        "linkedCourses": quiz.linked_courses,
        "linkedGroups": getattr(quiz, "_linked_group_count", None),
        "shortDescription": quiz.short_description,
        "lessonContent": quiz.lesson_content,
        "duration": quiz.duration,
        "timeUnit": quiz.time_unit,
        "quizStyle": quiz.quiz_style,
        "randomizeQuestions": quiz.randomize_questions,
        "randomizeAnswers": quiz.randomize_answers,
        "showCorrectAnswer": quiz.show_correct_answer,
        "attemptHistory": quiz.attempt_history,
        "retakeAfterPass": quiz.retake_after_pass,
        "limitAttempts": quiz.limit_attempts,
        "passingGrade": quiz.passing_grade,
        "retakePointsCut": quiz.retake_points_cut,
        "policyEnabled": quiz.policy_enabled,
        "attemptLimit": quiz.attempt_limit,
        "gradeSettings": quiz.grade_settings,
        "publishedAt": quiz.published_at.isoformat() if quiz.published_at else None,
        "createdAt": quiz.created_at.isoformat(),
        "updatedAt": quiz.updated_at.isoformat(),
    }
