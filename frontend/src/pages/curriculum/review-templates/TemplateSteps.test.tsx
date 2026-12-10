import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { PreviewForm, TemplateEditor } from './TemplateEditor';
import { TemplateStatistics } from './TemplatePresentation';
import { formSections } from './templateDisplay';
import { previewMigratedDefinition, updateMigratedTemplate, type MigratedDefinition, type TemplateDetail, type TemplatePreview } from '@/api/migratedReviewTemplates';

vi.mock('@/api/migratedReviewTemplates', async importOriginal => ({
  ...await importOriginal<typeof import('@/api/migratedReviewTemplates')>(),
  previewMigratedDefinition: vi.fn(), updateMigratedTemplate: vi.fn(), getMigratedTemplate: vi.fn(),
}));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const radar: MigratedDefinition['sections'][number] = {
  key: 'lms-skills-radar', title: 'Skills Radar', order: 20,
  fields: [{ key: 'lms-skills-radar:source', title: 'Skills Radar', aptemType: 11, order: 0, semanticKey: 'skills_radar' }],
};
const fixture = (): TemplateDetail => ({
  id: 7, scope: 'GLOBAL', programme_key: '', review_family: 'PR_SKILLS_RADAR', name: 'Synthetic review',
  is_active: true, updated_at: '2026-12-08T10:00:00Z', fingerprint: 'synthetic', source_metadata: {},
  statistics: { sections: 11, questions: 10 }, generated_sections: [structuredClone(radar)],
  definition: { sections: Array.from({ length: 10 }, (_, index) => ({
    key: `section-${index}`, title: `Topic ${index + 1}`, order: index * 2,
    fields: [{ key: `question-${index}`, title: `Question ${index + 1}`, aptemType: 13, order: 0 }],
  })) },
});
const preview: TemplatePreview = { readOnly: true, sections: [
  { id: 'first', title: 'Progress Checks', enabled: true, displayOrder: 0, estimatedMinutes: 0, fields: [
    { id: 'question', title: 'Any support needed?', fieldType: 'boolean_case_block', required: true, displayOrder: 0, configuration: {},
      yesFields: [{ id: 'detail', title: 'Describe support', fieldType: 'text_multiline', required: false, displayOrder: 0, configuration: {} }] },
  ] },
  { id: radar.key, title: radar.title, enabled: true, displayOrder: 20, estimatedMinutes: 0, fields: [
    { id: radar.fields[0].key, title: radar.title, fieldType: 'title_description', required: false, displayOrder: 0, configuration: { semanticKey: 'skills_radar' } },
  ] },
] };

it('shows eleven editor steps and saves only the edited template questions', async () => {
  const template = fixture();
  const saved = vi.fn();
  vi.mocked(updateMigratedTemplate).mockResolvedValue(template);
  render(<TemplateEditor template={template} programmeName="Example programme" onClose={vi.fn()} onSaved={saved} />);
  expect(within(screen.getByRole('navigation', { name: 'Template steps' })).getAllByRole('button')).toHaveLength(11);
  expect(screen.getByRole('heading', { name: 'Form steps (11)' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Save template' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: '11. Skills Radar' }));
  const last = screen.getByRole('region', { name: 'Step 11: Skills Radar' });
  expect(last).toHaveFocus();
  expect(within(last).getByText('Questions supplied for each learner')).toBeVisible();
  expect(within(last).queryByRole('button', { name: 'Remove section' })).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Section 1 title'), { target: { value: 'Updated progress checks' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save template' }));
  await waitFor(() => expect(saved).toHaveBeenCalledOnce());
  const changes = vi.mocked(updateMigratedTemplate).mock.calls[0][1];
  expect(changes.definition?.sections).toHaveLength(10);
  expect(changes.definition?.sections[0].title).toBe('Updated progress checks');
  expect(changes.definition?.sections.slice(1)).toEqual(template.definition.sections.slice(1));
  expect(template.definition.sections[0].title).toBe('Topic 1');
});

it('keeps generated radar last after adding a step and sends the family for preview', async () => {
  vi.mocked(previewMigratedDefinition).mockResolvedValue(preview);
  render(<TemplateEditor template={fixture()} programmeName="Example programme" onClose={vi.fn()} onSaved={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'Add section' }));
  fireEvent.change(screen.getByLabelText('Section 11 title'), { target: { value: 'New topic' } });
  const added = screen.getByRole('region', { name: 'Step 11: New topic' });
  fireEvent.change(within(added).getByLabelText('Question label'), { target: { value: 'New question' } });
  expect(screen.getByRole('region', { name: 'Step 12: Skills Radar' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
  await waitFor(() => expect(previewMigratedDefinition).toHaveBeenCalledOnce());
  const [definition, family] = vi.mocked(previewMigratedDefinition).mock.calls[0];
  expect(family).toBe('PR_SKILLS_RADAR');
  expect(definition.sections).toHaveLength(11);
  expect(definition.sections.at(-1)?.order).toBe(19);
  fireEvent.click(await screen.findByRole('button', { name: 'Back to editor' }));
  expect(screen.getByLabelText('Section 11 title')).toHaveValue('New topic');
});

it('shows saved radar once in its actual order and explains programme scope', () => {
  const template = fixture();
  template.scope = 'PROGRAMME'; template.programme_key = 'id:42';
  template.definition.sections.push({ ...radar, order: 1 });
  expect(formSections(template.definition, template.generated_sections)[1].key).toBe(radar.key);
  render(<TemplateEditor template={template} programmeName="Example programme" onClose={vi.fn()} onSaved={vi.fn()} />);
  expect(within(screen.getByRole('navigation', { name: 'Template steps' })).getAllByRole('button')).toHaveLength(11);
  expect(screen.getByRole('region', { name: 'Step 2: Skills Radar' })).toBeVisible();
  expect(screen.getByText('Applies only to Example programme. Other programmes keep their own templates.')).toBeVisible();
});

it('previews steps and conditional answers without losing answers on navigation', () => {
  render(<PreviewForm family="PR_SKILLS_RADAR" preview={preview} />);
  expect(screen.getByText('Step 1 of 2')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /^yes$/i }));
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Synthetic support' } });
  fireEvent.click(screen.getByRole('button', { name: 'Next step' }));
  expect(screen.getByText('Step 2 of 2')).toBeVisible();
  expect(screen.getByText('Questions supplied for each learner')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /Previous/ }));
  expect(screen.getByRole('textbox')).toHaveValue('Synthetic support');
});

it('labels the card count as steps and explains which questions are counted', () => {
  render(<TemplateStatistics template={fixture()} />);
  expect(screen.getByText('11')).toBeVisible();
  expect(screen.getByText(/learner-specific questions are not included/)).toBeVisible();
});
