import { memo, type ReactNode } from "react";
import KpiCard from "@/components/base/KpiCard";
import followUpStyles from "./FollowUpCards.module.css";
import {
  formatNumber,
  formatPct,
} from "@/lib/qms";
import type { FormDefinition, QualityRecord } from "@/types/qms";
import styles from "../ExecutiveOverview.module.css";

interface OverviewKpisProps {
  records: QualityRecord[];
  forms: FormDefinition[];
  availability: { actions: boolean; criticalIssues: boolean; feedback: boolean; feedbackScores: boolean };
  onOpenAuditTypes?: () => void;
  attentionPanel?: ReactNode;
}

function OverviewKpis({ records, forms, availability, onOpenAuditTypes, attentionPanel }: OverviewKpisProps) {
  const audits = records.filter(
    (record) => record.category === "Quality Audit" && record.reviewStatus === "completed",
  );
  const feedback = records.filter(
    (record) => record.category === "Learner Feedback" || record.category === "Employer Feedback",
  );
  const auditForms = forms.filter((form) => form.category === "Quality Audit" && form.completionRate);
  const scheduledTotal = auditForms.reduce((sum, form) => sum + form.scheduled, 0);
  const auditCoverage =
    scheduledTotal > 0
      ? (auditForms.reduce((sum, form) => sum + form.scheduled * (form.completionRate || 0), 0) /
          scheduledTotal) *
        100
      : 0;
  const auditCoverageHint =
    scheduledTotal > 0
      ? `Report coverage ${formatPct(auditCoverage)} of scheduled visits`
      : "Schedule totals are not returned by the current quality API";

  return (
    <section aria-label="Key quality indicators">
      <div className={`${styles.kpiGrid} ${attentionPanel ? styles.withAttention : ""}`}>
        <KpiCard
          label="Completed reports"
          value={formatNumber(audits.length)}
          definition="Quality review reports completed and saved in the period."
          hint={auditCoverageHint}
          icon="ri-file-shield-2-line"
          accent="primary"
          onLinkClick={onOpenAuditTypes}
          linkLabel="Open completed reports"
        />

        <KpiCard
          label="Feedback responses"
          value={availability.feedback ? formatNumber(feedback.length) : '—'}
          definition="Learner and employer form submissions received in the period."
          hint={availability.feedback ? 'View all responses and filter by classification, feedback type or form' : 'Feedback response data is unavailable'}
          icon="ri-chat-3-line"
          accent="secondary"
          to="/curriculum/quality-demo?view=feedbacks"
          linkLabel="View feedback"
        />

        {attentionPanel ? <aside className={`${styles.attentionPanel} ${followUpStyles.attention}`}>{attentionPanel}</aside> : null}
      </div>
    </section>
  );
}

export default memo(OverviewKpis);
