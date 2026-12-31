import { createElement } from 'react';
import type { CertificateDocumentDesign } from '@/pages/certificates/verify/page';
import { StudioWeeklyCertificateDocument } from './StudioWeeklyCertificateDocument';
import { weeklyCertificatePageMm } from './weeklyCertificateModel';

export const studioWeeklyCertificateDesign: CertificateDocumentDesign = {
  render: props => createElement(StudioWeeklyCertificateDocument, props),
  pageSizeMm: weeklyCertificatePageMm,
  requiresQr: false,
  formatDate: value => {
    if (!value) return 'Not recorded';
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('en-US', {
      month: 'long', day: 'numeric', year: 'numeric', timeZone: 'Europe/London',
    });
  },
};
