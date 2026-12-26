"""Activity content parts and content review, delegated to old_otjh.content."""

def activity_parts(learner, row):
    from old_otjh.content import resolve, validate_parts
    return validate_parts(resolve(learner, [row], companions=True)[row['id']]['parts'])


def content_review(learner, rows):
    from old_otjh.content import review
    return review(learner, rows)
