# PR AI evaluation criteria

Version: `progress-review-unified-v3`
Criteria: **18**

## AI scoring

- **5 / Green / Met**: Fully and clearly evidenced.
- **4 / Green / Met**: Clearly evidenced with a minor weakness.
- **3 / Amber / Partially met**: Partially evidenced.
- **2 / Amber / Partially met**: Weak or incomplete evidence.
- **1 / Red / Not met**: Not established by the supplied source.

Duration uses the deterministic thresholds in `evaluation_rules.json`; it is not a qualitative AI judgement.
Standalone Development of English and Development of maths criteria are excluded.
Timeframe uses the actual and planned review dates, not an invented next-review date.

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

### 1. Review held within required timeframe

ID: `pr.timeframe`

Use the supplied planned and actual dates and the existing deterministic timeframe rules. Do not infer dates from discussion.

### 2. Duration (one Hour)

ID: `pr.duration`

Use the workflow duration evidence and locked duration rating. Never add durations from overlapping transcript parts.

### 3. Learner, employer, and skill coach all attended

ID: `pr.meeting-party-attendance`

Confirm participation of the learner, employer or manager, and skill coach. Programme attendance is assessed separately. Use attendance evidence and transcript contributions, not metadata names alone.

### 4. Progress and KSB development

ID: `pr.ksb-progress`

Assess the criterion using the supplied reference descriptions and specific evidence from this review.

**Gold:** Progress is evaluated comprehensively against the apprenticeship learning plan, relevant KSBs and the learner's starting point. The learner can articulate how their knowledge, skills and behaviours have developed and provide meaningful evidence. Progress is challenged where necessary. Where the learner is ahead, further stretch is identified; where behind, the causes are identified and a robust recovery plan is agreed.

**Green:** Progress against the programme and KSB development is clearly reviewed. Strengths and gaps are identified and appropriate actions agreed. Where progress is below expectations, this is recognised and addressed.

**Amber:** Progress is discussed but primarily through completion percentages or activity status. KSB development, progress from starting points or reasons for underperformance receive insufficient exploration.

**Red:** The learner's progress is not meaningfully evaluated. Significant underperformance or gaps are overlooked and there is no effective plan for improvement.

### 5. Off-the-job learning and employer protected time

ID: `pr.otj-protected-time`

Review off-the-job hours and learning, accurate recording, any shortfall and agreed employer protected time. These aspects form one criterion.

**Gold:** The quantity, quality and impact of OTJ learning are meaningfully reviewed. The learner explains what they have learned and how they have applied it rather than simply reporting hours. The employer confirms that agreed protected time is genuinely being provided. Any shortfall or access issue is identified promptly and clear corrective action is agreed.

**Green:** OTJ learning is reviewed appropriately and the learner is receiving the protected time agreed with their employer. Progress and any shortfalls are understood and addressed.

**Amber:** OTJ activity or hours are checked, but discussion is largely administrative and there is limited consideration of learning impact or whether protected time is working in practice. Concerns may not result in clear action.

**Red:** OTJ learning is not meaningfully reviewed, significant shortfalls are ignored, or the learner reports they are not receiving protected learning time and no effective intervention follows.

### 6. Application of learning and workplace impact

ID: `pr.workplace-application`

Assess the criterion using the supplied reference descriptions and specific evidence from this review.

**Gold:** The learner provides specific examples of applying new knowledge, skills and behaviours at work and evaluates the difference this has made to their performance, confidence, responsibilities, colleagues, customers or organisation. The employer validates and extends this discussion. Future opportunities to apply learning are identified.

**Green:** Clear examples are discussed of the learner applying apprenticeship learning within their job role. The learner and employer can identify positive development or workplace benefit.

**Amber:** Workplace application is discussed but examples are generic, superficial or predominantly prompted by the coach. The impact of learning is not sufficiently explored.

**Red:** Meaningful connections between apprenticeship learning and workplace practice are absent. The learner is unable to explain how learning is being applied.

### 7. Employer engagement and accountability

ID: `pr.employer-engagement`

Assess the criterion using the supplied reference descriptions and specific evidence from this review.

**Gold:** The employer plays an active and informed role throughout the review. They provide meaningful evidence about the learner's workplace performance and KSB development, identify opportunities for further application and challenge, confirm protected OTJH arrangements and take ownership of relevant actions. There is clear evidence of an effective three-way partnership.

**Green:** The employer participates effectively, contributes to discussion of progress and agrees appropriate workplace support or actions.

**Amber:** The employer is present but their contribution is limited, or employer involvement outside the meeting is inconsistent. Opportunities for the employer to support progress are not fully developed.

**Red:** The employer does not participate and there is little evidence of meaningful employer involvement in the apprenticeship. Repeated absence or lack of support is not challenged or escalated.

### 8. Personal development, safeguarding and wider curriculum

ID: `pr.safeguarding-development`

Assess personal development, safeguarding and the wider curriculum. Review wellbeing, individual support needs and barriers under Inclusion, wellbeing and barriers to progress.

**Gold:** Relevant personal-development themes are explored naturally and meaningfully. The coach uses effective questioning to test and deepen the learner's understanding of areas such as safeguarding, Prevent, British values, EDI, health and safety, wellbeing or current risks. The learner can explain how the issue applies within their work or wider life.

**Green:** Relevant wider-development topics are discussed appropriately and the learner demonstrates secure understanding.

**Amber:** Topics are covered superficially, become a checklist exercise, or the learner's weak understanding is not sufficiently explored.

**Red:** Relevant opportunities are consistently missed, significant gaps in learner understanding remain unaddressed or incorrect/inappropriate information is given.

### 9. Inclusion, wellbeing and barriers to progress

ID: `pr.inclusion-wellbeing`

Review wellbeing, inclusion, known and new support needs, barriers and risks to progress, agreed support and follow-up. Do not duplicate safeguarding and wider-curriculum judgements.

**Gold:** The learner is appropriately invited to discuss barriers, wellbeing or support needs. Existing adjustments/support are reviewed for impact rather than simply confirmed as present. Emerging needs are identified early and appropriate actions/referrals are agreed. High expectations remain in place while reasonable adjustments remove barriers to participation and progress.

**Green:** Known support needs and barriers are appropriately reviewed and effective support is in place. New concerns are recognised and acted upon.

**Amber:** Support is discussed but its effectiveness is not sufficiently evaluated, or emerging barriers receive insufficient exploration or follow-up.

**Red:** Significant support needs, wellbeing concerns or barriers are overlooked or appropriate action is not taken.

### 10. SMART target setting and review

ID: `pr.smart-targets`

Review previous actions and agree specific, measurable, achievable, relevant, time-bound targets for learner, employer and coach. Identify owners and deadlines, and link targets to progress gaps and next assessment steps. Assess all these aspects once under this criterion.

**Gold:** Previous targets are meaningfully reviewed and their impact evaluated. New targets are personalised, challenging and co-created with the learner and employer where appropriate. They are genuinely SMART, address the learner's most important priorities and clearly develop KSBs, progress, workplace performance or EPA readiness. The learner understands why each target matters and what successful completion looks like.

**Green:** Previous targets are reviewed and clear SMART targets are agreed and recorded. Targets are relevant to the learner's progress and the learner understands what must be achieved and by when.

**Amber:** Targets exist but are vague, mainly task-completion based, insufficiently measurable or not focused on the learner's main priorities. Previous targets may be recorded as complete without evaluating their impact.

**Red:** Meaningful targets are absent, previous actions are not reviewed, or repeated missed targets result in no further intervention. The learner leaves without clear expectations for what must happen next.

### 11. Review notes are clear, specific, and not generic

ID: `pr.review-documentation`

Assess whether available review records are clear, specific, accurate and personalised. Do not assume separate written notes exist unless supplied.

### 12. Review is signed off / confirmed by all parties

ID: `pr.signoff`

Look for explicit review agreement, confirmation or sign-off from the required parties. Electronic signing during the meeting is valid evidence. Do not invent signatures.

### 13. Preparation, structure and purpose

ID: `pr.preparation`

Assess the criterion using the supplied reference descriptions and specific evidence from this review.

**Gold:** The review is highly purposeful, personalised and clearly prepared using current learner information. Previous actions, progress, submissions, attendance, OTJH, KSB development and relevant risks are understood before the meeting. The discussion is well structured but flexible enough to respond to emerging issues. All parties understand the purpose of the review and the learner leaves with clear priorities.

**Green:** The review is appropriately prepared and structured. Relevant progress information is available and the discussion covers the learner's main priorities. The learner and employer understand what needs to happen next.

**Amber:** Some preparation is evident, but important information is missing, outdated or not used effectively. The review becomes largely procedural and some significant issues are not explored sufficiently.

**Red:** The review is poorly prepared or lacks clear structure and purpose. Significant information about the learner's progress is unknown or overlooked and the meeting does not provide meaningful direction.

### 14. Progress Review Presentation and Communication

ID: `pr.presentation`

Assess the criterion using the supplied reference descriptions and specific evidence from this review.

**Gold:** The coach delivers a highly effective, personalised and accurate presentation that clearly summarises the learner’s learning since the previous review, progress against the apprenticeship, development of relevant KSBs and the impact of learning in the workplace. Information is current, evidence-based and presented in a clear, accessible way for both learner and employer. The presentation is used to stimulate meaningful three-way discussion, with the learner encouraged to reflect on their development and the employer invited to validate progress and workplace impact. Strengths, gaps, risks and priorities are clearly identified and lead naturally into agreed actions.

**Green:** The coach delivers a clear and personalised presentation covering the learner’s learning, overall progress, relevant KSB development and workplace application. Information is current and sufficiently accurate. The learner and employer are given opportunities to comment, clarify and contribute, and the presentation supports discussion of next steps.

**Amber:** A presentation is delivered but it is partially complete, overly generic, outdated or predominantly descriptive. One or more important areas — learning, progress, KSBs or workplace impact — receive insufficient attention. The presentation is largely delivered to the learner and employer rather than being used to generate meaningful discussion or reflection.

**Red:** The required presentation is absent, substantially incomplete or contains significant inaccuracies. There is little meaningful summary of the learner’s learning, progress, KSB development or workplace impact. The learner and employer are not sufficiently informed about progress and the presentation does not support effective review or action planning.

### 15. Learner voice, ownership and reflection

ID: `pr.learner-voice`

Assess the criterion using the supplied reference descriptions and specific evidence from this review.

**Gold:** The learner is central to the review and does most of the meaningful reflection. They evaluate their progress, achievements, challenges and development and can explain what has changed since the previous review. The coach uses effective questioning to deepen reflection rather than providing answers for the learner. The learner takes ownership of agreed actions.

**Green:** The learner actively contributes and reflects on their progress, strengths and areas for improvement. Their views influence priorities and actions.

**Amber:** The learner contributes but is largely responding to coach-led questions. Reflection is superficial and the learner has limited ownership of decisions or actions.

**Red:** The review is predominantly a conversation between the coach and employer or a coach-led administrative exercise. The learner has little meaningful voice or ownership.

### 16. Engagement, attendance, submissions and programme expectations

ID: `pr.programme-engagement`

Assess the criterion using the supplied reference descriptions and specific evidence from this review.

**Gold:** Engagement is systematically reviewed, including attendance, submissions, planned learning activity, engagement between meetings and any overdue work. Patterns and underlying causes are explored rather than simply recorded. Strong performance is recognised; concerns lead to proportionate intervention involving the learner and employer. Clear actions and timescales are agreed.

**Green:** Attendance, submissions and engagement are reviewed and any outstanding activity is appropriately addressed. Clear completion dates and actions are agreed and recorded.

**Amber:** Engagement information is discussed but significant patterns or missed activity receive insufficient challenge. Deadlines may simply be moved without understanding why they were missed.

**Red:** Significant non-engagement, poor attendance or missed activity is overlooked, normalised or repeatedly rescheduled without effective intervention.

### 17. EPA knowledge and preparation

ID: `pr.epa-preparation`

Assess the criterion using the supplied reference descriptions and specific evidence from this review.

**Gold:** EPA preparation is personalised and appropriate to the learner's programme stage. The learner confidently explains their EPA methods, gateway requirements and grading expectations where applicable. Current KSB development and evidence are explicitly connected to EPA and specific readiness gaps/actions are identified.

**Green:** The learner understands the principal EPA requirements and the coach appropriately connects current progress and learning to future assessment.

**Amber:** EPA is mentioned, but understanding is superficial, generic or uncertain. The learner cannot confidently explain some important requirements or how current learning contributes to EPA.

**Red:** EPA is not appropriately discussed, information is inaccurate, or the learner demonstrates significant uncertainty about what will be required.

### 18. Careers advice and progression

ID: `pr.careers`

Assess the criterion using the supplied reference descriptions and specific evidence from this review.

**Gold:** Highly personalised careers discussion connects the learner's apprenticeship, KSB development and workplace performance to longer-term ambitions. Progression opportunities such as increased responsibility, promotion, further learning, professional membership or future roles are explored. Relevant actions are agreed and the employer contributes where appropriate.

**Green:** Relevant careers and progression discussion takes place and the learner understands how the apprenticeship supports their future development. Appropriate opportunities or next steps are identified.

**Amber:** Careers are mentioned but discussion is generic, superficial or not sufficiently connected to the learner's aspirations and development.

**Red:** No meaningful careers/progression discussion occurs where it would reasonably be expected or the learner cannot explain how the apprenticeship contributes to their longer-term development.

