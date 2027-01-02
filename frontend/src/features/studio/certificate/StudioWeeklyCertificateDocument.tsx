import { useEffect, useRef, useState } from 'react';
import type { CertificateDocumentProps } from '@/components/feature/CertificateDocument';
import { weeklyCertificateTitle } from './weeklyCertificateModel';
import './certificateFonts.css';

// Reference PDF page ratio, with the original 2694 x 1908 artwork coordinates.
const artwork = '/assets/certificates/studio-weekly-reference.png';
const serif = 'Studio Certificate Georgia';
const sans = 'Studio Certificate Arial';

type TextLayout = { nameSize: number; titleSize: number; titleLines: string[] };

/** Presentation only: receives the existing verified award, never issues one. */
export function StudioWeeklyCertificateDocument({ learnerName, programmeName, awardedOn, certificateNumber, className, sample = false }: CertificateDocumentProps & { sample?: boolean }) {
  const title = weeklyCertificateTitle(programmeName);
  const measure = useRef<SVGTextElement>(null);
  const [layout, setLayout] = useState<TextLayout>({ nameSize: 66, titleSize: 60, titleLines: [title] });
  const [ready, setReady] = useState(false);
  useEffect(() => {
    let active = true;
    setReady(false);
    const fit = () => {
      const node = measure.current;
      if (!active || !node) return;
      const width = (text: string, size: number) => {
        node.setAttribute('font-size', String(size));
        node.textContent = text;
        return node.getComputedTextLength?.() ?? text.length * size * 0.55;
      };
      const nameSize = Math.min(66, 66 * 1340 / Math.max(1, width(learnerName, 66)));
      let titleSize = 60, titleLines: string[] = [];
      for (; titleSize >= 24; titleSize -= 2) {
        titleLines = [''];
        for (const word of title.split(/\s+/)) {
          const index = titleLines.length - 1;
          const next = titleLines[index] ? `${titleLines[index]} ${word}` : word;
          if (titleLines[index] && width(next, titleSize) > 1420) titleLines.push(word);
          else titleLines[index] = next;
        }
        if (titleLines.length <= 2 && titleLines.every(line => width(line, titleSize) <= 1420)) break;
      }
      // Unusually long unbroken names/titles still stay inside the document.
      if (titleLines.length > 2 || titleLines.some(line => width(line, titleSize) > 1420)) {
        titleLines = [title];
        titleSize = Math.min(24, 24 * 1420 / Math.max(1, width(title, 24)));
      }
      node.textContent = '';
      setLayout({ nameSize, titleSize, titleLines });
      setReady(true);
    };
    void (document.fonts?.ready ?? Promise.resolve()).then(fit);
    return () => { active = false; };
  }, [learnerName, title]);
  // html-to-image discovers web fonts on HTML elements, not SVG descendants.
  // Declare both faces here so the downloaded document embeds the preview fonts.
  return <div style={{ fontFamily: `'${serif}', '${sans}'` }}><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2694 1908" preserveAspectRatio="none"
    className={className} role="img" aria-label={`Certificate of Completion: ${learnerName}, ${title}${sample ? ' — sample, not valid' : ''}`}
    data-studio-weekly-certificate data-certificate-ready={ready ? 'true' : 'false'}
    style={{ display: 'block', width: '100%', height: 'auto', aspectRatio: '1123 / 794', background: '#f9f6ed' }}>
    <image href={artwork} width="2694" height="1908" preserveAspectRatio="none" />
    <text ref={measure} fontFamily={serif} visibility="hidden" aria-hidden="true" />
    <g fill="#10212c" textAnchor="middle">
      <text x="1747" y="960" fontFamily={serif} fontSize={layout.nameSize}>{learnerName}</text>
      <text x="1747" y="1150" fontFamily={sans} fontSize="36" fill="#68747a">has completed the Kent Business College weekly learning for</text>
      <text fontFamily={serif} fontSize={layout.titleSize}>{layout.titleLines.map((line, index) =>
        <tspan key={index} x="1747" y={1313 + (index - (layout.titleLines.length - 1) / 2) * layout.titleSize * 1.25}>{line}</tspan>)}</text>
      <text x="1347" y="1672" fontFamily={sans} fontSize="40">{awardedOn || 'Not recorded'}</text>
      <text x="2137" y="1668" fontFamily={sans} fontSize="36">{certificateNumber || 'Not recorded'}</text>
      <text x="1747" y="1770" fontFamily={sans} fontSize="26" fill="#68747a">Kent Business College | Weekly completion record</text>
    </g>
    {sample && <g data-certificate-watermark pointerEvents="none" textAnchor="middle" fontFamily={sans} fill="#8b2020">
      <text x="1747" y="1460" fontSize="38" fontWeight="700" letterSpacing="3">SAMPLE — NOT VALID</text>
      <text x="1747" y="1500" fontSize="22">DEVELOPMENT PREVIEW · NOT AN ISSUED CERTIFICATE</text>
    </g>}
  </svg></div>;
}

