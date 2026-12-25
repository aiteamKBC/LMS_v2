import { useEffect, useRef } from 'react';
import { AppIcon } from '@/components/feature/AppIcon';
import type { ValidationResult } from '../week-builder/GuidedQuizUpload.helpers';
import { downloadQuizTemplate, type SpreadsheetFormat } from './quizSpreadsheet';

interface NoticeProps {
  format: SpreadsheetFormat | null;
  result: ValidationResult | null;
  uploadError?: string;
}

export function QuizSpreadsheetNotice({ format, result, uploadError }: NoticeProps) {
  const notice = useRef<HTMLDivElement>(null);
  useEffect(() => {
    notice.current?.scrollIntoView?.({ block: 'nearest' });
  }, [result, uploadError]);

  if (!format) return null;
  if (!result) return <p role="status" className="py-2 text-sm text-foreground-600">Checking the quiz template…</p>;
  if (result.level === 'ok' && !uploadError) return null;

  const warning = !uploadError && result.level === 'warn';
  const detail = uploadError
    ? uploadError.replace('Choose a supported question type before publishing.', 'Check question_type against the template. Use single_choice for one correct option.')
    : result.detail;
  return (
    <div
      ref={notice}
      role={warning ? 'status' : 'alert'}
      className={`my-2 min-w-0 scroll-my-3 rounded-xl border px-4 py-3 text-sm ${warning ? 'border-amber-200 bg-amber-50 text-amber-900' : 'border-red-200 bg-red-50 text-red-900'}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-semibold">{uploadError ? 'Quiz upload failed' : result.title}</p>
        <button
          type="button"
          onClick={() => downloadQuizTemplate(format)}
          className="inline-flex items-center gap-1.5 rounded-lg border border-current bg-white px-3 py-2 text-xs font-semibold hover:bg-background-100 focus-visible:outline-2 focus-visible:outline-offset-2"
        >
          <AppIcon className="ri-download-2-line" />
          Download {format === 'csv' ? 'CSV' : 'Excel'} template
        </button>
      </div>
      <p className="mt-2 whitespace-pre-line break-words text-xs leading-5 text-foreground-800">{detail}</p>
      {!warning && <p className="mt-2 text-xs font-semibold">Keep the headers, replace the sample rows and choose the corrected file.</p>}
    </div>
  );
}
