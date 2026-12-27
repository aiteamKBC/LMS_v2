import { useEffect, useRef, useState, type ReactNode } from 'react';
import { QRCodeSVG } from 'qrcode.react';
import Swal from 'sweetalert2';

const linkButton = 'inline-flex items-center gap-1.5 text-xs font-semibold text-primary-700 underline underline-offset-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500';

export function FeedbackQrCard({ heading, title, description, warning, url, filename, children }: {
  heading: string; title: string; description: string; warning?: string; url: string; filename: string; children?: ReactNode;
}) {
  const svg = useRef<SVGSVGElement>(null);
  const copyTimer = useRef<number | undefined>(undefined);
  const [copied, setCopied] = useState(false);
  useEffect(() => () => window.clearTimeout(copyTimer.current), []);

  async function download() {
    if (!svg.current) return;
    try {
      const qrImage = new Image();
      const serialized = new XMLSerializer().serializeToString(svg.current);
      await new Promise<void>((resolve, reject) => {
        qrImage.onload = () => resolve();
        qrImage.onerror = () => reject(new Error('QR image could not be loaded.'));
        qrImage.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(serialized)}`;
      });

      const canvas = document.createElement('canvas');
      canvas.width = 900;
      canvas.height = 1050;
      const context = canvas.getContext('2d');
      if (!context) throw new Error('QR image could not be prepared.');
      context.fillStyle = '#e9def8';
      context.fillRect(0, 0, 900, 1050);
      context.fillStyle = '#ffffff';
      context.fillRect(120, 160, 660, 660);
      context.imageSmoothingEnabled = false;
      context.drawImage(qrImage, 200, 240, 500, 500);
      context.fillStyle = '#361067';
      context.textAlign = 'center';
      context.font = 'bold 42px Arial, sans-serif';
      context.fillText(title, 450, 110, 810);
      context.font = '24px Arial, sans-serif';
      context.fillText(url, 450, 875, 760);
      context.font = '20px Arial, sans-serif';
      context.fillText('Kent Business College', 450, 970);

      const link = document.createElement('a');
      link.href = canvas.toDataURL('image/png');
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
    } catch {
      void Swal.fire({ icon: 'error', title: 'Could not download QR' });
    }
  }

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(url);
      window.clearTimeout(copyTimer.current);
      setCopied(true);
      copyTimer.current = window.setTimeout(() => setCopied(false), 1600);
    } catch {
      void Swal.fire({ icon: 'error', title: 'Could not copy link' });
    }
  }

  return <section aria-label={heading} className="rounded-xl border border-primary-100 bg-white p-4 md:col-span-2">
    <h3 className="text-sm font-semibold text-foreground-900">{heading}</h3>
    <p className="mt-1 text-xs text-foreground-500">{description}</p>
    {warning && <p className="mt-1 text-xs text-amber-700">{warning}</p>}
    {children}
    <div className="mx-auto mt-4 max-w-sm rounded-xl bg-primary-50 p-5 text-center">
      <div className="mx-auto w-fit rounded-lg bg-white p-3">
        <QRCodeSVG ref={svg} value={url} size={200} level="M" marginSize={1} title={heading} />
      </div>
      <p className="mt-3 break-all text-xs text-foreground-700">{url}</p>
      <div className="mt-4 flex flex-wrap items-center justify-center gap-x-6 gap-y-2">
        <button type="button" className={linkButton} onClick={() => void download()}>
          <i className="ri-download-line" aria-hidden="true" />Download QR
        </button>
        <button type="button" className={linkButton} onClick={() => void copyLink()}>
          <i className="ri-link" aria-hidden="true" />{copied ? 'Link copied' : 'Copy link'}
        </button>
      </div>
    </div>
  </section>;
}
