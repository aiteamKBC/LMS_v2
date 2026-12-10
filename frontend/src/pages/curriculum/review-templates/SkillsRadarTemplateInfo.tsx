export function SkillsRadarTemplateInfo() {
  return <div className="space-y-3 rounded-xl border border-sky-200 bg-sky-50 p-4 text-sm leading-6 text-sky-950">
    <p className="font-semibold">Questions supplied for each learner</p>
    <p>Skills Radar is included automatically in this review. Its questions come from the learner’s imported Aptem Skills Radar. When no imported questions are available, it uses the KSB source linked to their programme.</p>
    <p>New and unassessed questions use the same 1–9 scale as Enrolment, from Never to Champion, for learner assessments, coach assessments and goals. Questions with saved assessments keep their original scale.</p>
    <p>To manage programme-based questions, open the programme in Curriculum and check its applied KSB source. Imported questions must be corrected at their source. These questions are managed separately from the other template questions.</p>
    <p className="text-xs">This preview shows the step’s position. The learner’s questions, assessments and goals appear when their review is opened. Saved assessments keep their existing questions.</p>
  </div>;
}
