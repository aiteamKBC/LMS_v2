import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { AssessmentForm } from './AssessmentForm';
import { QualityHubShell } from './QualityHubShell';
import { changeHubLocation, hubLocation } from './location';
import type { HubAssessment, HubCapabilities, HubDefinition } from './contracts';

// Synthetic fixtures exercise rendering and boundaries, not the missing approved rubric.
const definition: HubDefinition = {
  kind: 'MCM', version: 'mcm-unified-v3', title: 'Synthetic assessment', rulesVersion: 'test-only',
  evidenceInstructions: 'Use the original evidence.', criteria: [{
    id: 'synthetic-question', label: 'Synthetic question', scores: [1, 3, 5],
    descriptors: { gold: 'Test gold reference', green: 'Test green reference', amber: 'Test amber reference', red: 'Test red reference' },
    evidenceInstructions: 'Preserve attribution.',
  }],
};
const assessment: HubAssessment = {
  sessionId: 'test-session', sourceVersion: 'source-v1', formVersion: 'mcm-unified-v3',
  inputFingerprint: 'test-fingerprint', origin: 'ai-suggestion', answers: [{
    id: 'synthetic-question', label: 'Synthetic question', score: 3, rag: 'amber', status: 'Partial',
    explanation: 'Synthetic proposed judgement', limitations: ['Only the supplied transcript was assessed.'],
    origin: 'ai-suggestion', deterministic: false, evidence: [{
      id: 'cue-1', sessionId: 'test-session', sourceReference: 'test-transcript',
      text: 'The exact source passage.', speaker: 'Synthetic learner', timestamp: '00:01:02.500',
    }],
  }],
};
const capabilities: HubCapabilities = { modes: ['executive', 'manager', 'team'], canAllocate: false, canRequestAnalysis: false, canReview: false };

function NavigationProbe() {
  const location = useLocation();
  const navigate = useNavigate();
  return <><output aria-label="Current URL">{location.search}</output><button onClick={() => navigate(-1)}>Browser back</button></>;
}

describe('Quality Hub navigation', () => {
  it('lands oversight users on manager analytics AI reports', () => {
    expect(hubLocation(new URLSearchParams(), capabilities.modes)).toMatchObject({ mode: 'manager', page: 'analytics', tab: 'ai' });
  });

  it('lands team users on allocated IQA work and never grants a requested manager mode', () => {
    expect(hubLocation(new URLSearchParams('mode=manager&page=analytics'), ['team']))
      .toMatchObject({ mode: 'team', page: 'iqa' });
    expect(hubLocation(new URLSearchParams('mode=executive'), [])).toBeNull();
  });

  it('preserves filter and record deep links', () => {
    const params = new URLSearchParams('mode=manager&page=reports&tab=session&record=review-7&detail=transcript&coach=staff-2');
    expect(hubLocation(params, capabilities.modes)).toMatchObject({ record: 'review-7', detailTab: 'transcript' });
    const next = changeHubLocation(params, { detail: 'history' });
    expect(next.get('record')).toBe('review-7');
    expect(next.get('coach')).toBe('staff-2');
    expect(params.get('detail')).toBe('transcript');
  });

  it('closes records from a previous scope while retaining filters', () => {
    const next = changeHubLocation(new URLSearchParams('record=review-7&detail=transcript&tab=human&coach=staff-2&offset=40'), { page: 'feedback' });
    expect(next.toString()).toBe('coach=staff-2&page=feedback');
  });

  it('uses URL state for visible navigation and restores the preceding page on back', () => {
    render(<MemoryRouter initialEntries={['/?mode=manager&page=analytics&tab=human&from=2026-01-01']}>
      <QualityHubShell capabilities={capabilities} userName="Synthetic Reviewer">
        {location => <h1>{location.page} / {location.tab}</h1>}
      </QualityHubShell><NavigationProbe />
    </MemoryRouter>);
    fireEvent.click(screen.getByRole('link', { name: 'Detailed Reports' }));
    expect(screen.getByRole('heading', { name: 'reports / session' })).toBeInTheDocument();
    expect(screen.getByLabelText('Current URL')).toHaveTextContent('from=2026-01-01');
    fireEvent.click(screen.getByRole('button', { name: 'Browser back' }));
    expect(screen.getByRole('heading', { name: 'analytics / human' })).toBeInTheDocument();
  });

  it('only offers modes permitted in the supplied server capabilities', () => {
    render(<MemoryRouter initialEntries={['/?mode=executive']}>
      <QualityHubShell capabilities={{ ...capabilities, modes: ['team'] }} userName="Synthetic Reviewer">
        {location => <h1>{location.mode}</h1>}
      </QualityHubShell>
    </MemoryRouter>);
    expect(screen.queryByRole('link', { name: 'Executive' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Quality Manager' })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'team' })).toBeInTheDocument();
  });
});

describe('versioned Quality Hub assessment', () => {
  const defaults = { definition, assessment, sessionId: 'test-session', sourceVersion: 'source-v1', draft: {}, readOnly: false, signed: false };

  it('shows original evidence without automatically populating or saving a human answer', () => {
    const onChange = vi.fn();
    render(<AssessmentForm {...defaults} onChange={onChange} />);
    expect(screen.getByText('The exact source passage.')).toBeInTheDocument();
    expect(screen.getByText(/Synthetic learner · 00:01:02.500/)).toBeInTheDocument();
    expect(screen.getByRole('combobox')).toHaveValue('');
    expect(onChange).not.toHaveBeenCalled();
  });

  it('adopts a suggestion only on request and records its complete provenance', () => {
    const onChange = vi.fn();
    render(<AssessmentForm {...defaults} onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'Use suggestion in empty draft' }));
    expect(onChange).toHaveBeenCalledExactlyOnceWith('synthetic-question', {
      score: 3, explanation: 'Synthetic proposed judgement', adoptedFrom: {
        inputFingerprint: 'test-fingerprint', criterionId: 'synthetic-question',
        sourceVersion: 'source-v1', formVersion: 'mcm-unified-v3',
      },
    });
  });

  it('never replaces existing human work with a suggestion', () => {
    const onChange = vi.fn();
    render(<AssessmentForm {...defaults} draft={{ 'synthetic-question': { score: null, explanation: 'Existing human evidence' } }} onChange={onChange} />);
    const button = screen.getByRole('button', { name: 'Use suggestion in empty draft' });
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(screen.getByRole('textbox')).toHaveValue('Existing human evidence');
    expect(onChange).not.toHaveBeenCalled();
  });

  it.each(['sessionId', 'sourceVersion', 'formVersion'] as const)('rejects stale or foreign %s suggestions', field => {
    render(<AssessmentForm {...defaults} assessment={{ ...assessment, [field]: 'different' }} onChange={vi.fn()} />);
    expect(screen.queryByRole('button', { name: 'Use suggestion in empty draft' })).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('different form or evidence version');
    expect(screen.queryByText('The exact source passage.')).not.toBeInTheDocument();
  });

  it.each([{ readOnly: true, signed: false }, { readOnly: false, signed: true }])('prevents editing in oversight or signed views: %j', state => {
    render(<AssessmentForm {...defaults} {...state} onChange={vi.fn()} />);
    expect(screen.getByRole('combobox')).toBeDisabled();
    expect(screen.getByRole('textbox')).toHaveAttribute('readonly');
    expect(screen.queryByRole('button', { name: 'Use suggestion in empty draft' })).not.toBeInTheDocument();
  });

  it('offers only permitted numeric scores, keeping Gold as a reference and excluding N/A', () => {
    render(<AssessmentForm {...defaults} onChange={vi.fn()} />);
    expect(within(screen.getByRole('combobox')).getAllByRole('option').map(option => option.textContent))
      .toEqual(['Choose a score', '1 / 5', '3 / 5', '5 / 5']);
  });

  it('shows an unavailable state when approved criteria are missing', () => {
    render(<AssessmentForm {...defaults} definition={null} onChange={vi.fn()} />);
    expect(screen.getByRole('status')).toHaveTextContent('approved assessment form is unavailable');
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  });
});
