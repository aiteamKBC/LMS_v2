# MCM AI evaluation criteria

Version: `mcm-unified-v3`
Criteria: **15**

## AI scoring

- **5 / Green / Yes**: Clearly evidenced; Green reference is sufficient, Gold stretch is optional.
- **3 / Amber / Partial**: Generic, incomplete or partially evidenced.
- **1 / Red / No**: Not established by the supplied source; evidence array is empty.

Duration uses the deterministic thresholds in `evaluation_rules.json`; it is not a qualitative AI judgement.
Scores 2 and 4 are allowed only for deterministic Duration.
English and maths are contextual parts of the combined wider-development criterion, not extra standalone criteria.
For source attribution, satisfaction, EPA, impact and action safeguards, also use `MCM-evidence-instructions.txt`.

## Evidence rules

- Use only source evidence for this specific review; never reuse another review's judgements.
- Do not infer missing form answers from identifiers, metadata or question wording.
- Preserve the actual speaker, topic and event timing. A real quote does not by itself establish the claimed interpretation.
- Use criterion IDs as stable keys. Return every configured criterion once, in the supplied order.
- Gold/Green/Amber/Red reference descriptions guide the judgement; do not copy saved human ratings into AI results.
- Missing evidence means not established by the supplied sources, not proof that the coach failed.
- Compute duration and planned-versus-actual timing from authoritative metadata outside the AI. Do not add overlapping transcript durations.
- Only record actions actually agreed in the source. Leave a deadline empty when none was agreed; a planned follow-up is not completed support.

## Criteria

### 1. Duration

ID: `mcm.duration`

Use the existing locked duration calculation and scoring.

### 2. Preparation, structure and learner ownership

ID: `mcm.preparation`

Assess preparation, clear purpose, warm welcome, structure, review of previous actions and learner ownership. These aspects form one criterion.

**Gold:** The meeting is highly personalised and clearly prepared using current learner information. The purpose and structure are clear, but the learner takes significant ownership of the meeting. Previous actions, progress, submissions, OTJH and identified priorities inform the discussion. The coach responds flexibly to the learner's needs while ensuring all important areas are addressed.

**Green:** The meeting is appropriately prepared and structured. Relevant learner information is available, previous actions are reviewed and the learner is actively involved in the discussion.

**Amber:** Some preparation is evident, but the meeting is overly procedural, important information is missing or the coach directs most of the discussion. Previous actions are not consistently followed through.

**Red:** The meeting is poorly prepared or lacks clear purpose and structure. Important learner information is not known or used and the learner has little meaningful involvement.

### 3. Learner monthly presentation and reflection

ID: `mcm.presentation`

Assess this criterion using specific evidence and the reference descriptions. Do not copy judgements from another meeting.

**Gold:** The learner delivers a confident, well-prepared and reflective presentation that clearly summarises what they have learned during the month, the submission(s) they have completed, relevant KSB development and how they have applied their learning in the workplace. They provide specific examples and evaluate the impact of their learning on their performance, confidence, responsibilities, colleagues or organisation. They can respond confidently to probing questions and identify their own strengths and development priorities.

**Green:** The learner delivers the required presentation and clearly explains their monthly learning, submission(s), relevant KSB development and workplace application. Specific examples are provided and the learner demonstrates a secure understanding of their progress.

**Amber:** A presentation is delivered but it is incomplete, overly descriptive or insufficiently reflective. One or more required areas — monthly learning, submission, KSBs or workplace application — is weak or absent. The learner relies heavily on prompts from the coach and has limited ability to explain the impact of their learning.

**Red:** The learner has not prepared/delivered the required presentation, or it provides little meaningful evidence of learning, submission progress, KSB development or workplace application. The learner is unable to explain what they have learned or how this has contributed to their development.

### 4. Coach Feedback Quality

ID: `mcm.coach-feedback`

Assess personalised, constructive, specific and actionable coach feedback during the review. This is distinct from review of marking feedback on prior submissions.

### 5. Progress and KSB development

ID: `mcm.ksb-progress`

Assess progress and programme-specific KSB development, including strengths, improvement areas and appropriate next steps. The Green reference is sufficient for clear fulfilment; the Gold starting-point evaluation is optional stretch. A practical example can verify a KSB but does not automatically fulfil this whole criterion. Preserve the programme catalogue and verified-versus-discussed KSB output rules separately from QA grades.

**Gold:** The learner evaluates their progress from their starting point and can clearly explain how their knowledge, skills and behaviours have developed. Specific evidence is used to demonstrate progress. Areas requiring stretch or improvement are identified and the learner understands their next developmental priorities.

**Green:** Progress and KSB development are clearly reviewed. The learner can identify strengths, areas of improvement and appropriate next steps.

**Amber:** Progress is discussed but largely through completion percentages or activity status. Development of knowledge, skills and behaviours is insufficiently explored

**Red:** Progress and KSB development are not meaningfully reviewed or significant lack of progress is overlooked.

### 6. EPA knowledge and preparation

ID: `mcm.epa`

Assess the learner's appropriate understanding of their EPA and clear links between current learning/KSB development and future assessment. KSB-topic coverage alone is not an alternative to that assessment/readiness link. Use the supplied references; do not copy judgements from another meeting.

**Gold:** EPA preparation is personalised and appropriate to the learner's stage. Current learning, KSB evidence and submissions are explicitly linked to their specific EPA assessment methods and grading expectations. The learner can confidently explain their EPA and practises relevant EPA skills where appropriate. Readiness gaps are identified and acted upon.

**Green:** The learner demonstrates an appropriate understanding of their EPA and the coach makes clear links between current learning/KSB development and future assessment.

**Amber:** EPA is mentioned but the learner's understanding is limited or generic. Links between current activity and EPA are weak or insufficiently explored.

**Red:** EPA is not meaningfully addressed where appropriate, inaccurate information is provided or the learner demonstrates significant uncertainty about what they will be required to do.

### 7. Satisfaction (Aptem)

ID: `mcm.satisfaction`

Use supplied, verified learner satisfaction answers or explicit transcript feedback referring to this coaching meeting or this coach's coaching support. Do not infer satisfaction from politeness, a coach praising the learner, or praise for lectures, another tutor, tools or unrelated activities. A generic survey header or all-strongly-agree response without an established satisfaction question/coach-support referent is insufficient; do not infer missing question content.

### 8. Wider development: English, maths, safeguarding, British values and EDI

ID: `mcm.wider-development`

Assess relevant wider development, safeguarding awareness and routes for concern, Prevent, British values and EDI. Use supplied verified Aptem form answers where available. English and maths are contextual aspects of this combined criterion, not additional standalone criteria. Individual support is assessed separately.

**Gold:** The coach naturally uses relevant opportunities to develop and check the learner's English, maths and wider personal-development knowledge. Discussion is personalised and vocationally relevant. Effective questioning deepens understanding rather than simply checking whether a topic has been covered.

**Green:** Relevant English, maths and wider-development opportunities are appropriately reviewed and the learner demonstrates suitable development/understanding.

**Amber:** Discussion is superficial, generic or checklist-driven, or relevant opportunities to develop the learner are missed.

**Red:** Significant identified development needs or gaps in understanding are repeatedly ignored or inaccurate/inappropriate information is provided.

### 9. Submission, feedback and portfolio progress

ID: `mcm.submissions`

Assess this criterion using specific evidence and the reference descriptions. Do not copy judgements from another meeting.

**Gold:** The learner's submission activity is reviewed meaningfully against expectations. The learner reflects on the quality of their work and demonstrates how they have acted on previous feedback. Relevant KSB evidence is considered and the learner understands how to strengthen future submissions. Any missed or late work is explored and effective action agreed.

**Green:** Submission progress is clearly reviewed. The learner understands feedback received, what they did well and what they need to improve. Outstanding submissions are identified and realistic actions agreed.

**Amber:** Submission status is checked but discussion focuses mainly on whether work has been completed. Feedback, quality, KSB evidence or improvement receive limited exploration. Missed deadlines may simply be moved.

**Red:** Submission progress is not meaningfully reviewed, significant missed work is ignored or the learner is unclear about what they need to submit and how to improve.

### 10. Workplace application and impact

ID: `mcm.workplace-impact`

Assess this criterion using specific evidence and the reference descriptions. Do not copy judgements from another meeting.

**Gold:** The learner provides specific examples of applying their learning and evaluates its impact on their workplace performance, confidence, responsibility, team, customers or organisation. The coach uses probing questions to deepen the learner's understanding and identify further opportunities for application.

**Green:** The learner provides relevant examples of applying learning within their role and can explain the benefit or difference this has made.

**Amber:** Workplace application is discussed but examples are generic, superficial or heavily prompted. The impact of applying learning is not sufficiently explored.

**Red:** The learner cannot meaningfully connect their apprenticeship learning to their workplace practice and the coach does not address this.

### 11. SMART target setting and previous-target review

ID: `mcm.smart-targets`

Assess this criterion using specific evidence and the reference descriptions. Do not copy judgements from another meeting.

**Gold:** Previous targets are meaningfully reviewed and their impact evaluated. New targets are personalised, challenging and co-created with the learner. They are genuinely SMART and clearly support KSB development, submissions, workplace application, engagement or EPA readiness. The learner understands why each target matters and what successful completion looks like.

**Green:** Previous targets are reviewed and appropriate SMART targets are agreed. They are clear, measurable, relevant and time-bound and the learner understands what they must achieve.

**Amber:** Targets exist but are vague, task-based, insufficiently measurable or not focused on the learner's priority development needs. Previous targets may be marked complete without considering impact.

**Red:** Meaningful targets are absent, previous targets are not reviewed or repeatedly missed targets result in no effective intervention.

### 12. Off-the-job learning and protected learning time

ID: `mcm.otj`

Assess this criterion using specific evidence and the reference descriptions. Do not copy judgements from another meeting.

**Gold:** OTJ learning is current and accurately recorded, but discussion goes beyond hours. The learner reflects on what they have learned, how it has developed their KSBs and how it benefits their workplace performance. Planned versus actual OTJ activity is reviewed and any gaps addressed. The learner confirms they are receiving the protected learning time agreed by their employer.

**Green:** OTJ activity is appropriately recorded and reviewed. The learner can explain the learning undertaken and relevant workplace benefit. Any shortfalls are identified and appropriate action agreed.

**Amber:** OTJ is mainly discussed as a compliance/number-of-hours exercise. Records may be incomplete or the learner struggles to explain the learning gained. Shortfalls or access to protected time receive insufficient attention.

**Red:** OTJ activity is significantly incomplete or inaccurate, the learner is not making expected progress, or concerns about protected learning time are ignored.

### 13. Engagement, attendance and barriers to progress

ID: `mcm.engagement`

Review engagement, attendance and outstanding activity, challenge concerns and agree catch-up actions. Individual wellbeing and support are assessed under Inclusion, wellbeing and support.

**Gold:** The coach and learner meaningfully evaluate attendance, engagement, submission behaviour and outstanding activity. Patterns and underlying causes are identified rather than simply recorded. Strong engagement is recognised and concerns lead to appropriate, timely intervention and clear recovery actions.

**Green:** Engagement and any outstanding activity are appropriately reviewed. Concerns are challenged and clear actions and deadlines are agreed

**Amber:** Engagement is checked but underlying causes are insufficiently explored. Missed activities or deadlines may simply be rescheduled without addressing the reason

**Red:** Significant non-engagement, poor attendance or repeatedly missed activity is overlooked, normalised or continually rescheduled without intervention

### 14. Careers and professional development

ID: `mcm.careers`

Assess this criterion using specific evidence and the reference descriptions. Do not copy judgements from another meeting.

**Gold:** The learner's developing KSBs and workplace impact are explicitly connected to their longer-term career ambitions. The learner reflects on how the apprenticeship is increasing their capability and opportunities. Relevant progression, increased responsibility, professional development or future roles are explored and clear next steps identified where appropriate.

**Green:** Relevant career and professional development discussion takes place and the learner understands how their apprenticeship supports their future progression.

**Amber:** Careers are mentioned but discussion is generic or insufficiently connected to the learner's aspirations and current development.

**Red:** Meaningful careers/progression discussion is absent over time or the learner cannot explain how their apprenticeship contributes to their future development.

### 15. Inclusion, wellbeing and support

ID: `mcm.inclusion`

Assess this criterion using specific evidence and the reference descriptions. Do not copy judgements from another meeting.

**Gold:** The learner is actively given a safe opportunity to discuss workload, confidence, wellbeing and any barriers to participation or progress. Existing adjustments/support are reviewed for their effectiveness. Emerging needs are identified early and appropriate support, referral or intervention is agreed while maintaining ambitious expectations.

**Green:** Relevant wellbeing, support needs and barriers are appropriately explored and effective support/actions are in place where required.

**Amber:** The learner is asked about support/barriers but discussion is superficial or existing support is not reviewed for its effectiveness. Emerging concerns receive insufficient follow-up.

**Red:** Significant barriers, wellbeing concerns or support needs are overlooked or no appropriate action is taken.

