"""Flash card deck, card, AI generation and flip endpoints, and the deck builder's programme/module options.

Moved from engagement_api/views.py unchanged; views re-exports every name.
"""
from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.http import JsonResponse
from engagement_api import ai
from engagement_api.flashcards.domain.flashcard_values import (
    DECK_STATUSES,
    FLASH_CARD_RULE_KEY,
    _build_week_id,
    _is_placeholder_training_value,
    card_to_dict,
    deck_to_dict,
)
from engagement_api.flashcards.infrastructure.flip_points import flash_card_points
from engagement_api.helpers import json_body, json_error, require_fields
from engagement_api.models import FlashCard, FlashCardDeck, FlashCardView, PointsRule
from engagement_api.permissions import is_staff, learner_target_identity, require_staff, staff_error
from engagement_api.services import grant_points
from engagement_api.training_plan_options import TRAINING_PLAN_OPTIONS_SQL


def training_plan_options(request):
    """Programme/module options for the deck builder's selectors."""
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)

    try:
        with connection.cursor() as cursor:
            # programme_id is curriculum.modules' own real identifier column —
            # NOT max(module_catalogue_id), which is a per-module id and was
            # being mislabelled as the programme id here (module_catalogue_id
            # is unrelated to which programme a module belongs to). Mirrors
            # quiz_api.views.training_plan_options' simplest fallback query.
            cursor.execute(TRAINING_PLAN_OPTIONS_SQL)
            rows = cursor.fetchall()
    except Exception:
        rows = []

    programmes = []
    modules_by_programme = {}
    seen_programmes = set()
    for programme, module_name, programme_id in rows:
        if _is_placeholder_training_value(programme) or _is_placeholder_training_value(module_name):
            continue
        if programme not in seen_programmes:
            programmes.append({'value': programme, 'label': programme})
            seen_programmes.add(programme)
        modules_by_programme.setdefault(programme, []).append({
            'value': module_name, 'label': module_name, 'programmeId': programme_id,
        })

    return JsonResponse({'programmes': programmes, 'modulesByProgramme': modules_by_programme})


def flash_card_decks(request):
    """List decks (filter ?status/?search/?weekId/?programmeId) or create one."""
    if request.method == 'GET':
        qs = FlashCardDeck.objects.all()
        status = request.GET.get('status')
        if is_staff(request):
            if status in DECK_STATUSES:
                qs = qs.filter(status=status)
        else:
            # A learner never sees an unpublished deck, regardless of what
            # ?status= they pass — draft decks are a staff-only concept.
            qs = qs.filter(status='published')
        week_id = request.GET.get('weekId')
        if week_id:
            qs = qs.filter(week_id=week_id)
        programme_id = request.GET.get('programmeId')
        if programme_id:
            qs = qs.filter(programme_id=programme_id)
        search = (request.GET.get('search') or '').strip()
        if search:
            qs = qs.filter(title__icontains=search)
        qs = qs.order_by('-updated_at', 'title')
        return JsonResponse({'decks': [deck_to_dict(d) for d in qs]})

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    missing = require_fields(payload, ['title'])
    if missing:
        return json_error('Missing required fields.', fields=missing)

    status = payload.get('status', 'draft')
    if status not in DECK_STATUSES:
        status = 'draft'
    try:
        programme_id = int(payload['programmeId']) if payload.get('programmeId') else None
    except (TypeError, ValueError):
        programme_id = None
    week_id = payload.get('weekId') or _build_week_id(programme_id, payload.get('week'))

    deck = FlashCardDeck.objects.create(
        title=payload['title'],
        programme_id=programme_id,
        programme=payload.get('programme', '') or '',
        module=payload.get('module', '') or '',
        week_id=week_id,
        status=status,
        author=payload.get('author', '') or '',
        ai_generated=bool(payload.get('aiGenerated', False)),
        card_count=0,
    )
    return JsonResponse({'created': True, 'deck': deck_to_dict(deck)}, status=201)


def flash_card_deck_detail(request, pk):
    try:
        deck = FlashCardDeck.objects.get(pk=pk)
    except FlashCardDeck.DoesNotExist:
        return json_error('Flash card deck not found.', status=404)

    if request.method == 'GET':
        return JsonResponse({'deck': deck_to_dict(deck)})

    if request.method == 'DELETE':
        error = staff_error(request)
        if error:
            return error
        # Cards (and their view history) cascade via the FKs.
        deck.delete()
        return JsonResponse({'deleted': True})

    if request.method != 'PATCH':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    if 'status' in payload:
        if payload['status'] not in DECK_STATUSES:
            return json_error('Invalid status.', status=400)
        deck.status = payload['status']
    for field in ('title', 'programme', 'module', 'author'):
        if field in payload:
            setattr(deck, field, payload[field] or '')
    if 'programmeId' in payload:
        try:
            deck.programme_id = int(payload['programmeId']) if payload['programmeId'] else None
        except (TypeError, ValueError):
            deck.programme_id = None
    # Recompute the delivery key only on a deliberate week/weekId change so an
    # unrelated PATCH can't silently wipe it.
    if 'weekId' in payload:
        deck.week_id = payload['weekId'] or ''
    elif 'week' in payload or 'weekNumber' in payload:
        deck.week_id = _build_week_id(deck.programme_id, payload.get('week') or payload.get('weekNumber'))

    deck.save()
    return JsonResponse({'deck': deck_to_dict(deck)})


def flash_card_deck_cards(request, pk):
    """Read a deck's cards, or replace them wholesale (save from the builder).

    Save is an upsert: cards with a known id are updated in place, new cards are
    created, and cards absent from the payload are deleted. Updating in place
    (rather than delete-all + recreate) preserves the view/points history of
    unchanged cards.
    """
    try:
        deck = FlashCardDeck.objects.get(pk=pk)
    except FlashCardDeck.DoesNotExist:
        return json_error('Flash card deck not found.', status=404)

    if request.method == 'GET':
        staff = is_staff(request)
        if not staff and deck.status != 'published':
            # Hide existence rather than 403 — an unpublished deck's id
            # shouldn't be confirmable by a learner who happens to guess it.
            return json_error('Flash card deck not found.', status=404)
        return JsonResponse({
            'deck': deck_to_dict(deck),
            'cards': [card_to_dict(c, include_answer=staff) for c in deck.cards.all()],
            'pointsPerCard': flash_card_points(),
        })

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')
    cards = payload.get('cards')
    if not isinstance(cards, list):
        return json_error('cards must be a list.', status=400)

    existing = {c.id: c for c in deck.cards.all()}
    seen_ids = set()
    with transaction.atomic():
        for index, item in enumerate(cards):
            if not isinstance(item, dict):
                continue
            question = str(item.get('question') or '').strip()
            answer = str(item.get('answer') or '').strip()
            if not question or not answer:
                continue
            difficulty = item.get('difficulty') or 'medium'
            if difficulty not in dict(FlashCard.DIFFICULTY_CHOICES):
                difficulty = 'medium'
            category = str(item.get('category') or '').strip()

            card_id = item.get('id')
            record = existing.get(card_id) if isinstance(card_id, int) else None
            if record is not None:
                record.question = question
                record.answer = answer
                record.category = category
                record.difficulty = difficulty
                record.sort_order = index
                record.save(update_fields=['question', 'answer', 'category', 'difficulty', 'sort_order', 'updated_at'])
                seen_ids.add(record.id)
            else:
                created = FlashCard.objects.create(
                    deck=deck, question=question, answer=answer,
                    category=category, difficulty=difficulty, sort_order=index,
                )
                seen_ids.add(created.id)

        for card_id, record in existing.items():
            if card_id not in seen_ids:
                record.delete()

        deck.card_count = deck.cards.count()
        deck.save(update_fields=['card_count', 'updated_at'])

    deck.refresh_from_db()
    return JsonResponse({
        'deck': deck_to_dict(deck),
        'cards': [card_to_dict(c) for c in deck.cards.all()],
        'pointsPerCard': flash_card_points(),
    })


@require_staff
def generate_flashcards_view(request):
    """AI-generate cards for review (mirrors quiz_api's generate endpoint).

    Accepts multipart (files + fields) or JSON. Returns cards for the builder to
    review and edit — it does NOT save; saving is a separate deck + cards POST.
    """
    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    readable_files = []
    unreadable_files = []
    if request.FILES:
        files = request.FILES.getlist('files') or request.FILES.getlist('file')
        try:
            source_text, readable_files, unreadable_files = ai.extract_text_from_files(files)
        except ValueError as exc:
            return json_error(str(exc), status=400)
        payload = request.POST
        fallback = str(payload.get('lessonContent') or payload.get('text') or '').strip()
        source_text = source_text.strip() or fallback
    else:
        payload = json_body(request)
        if payload is None:
            return json_error('Invalid JSON body.')
        source_text = str(payload.get('lessonContent') or payload.get('text') or '').strip()

    topic = str(payload.get('topic') or '').strip()
    custom_instructions = str(payload.get('customInstructions') or '').strip()
    programme = str(payload.get('programme') or '').strip()
    module = str(payload.get('module') or '').strip()
    count = ai.clamp_count(payload.get('questionCount') or payload.get('count') or ai.DEFAULT_CARD_COUNT)

    if not source_text and not topic:
        note = f' Unreadable files: {", ".join(unreadable_files)}.' if unreadable_files else ''
        return json_error(
            f'No readable content. Add a topic, paste lesson text, or upload readable files.{note}',
            status=400, unreadableFiles=unreadable_files,
        )

    try:
        cards = ai.generate_flashcards(
            source_text, topic=topic, custom_instructions=custom_instructions,
            programme=programme, module=module, count=count,
        )
    except RuntimeError as exc:
        message = str(exc)
        status = 502
        if 'not configured' in message or 'not installed' in message:
            status = 503
        elif 'quota' in message:
            status = 429
        elif 'API key is invalid' in message:
            status = 401
        return json_error(message, status=status)

    return JsonResponse({
        'cards': cards,
        'source': {
            'model': settings.OPENAI_MODEL,
            'cardCount': len(cards),
            'readableFiles': readable_files,
            'unreadableFiles': unreadable_files,
        },
    })


def flash_card_flip(request, card_id):
    """Award points the first time a learner opens a card, and return the answer.

    Points once per (card, learner), ever — a re-open returns the answer with
    pointsAwarded=0. Next week's deck has new card ids, so its cards award again.
    No daily cap, no cycle.

    Learner identity is always session-derived. Staff/admin may target a
    chosen learner (the deck-builder's "preview as" flow); a signed-in
    learner can only ever flip for themselves.
    """
    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    learner_id, learner_name, error = learner_target_identity(request, payload)
    if error:
        return error

    try:
        card = FlashCard.objects.get(pk=card_id)
    except FlashCard.DoesNotExist:
        return json_error('Flash card not found.', status=404)

    existing = FlashCardView.objects.filter(flash_card=card, enrolment_id=learner_id).first()
    if existing is not None:
        return JsonResponse({
            'flipped': True,
            'alreadyFlipped': True,
            'answer': card.answer,
            'pointsAwarded': existing.points_awarded,
        })

    # Award once. event_reference includes the learner id because grant_points'
    # idempotency is global per (rule, event_reference) — a learner-less ref
    # would pay only the first learner to open the card. A points failure must
    # never block the flip, so swallow a missing/inactive rule.
    points_awarded = 0
    try:
        grant = grant_points(
            FLASH_CARD_RULE_KEY, learner_id, learner_name,
            event_reference=f'flashcard:{card.id}:learner:{learner_id}',
            source_type='flashcard',
            source_id=str(card.id),
        )
        points_awarded = grant.points
    except PointsRule.DoesNotExist:
        points_awarded = 0

    try:
        FlashCardView.objects.create(
            flash_card=card,
            enrolment_id=learner_id,
            learner_name=learner_name,
            points_awarded=points_awarded,
        )
    except IntegrityError:
        # Concurrent first-open won the race — treat as already flipped.
        existing = FlashCardView.objects.filter(flash_card=card, enrolment_id=learner_id).first()
        return JsonResponse({
            'flipped': True,
            'alreadyFlipped': True,
            'answer': card.answer,
            'pointsAwarded': existing.points_awarded if existing else 0,
        })

    return JsonResponse({
        'flipped': True,
        'alreadyFlipped': False,
        'answer': card.answer,
        'pointsAwarded': points_awarded,
    }, status=201)
