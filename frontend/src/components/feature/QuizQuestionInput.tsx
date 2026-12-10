import type { QuizQuestion, QuizAnswerValue } from '@/api/quizzes';
import { AppIcon } from '@/components/feature/AppIcon';

export function QuestionInput({ question, value, onChange }: {
  question: QuizQuestion;
  value: QuizAnswerValue | undefined;
  onChange: (v: QuizAnswerValue) => void;
}) {
  switch (question.type) {
    case 'single_choice':
    case 'true_false':
      return <SingleChoiceInput question={question} value={value as number | undefined} onChange={onChange} />;
    case 'multiple_choice':
      return <MultipleChoiceInput question={question} value={value as number[] | undefined} onChange={onChange} />;
    case 'fill_gap':
      return <FillGapInput value={value as string | undefined} onChange={onChange} />;
    case 'keywords':
      return <KeywordsInput answerCount={question.answerCount || 1} value={value as string[] | undefined} onChange={onChange} />;
    case 'ordering':
      return <OrderingInput question={question} value={value as number[] | undefined} onChange={onChange} />;
    case 'matching':
    case 'image_matching':
      return <MatchingInputRich question={question} value={value as Record<string, string> | undefined} onChange={onChange} />;
    default:
      return <p className="text-sm text-foreground-400 italic">This question type isn't supported yet — skip and continue.</p>;
  }
}

function SingleChoiceInput({ question, value, onChange }: {
  question: QuizQuestion; value: number | undefined; onChange: (v: QuizAnswerValue) => void;
}) {
  return (
    <div className="space-y-2">
      {question.answers.map((a, i) => (
        <button
          key={a.id}
          onClick={() => onChange(a.id)}
          className={`w-full flex items-center gap-3 px-4 py-3 rounded-xl border text-left transition-colors cursor-pointer ${
            value === a.id ? 'border-primary-400 bg-primary-50' : 'border-foreground-200 hover:bg-background-100'
          }`}
        >
          <span className={`w-6 h-6 rounded-full flex items-center justify-center text-xs font-bold shrink-0 ${
            value === a.id ? 'bg-primary-600 text-white' : 'bg-background-100 text-foreground-500'
          }`}>
            {String.fromCharCode(65 + i)}
          </span>
          <span className="text-sm text-foreground-800">{a.text}</span>
        </button>
      ))}
    </div>
  );
}

function MultipleChoiceInput({ question, value, onChange }: {
  question: QuizQuestion; value: number[] | undefined; onChange: (v: QuizAnswerValue) => void;
}) {
  const selected = value || [];
  const toggle = (id: number) => {
    onChange(selected.includes(id) ? selected.filter((v) => v !== id) : [...selected, id]);
  };
  return (
    <div className="space-y-2">
      <p className="text-[11px] text-foreground-400 mb-1">Select all that apply</p>
      {question.answers.map((a) => (
        <button
          key={a.id}
          onClick={() => toggle(a.id)}
          className={`w-full flex items-center gap-3 px-4 py-3 rounded-xl border text-left transition-colors cursor-pointer ${
            selected.includes(a.id) ? 'border-primary-400 bg-primary-50' : 'border-foreground-200 hover:bg-background-100'
          }`}
        >
          <span className={`w-5 h-5 rounded-md flex items-center justify-center shrink-0 border-2 ${
            selected.includes(a.id) ? 'bg-primary-600 border-primary-600' : 'border-foreground-300'
          }`}>
            {selected.includes(a.id) && <AppIcon className="ri-check-line text-white text-xs" />}
          </span>
          <span className="text-sm text-foreground-800">{a.text}</span>
        </button>
      ))}
    </div>
  );
}

function FillGapInput({ value, onChange }: { value: string | undefined; onChange: (v: QuizAnswerValue) => void }) {
  return (
    <input
      type="text"
      value={value || ''}
      onChange={(e) => onChange(e.target.value)}
      placeholder="Type your answer…"
      className="w-full h-11 px-4 text-sm bg-background-50 border border-foreground-200 rounded-xl focus:outline-none focus:ring-2 focus:ring-primary-300 focus:border-primary-300 text-foreground-800"
    />
  );
}

function KeywordsInput({ answerCount, value, onChange }: {
  answerCount: number; value: string[] | undefined; onChange: (v: QuizAnswerValue) => void;
}) {
  const words = value && value.length === answerCount ? value : Array.from({ length: answerCount }, (_, i) => (value || [])[i] || '');
  const setWord = (i: number, w: string) => {
    const next = [...words];
    next[i] = w;
    onChange(next);
  };
  return (
    <div className="space-y-2">
      <p className="text-[11px] text-foreground-400 mb-1">Give {answerCount} {answerCount === 1 ? 'answer' : 'answers'}</p>
      {words.map((w, i) => (
        <input
          key={i}
          type="text"
          value={w}
          onChange={(e) => setWord(i, e.target.value)}
          placeholder={`Answer ${i + 1}…`}
          className="w-full h-10 px-4 text-sm bg-background-50 border border-foreground-200 rounded-xl focus:outline-none focus:ring-2 focus:ring-primary-300 focus:border-primary-300 text-foreground-800"
        />
      ))}
    </div>
  );
}

function OrderingInput({ question, value, onChange }: {
  question: QuizQuestion; value: number[] | undefined; onChange: (v: QuizAnswerValue) => void;
}) {
  const order = value && value.length === question.answers.length ? value : question.answers.map((a) => a.id);
  const move = (index: number, dir: -1 | 1) => {
    const target = index + dir;
    if (target < 0 || target >= order.length) return;
    const next = [...order];
    [next[index], next[target]] = [next[target], next[index]];
    onChange(next);
  };
  const byId = new Map(question.answers.map((a) => [a.id, a.text]));
  return (
    <div className="space-y-2">
      <p className="text-[11px] text-foreground-400 mb-1">Arrange in the correct order</p>
      {order.map((id, i) => (
        <div key={id} className="flex items-center gap-2 px-4 py-2.5 rounded-xl border border-foreground-200 bg-background-50">
          <span className="w-6 h-6 rounded-full bg-background-100 text-foreground-500 text-xs font-bold flex items-center justify-center shrink-0">{i + 1}</span>
          <span className="flex-1 text-sm text-foreground-800">{byId.get(id)}</span>
          <div className="flex items-center gap-1 shrink-0">
            <button onClick={() => move(i, -1)} disabled={i === 0} className="w-7 h-7 rounded-lg flex items-center justify-center hover:bg-background-100 disabled:opacity-30 cursor-pointer disabled:cursor-not-allowed">
              <AppIcon className="ri-arrow-up-line text-foreground-500 text-sm" />
            </button>
            <button onClick={() => move(i, 1)} disabled={i === order.length - 1} className="w-7 h-7 rounded-lg flex items-center justify-center hover:bg-background-100 disabled:opacity-30 cursor-pointer disabled:cursor-not-allowed">
              <AppIcon className="ri-arrow-down-line text-foreground-500 text-sm" />
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}

function MatchingInputRich({ question, value, onChange }: {
  question: QuizQuestion; value: Record<string, string> | undefined; onChange: (v: QuizAnswerValue) => void;
}) {
  const pairs = value || {};
  const setMatch = (key: string, right: string) => {
    onChange({ ...pairs, [key]: right });
  };
  const rightOptions = question.rightOptions || [];

  return (
    <div className="space-y-2">
      <p className="text-[11px] text-foreground-400 mb-1">Match each item on the left with the correct option</p>
      {question.answers.map((answer, index) => {
        const answerKey = answer.leftKey || answer.left || String(answer.id);
        const label = answer.label || answer.left || `Item ${index + 1}`;
        const hasImage = Boolean(answer.imageUrl);

        return (
          <div key={answer.id} className="flex items-center gap-3">
            <span className={`flex-1 rounded-lg bg-background-100 ${hasImage ? 'px-3 py-3' : 'px-3 py-2.5'} text-sm text-foreground-800`}>
              {hasImage ? (
                <span className="flex items-center gap-3">
                  <img src={answer.imageUrl} alt={label} className="h-32 w-32 rounded-lg object-contain border border-foreground-200/60 bg-white shrink-0" />
                  <span className="min-w-0">
                    <span className="block text-[11px] font-bold uppercase tracking-wide text-foreground-400">Image {String.fromCharCode(65 + index)}</span>
                    <span className="block break-words">{label}</span>
                  </span>
                </span>
              ) : (
                answer.left
              )}
            </span>
            <AppIcon className="ri-arrow-right-line text-foreground-300 shrink-0" />
            <select
              value={pairs[answerKey] || ''}
              onChange={(e) => setMatch(answerKey, e.target.value)}
              className="flex-1 h-10 px-3 text-sm bg-background-50 border border-foreground-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-primary-300 text-foreground-800"
            >
              <option value="">Select...</option>
              {rightOptions.map((rightOption) => (
                <option key={rightOption} value={rightOption}>{rightOption}</option>
              ))}
            </select>
          </div>
        );
      })}
    </div>
  );
}

