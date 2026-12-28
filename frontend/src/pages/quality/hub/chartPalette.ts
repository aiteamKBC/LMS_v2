const colours: Record<string, string> = {
  Red: '#e23b55',
  Amber: '#f29b12',
  Green: '#07966e',
  'No rating': '#475168',
  Excellent: '#07966e',
  Good: '#2284d2',
  Bad: '#e23b55',
  'Not rated': '#8994ab',
  Answered: '#1b2557',
  'Not answered': '#8994ab',
  Positive: '#07966e',
  Neutral: '#f29b12',
  Unscored: '#8994ab',
  Negative: '#e23b55',
};
export const segments = (labels: string[]) =>
  labels.map((label) => ({ label, key: label, colour: colours[label] }));
