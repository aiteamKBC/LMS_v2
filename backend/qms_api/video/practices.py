"""Evidence rules for saved New Era transcripts. These never affect a score."""
import re


def normal(text):
    return ' '.join((text or '').casefold().replace('’', "'").split())


# Match an action and its purpose together. A form heading, a policy name
# or a routine check for concerns is not evidence of a positive intervention.
_PRACTICES = {
    'safeguarding': (
        r"(?:i|we)(?:'ve| have)? (?:reported|escalated|referred|raised|passed on|flagged|shared)"
        r" .{0,80}(?:safeguarding (?:concern|incident|issue|team|lead|officer)|designated lead|safety concern|abuse|bullying|unsafe)",
        r"(?:i|we)(?:'ve| have)? (?:shown|told|explained to|sent|gave|given) you .{0,55}"
        r"(?:how to report|who to contact|contact details|contact for|safeguarding contact)"
        r".{0,50}(?:safeguarding|unsafe|abuse|bullying|safety|safeguarding lead)",
        r"(?:feel unsafe|safeguarding concern|being bullied|experience abuse).{0,70}"
        r"(?:you (?:can|should|must) |please )(?:speak to|contact|report (?:it|this) to|tell|email) "
        r"(?:me|us|your coach|(?:the |our |your )?(?:designated|safeguarding))",
        r"(?:you can|please|you should) (?:contact|speak to|report (?:it|this) to|email) "
        r"(?:our |the |your )?(?:designated safeguarding lead|safeguarding (?:team|officer|lead))",
    ),
    'wellbeing': (
        r"(?:i|we)(?:'ve| have)? (?:arranged|booked|offered|sent|shared|referred|signposted|organised|scheduled)"
        r" .{0,70}(?:counselling|(?:well[ -]?being|mental health) (?:check[ -]?in|support|appointment|referral|service|resources|team)|pastoral support|emotional support|welfare check)",
        r"(?:i|we)(?:'ve| have)? (?:reduced|adjusted|rearranged|spread out|lightened|reviewed) "
        r"(?:your |the )?(?:workload|hours|deadlines|tasks).{0,75}(?:stress|overwhelmed|pressure|health|cope|manageable)",
        r"(?:to help you (?:cope|manage|balance)|because you(?:'re| are| were) (?:overwhelmed|stressed))"
        r".{0,70}(?:i|we)(?:'ve| have)? (?:moved|reduced|extended|rescheduled|adjusted)",
        r"(?:you can|please) (?:access|contact|speak to|reach out to|use) "
        r"(?:our |the |your )?(?:counselling|mental health|well[ -]?being|employee assistance) (?:team|service|programme|support)",
    ),
    'inclusiveness': (
        r"(?:i|we)(?:'ve| have)? (?:made sure|ensured|checked that) (?:you|everyone|every learner|all learners) "
        r"(?:can|could|had a chance to|was able to|were able to) (?:participate|contribute|join in|have (?:a|their|your) say|take part|access)",
        r"(?:i|we)(?:'ve| have)? (?:invited|encouraged|supported|helped) (?:you|everyone|all learners) "
        r"to (?:participate|contribute|have (?:a|their|your) say|take part|share (?:their|your) (?:views|ideas))",
        r"(?:i|we)(?:'ve| have)? (?:provided|arranged|added|enabled|adapted|given|gave|changed|offered|allowed)"
        r" .{0,95}(?:so (?:that )?you (?:can|could)|to help you|to allow you to) "
        r"(?:participate|contribute|take part|join in|be included|access the (?:session|lesson|materials))",
        r"(?:i|we)(?:'ve| have)? (?:challenged|reported|addressed|intervened in) "
        r"(?:the |that |an? )?(?:discriminat\w+|racist|sexist|exclusionary) (?:comment|language|behaviour|remark|incident)",
    ),
    'reasonable_adjustments': (
        r"(?:(?:i|we)(?:'ve| have)? (?:given|gave|granted|provided|arranged|allowed|approved|agreed|allocated|offered|enabled|put in place)"
        r"|(?:i'm|i am|we're|we are) (?:giving|providing|allowing|allocating))"
        r" (?:you |for you |you an? |an? |the |your |you some )?"
        r"(?:(?:extra|additional|extended) (?:time|\d+ (?:minutes?|hours?|days?))|reasonable adjustments?|rest breaks?|a reader|a scribe|"
        r"large[ -]print (?:materials|copies)|screen reader|live captions|captions|subtitles|sign language interpreter)",
        r"(?:i|we)(?:'ve| have)? (?:extended|moved|adjusted|adapted|changed|modified) "
        r"(?:the |your )?(?:deadline|assessment|materials|format|session|schedule|exam).{0,90}"
        r"(?:to accommodate|to give you (?:extra|more) time|access needs|learning needs|disability|dyslexia|health needs|reasonable adjustment)",
    ),
}

_LEARNER = {
    'safeguarding': r"(?:i now know|you showed me|i learnt) (?:who to contact|how to report|where to go).{0,50}(?:safeguarding|unsafe|abuse|bullying)",
    'wellbeing': r"(?:your support|the check[ -]?ins?|the counselling|your advice) (?:has |have )?helped me (?:cope|manage (?:my )?(?:stress|anxiety|workload)|feel less (?:stressed|anxious))",
    'inclusiveness': r"(?:i felt included|i was able to (?:participate|contribute|take part)) because (?:you|the coach|the tutor|of the captions)",
    'reasonable_adjustments': r"(?:you gave me|i was given|i received|you provided|you arranged) (?:extra time|additional time|rest breaks|live captions|a scribe|a reader|large print materials)",
}

_NEGATED = re.compile(r"\b(?:no|not|never|without|hardly|haven't|hasn't|didn't|wasn't|isn't|weren't|can't|couldn't|wouldn't|don't|won't)\b")
_EXAMPLE = re.compile(r"\b(?:for example|hypothetically|imagine|suppose|pretend|(?:they|he|she|someone|the customer|my manager|the client) (?:said|says|wrote)|(?:feedback|review|results?) (?:said|says|reads?))\b")
_RULES = {name: re.compile(r'\b(?:'+'|'.join(patterns)+r')\b') for name, patterns in _PRACTICES.items()}
_HYPOTHETICAL = re.compile(r"\b(?:if|might|would|could have|planning to|going to|should have|wish|supposing)\b")


def classify(quote, learner, praise_kind):
    text = normal(quote)
    if _EXAMPLE.search(text):
        return None, []
    tags = set()
    kind = None
    for sentence in re.split(r'(?<=[.!?])\s+', text):
        if '?' in sentence or _NEGATED.search(sentence):
            continue
        if _HYPOTHETICAL.search(sentence):
            # Giving a concrete reporting route is itself a safeguarding action.
            if (not learner and re.search(r"\bif you (?:feel unsafe|experience abuse|are being bullied|have a safeguarding concern)\b", sentence)
                    and _RULES['safeguarding'].search(sentence)):
                tags.add('safeguarding')
            continue
        if not re.search(r'\b(?:customers?|clients?|consultants?|third party)\b', sentence):
            match = praise_kind(sentence)
            if match == 'explicit_praise' or (learner and match == 'learner_impact'):
                kind = kind or match
                tags.add('excellence')
            elif not learner and re.search(r"\b(?:well done|great job|great work|excellent work|you did really well) (?:on|with|for|in) (?:your|the|that|this) \w+", sentence):
                kind = kind or 'explicit_praise'
                tags.add('excellence')
        if learner:
            tags.update(name for name, rule in _LEARNER.items() if re.search(r'\b'+rule+r'\b', sentence))
        else:
            tags.update(name for name, rule in _RULES.items() if rule.search(sentence))
    return kind or ('positive_practice' if tags else None), [
        name for name in ('excellence', *_PRACTICES) if name in tags]
