export const emailVariables = [
  { key: 'recipient_name', label: 'Recipient name' },
  { key: 'form_title', label: 'Form title' },
] as const;
export type EmailVariable = typeof emailVariables[number];
export const emailTokenFor = (variable: EmailVariable) => `{{${variable.key}}}`;

export function emailCopyProblem(value: string) {
  const text = value.replace(/\{\{\s*(recipient_name|form_title)\s*\}\}/g, '');
  return /\{\{|\}\}|\b(?:recipient_name|form_title)\b/.test(text) || /\{\{\{|\}\}\}/.test(value)
    ? 'A personalised field is incomplete. Remove it and use the insert buttons to add it again.' : '';
}
